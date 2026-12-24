"""FastAPI wiring — the single door (plan §1.6).

Every POST accepts Idempotency-Key; replays return the first response.
Every mutation writes events; matching webhooks are dispatched.
"""
from __future__ import annotations

import html
import hashlib
import json
import logging
import os
import sqlite3
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.exceptions import RequestValidationError
from fastapi.encoders import jsonable_encoder
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import domain
from . import service_flags
from . import service_directives as directives
from . import service_muse_identity
from .service_muse_identity import MuseIdentityError
from . import service_muse_presence as presence
from . import service_muse_visit as muse_visit
from . import service_muse_alert as muse_alert
from . import service_auto_assemble as auto_assemble
from . import service_cast as cast_svc
from . import service_production_queue as prod_queue
from . import service_standard as standard_svc
from . import service_shot_direction as shot_direction
from . import service_production_queue as prod_queue
from . import service_script_revision as script_rev
from . import service_script_rubric as script_rubric
from . import service_keyframe as keyframe_gate
from . import service_work_dispatch as work_dispatch
from . import service_preflight as preflight
from . import service_blind_gate as blind_gate
from . import service_shadow_prompt as shadow_prompt
from . import service_show_bible as show_bible
from . import service_prompt_authoring as prompt_authoring
from . import service_overlays as overlays
from . import service_final_qc as final_qc
from . import service_final_qc_review as final_qc_review
from . import service_video_qc as video_qc
from . import service_script_factory as script_factory
from . import service_daily_supply
from . import service_janitor as janitor
from . import service_contract as contract
from . import service_rate_limit as ratelimit
from .service_rate_limit import RateLimitError
from .service_script_gate import ScriptGateError, script_summary as gate_script_summary
from .service_script_gate import submit_script_review as gate_submit_script_review
from .service_short_watchdog import find_stuck as short_find_stuck
from .service_short_watchdog import start_watchdog_scheduler
from .auth import SESSION_COOKIE, SESSION_TTL_SEC, Auth, bind_store, webauth
from .config import db_path, data_dir, RENDER_SPEC, AUDIO_CONFIG, REPO_ROOT, STYLE_LOCK
from .pipeline_en.script_generator_en import llm_status
from .providers import AdapterNotConfigured, registry
from .schemas import (AudioRegenerateRequest, BatchCreate, BgmTrackSubmitJson,
                      CharacterSheetCreate,
                      ConfirmAssembleRequest, FeedbackBatchCreate, FeedbackItemCreate,
                      FeedbackResolveRequest, GateDecision, GenerateRequest,
                      HoldRequest, ItemCreate, KnowledgeCreateRequest,
                      KnowledgeForkRequest, KnowledgePatchRequest,
                      KnowledgePublishRequest, KnowledgeSyncRequest,
                      KnowledgeUpdateRequest,
                      ReadMeCreateRequest, ReadMePatchRequest,
                      ReadMePutRequest, ShortAudioIngest, ShortCreate, ShortFromScript,
                      ShortScenePrompts,
                      ShortScriptUpdate,
                      ShotChecklistBatchUpdate,
                      ShotCheckUpdate, ShotImport, SyncGdriveRequest,
                      TodoCollectReferencesRequest, TodoFromScriptCreate,
                      TodoFromYoutubeCreate, TodoImageSubmitJson,
                      TodoImageMetaUpdate,
                      ShortClipSubmitJson, TodoImportPackageCreate, TodoVideoSubmitJson,
                      WebLoginRequest, WebhookRegister,
                      YouTubePublishRequest, YouTubeVideoPatchRequest)
from .service_assembler import (AssembleBusyError, AssembleLayerError, AssemblerService,
                                ClipGateError, ShortfallWarningError, ThumbnailMissingError)
from .service_news import (dismiss_news, list_news, push_selected as push_selected_news,
                           run_once as news_run_once, start_news_scheduler)
from .service_digest import (get_digest_status, get_digest_submission,
                             get_digest_status_today, run_daily_digest,
                             start_digest_scheduler, submit_digest_stories,
                             approve_digest, reject_digest)
from .service_telegram_bot import start_telegram_bot
from .storage_gdrive import check_storage_health, cleanup_item_intermediates, sync_item_to_gdrive

from .service_batches import BatchService
from .service_bgm import BgmService
from .service_board import BoardError, BoardService, defect_codes_public
from .service_proposals import ProposalError, ProposalService
from .service_import import ImportGate, ImportRejected, sha256_file
from .service_items import ItemService
from .service_readme import ReadMeService
from .service_knowledge import KnowledgeError, KnowledgeService
from .service_shots import ShotService
from .service_shorts import ShortService, ShortfallError
from .service_todos import TodoService
from .service_youtube import YouTubeConflictError, YouTubeError, YouTubeService
from .service_instagram import InstagramConflictError, InstagramError, InstagramService
from .service_affiliate import (
    AffiliateError,
    AffiliateService,
    set_affiliate_service,
    start_affiliate_sync_scheduler,
)
from .schemas import (AffiliateProductCreate, AffiliateProductPatch, BioPageUpdate,
                      BriefCreate, BriefCriticSet, BriefDecisionCreate, DigestSubmitBody,
                      InstagramPublishRequest, ScriptFindingCreate,
                      ScriptProposalCreate, ScriptSignatureCreate)
from .service_chat import ChatService, ChatError
from .service_briefs import BriefError, BriefService
from .service_script_duel import ScriptDuelError, ScriptDuelService
from .agreement_notifier import AgreementNotifier
from .store import SQLiteStore, new_id, now
from .webhooks import WebhookService

logger = logging.getLogger("video_system.main")

app = FastAPI(title="video-system", version="0.2.0",
              description="EN-Only TODO & External Video Assembly Pipeline (plan v3.2)")
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)
FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")
store = SQLiteStore(db_path())
# Login phải tra `muse_identities` trên ĐÚNG store này. Không để auth tự mở
# theo db_path() — env đổi sau lúc import là hai bên trỏ hai file khác nhau.
bind_store(store)
show_bible.ensure(store)
prompt_authoring.ensure(store)
video_qc.ensure(store)
script_factory.ensure(store)
items = ItemService(store)
chat = ChatService(store)
briefs = BriefService(store)
duel = ScriptDuelService(store, briefs)
shots = ShotService(store, items)
batches = BatchService(store, items, shots)
importer = ImportGate(store, items)
todos = TodoService(store, items)
board = BoardService(store, items)
proposals = ProposalService(store, briefs)
assembler = AssemblerService(store, items, todos)
webhooks = WebhookService(store)
# next_action của agreement đổi -> phát webhook (dedupe theo brief_agreement_state).
# `duel` tạo ở trên nên truyền thẳng callable, không cần import service trong notifier.
agreement_notifier = AgreementNotifier(store, webhooks, agreement_fn=duel.agreement)
auth = Auth()

# -- Short Studio adapters (Phụ lục G.4): fail-closed, chỉ wire khi có key ----
_XKIRO_KEY = os.environ.get("VIDEO_XKIRO_API_KEY", "").strip()
if _XKIRO_KEY:
    from .adapters.image_xkiro import XkiroImageAdapter
    from .adapters.llm_xkiro import XkiroLlmAdapter
    registry.llm = XkiroLlmAdapter(_XKIRO_KEY)
    registry.image_gen = XkiroImageAdapter(_XKIRO_KEY)
    logger.info("xkiro adapters wired (llm=%s image=%s)",
                registry.llm.model, registry.image_gen.model)
else:
    logger.info("VIDEO_XKIRO_API_KEY unset — Short Studio LLM/image adapters fail-closed")

shorts = ShortService(store, webhooks)
youtube = YouTubeService(store, webhooks)
instagram = InstagramService(store, webhooks)
affiliate = AffiliateService(store, webhooks)
set_affiliate_service(affiliate)
bgm_service = BgmService(store)
readme_service = ReadMeService()
knowledge = KnowledgeService(store)


@app.on_event("startup")
def _start_news_scheduler() -> None:
    # Phụ lục G.10 — hộp tin nóng: chỉ bật khi VIDEO_NEWS_SYNC_ENABLED=1.
    start_news_scheduler(store)
    start_digest_scheduler(store, shorts, youtube_svc=youtube)
    youtube.startup_sweep()
    instagram.startup_sweep()
    start_affiliate_sync_scheduler(store, webhooks)
    # Daily Brief human-in-the-loop: chốt /approve /reject /status từ Telegram
    start_telegram_bot(store, shorts, youtube_svc=youtube, proposals_svc=proposals)
    # Muse proposals: quét awaiting_owner quá hạn mỗi giờ (mặc định bật)
    proposals.start_expire_scheduler()
    # Daily supply: round ngày (cutoff/deliver); chỉ chạy khi daily_supply.enabled
    service_daily_supply.start_daily_supply_scheduler(store)
    # Bảng chat agent: dọn tin cũ theo retention (mặc định 30 ngày)
    chat.start_retention_worker()
    # Brief: tự duyệt objection-window trong giờ làm việc (scheduler, không read-path)
    briefs.start_objection_scheduler()
    # Bắt các chuyển next_action do scheduler/auto-approve, không chỉ route API
    agreement_notifier.start_sweeper(30)
    # Webhook: gửi lại delivery đã tới hạn (backoff theo BACKOFF trong webhooks.py)
    webhooks.start_retry_worker(60)
    # Automated Script Factory: quét RSS & YouTube Outliers định kỳ
    script_factory.start_scan_scheduler(store)
    # Short treo: quét + đóng short kẹt ở queued/producing/scripted (mặc định bật)
    start_watchdog_scheduler(store)
    # Cảnh báo muse treo: quét mỗi 5 phút, gửi Telegram 1 lần/đợt im lặng.
    muse_alert.start_alert_scheduler(store)
    # Tự ráp: job sẵn sàng → hẹn 15 phút → ráp, không cần owner bấm.
    auto_assemble.start_auto_assemble_scheduler(store, assembler, board)

# -- Web PIN gate (chặn mọi request không có session/bearer hợp lệ) -----------
# Mở: health, 3 endpoint auth/*, OPTIONS (preflight), "/favicon.ico", và "/" (shell HTML chứa
# màn hình khóa — dữ liệu vẫn nằm sau API được bảo vệ).
# Ngoại lệ prefix: /b/{slug} + /bio/{handle} (trang công khai cho bio TikTok/IG),
# /api/v1/instagram/media/ (signed URL để IG pull video), callback OAuth IG.
_WEB_OPEN_PATHS = {"/", "/todos", "/shorts", "/youtube", "/publish", "/chat",
                   "/library", "/muse", "/script", "/keyframe", "/cast", "/favicon.ico",
                   "/api/v1/health",
                   "/api/v1/auth/login", "/api/v1/auth/session", "/api/v1/auth/logout",
                   "/api/v1/youtube/auth/callback",
                   "/api/v1/instagram/auth/callback"}
_WEB_OPEN_PREFIXES = ("/b/", "/bio/", "/api/v1/instagram/media/", "/static/")


@app.middleware("http")
async def pin_gate(request: Request, call_next):
    path = request.url.path
    if request.method == "OPTIONS" or path in _WEB_OPEN_PATHS:
        resp = await call_next(request)
        if path.startswith("/static/"):
            # JS/CSS tách module: luôn lấy bản mới (tránh heuristic cache
            # khiến agent chạy code cũ sau mỗi lần deploy frontend)
            resp.headers["Cache-Control"] = "no-store"
        return resp
    if any(path.startswith(p) for p in _WEB_OPEN_PREFIXES):
        resp = await call_next(request)
        if path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp
    if webauth.request_allowed(request):
        resp = await call_next(request)
        if path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp
    return JSONResponse({"detail": "Yêu cầu đăng nhập — nhập mã PIN để tiếp tục",
                         "code": "pin_required"}, status_code=401)


# -- auth: PIN login -----------------------------------------------------------

@app.post("/api/v1/auth/login")
def web_login(body: WebLoginRequest, request: Request):
    """Đăng nhập bằng PIN owner (`pin`) hoặc mã 6 số của agent (`code`).

    Mã 6 số KHÔNG dùng trực tiếp làm API key: nó chỉ đổi lấy một token dài ký
    HMAC. Không gian 10^6 tổ hợp mà endpoint này nằm trên domain public, nên
    mã chỉ an toàn khi đi kèm khoá sau 5 lần sai (login_with_code/verify_pin).
    """
    ip = webauth.client_ip(request)
    if body.code:
        identity, scope = webauth.login_with_code(body.code, ip)
    elif body.pin:
        webauth.verify_pin(body.pin, ip)
        identity, scope = "owner", "admin"
    else:
        raise HTTPException(422, "Cần 'pin' (owner) hoặc 'code' (agent).")
    token = webauth.make_token(identity, scope)
    is_https = (request.url.scheme == "https") or (
        request.headers.get("x-forwarded-proto", "").lower() == "https"
    )
    resp = JSONResponse({"authenticated": True,
                         "identity": identity,
                         "scope": scope,
                         "token": token,
                         "expires_in_sec": SESSION_TTL_SEC})
    resp.set_cookie(SESSION_COOKIE, token, max_age=SESSION_TTL_SEC,
                    httponly=True, samesite="lax",
                    secure=is_https, path="/")
    return resp


@app.get("/api/v1/auth/session")
def web_session(request: Request):
    return {"authenticated": webauth.session_ok(request)}


@app.get("/api/v1/auth/whoami")
def auth_whoami(request: Request):
    """Tôi là ai và có quyền gì — để agent tự kiểm key/mã trước khi chạy hàng loạt."""
    caller, scope = auth.identity_for(request)
    return {"identity": caller, "scope": scope}


@app.post("/api/v1/auth/logout")
def web_logout():
    resp = JSONResponse({"authenticated": False})
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp


def _idempotent(request: Request, payload: dict, status_code: int = 200):
    """Store/replay responses for POST Idempotency-Key (§1.6)."""
    key = request.headers.get("Idempotency-Key")
    if not key:
        return JSONResponse(payload, status_code=status_code)
    row = store.query_one("SELECT * FROM idempotency WHERE key=?", (key,))
    if row:
        resp = JSONResponse(json.loads(row["response_json"]),
                            status_code=row["status_code"])
        resp.headers["Idempotency-Replayed"] = "true"
        return resp
    resp = JSONResponse(payload, status_code=status_code)
    if 200 <= status_code < 300:
        store.execute(
            "INSERT OR IGNORE INTO idempotency (key,method,path,status_code,"
            "response_json,created_at) VALUES (?,?,?,?,?,?)",
            (key, request.method, request.url.path, status_code,
             json.dumps(payload, ensure_ascii=False), now()))
    return resp


IDEMPOTENCY_STALE_SEC = 300


def _idempotency_scope(request: Request) -> str | None:
    key = request.headers.get("Idempotency-Key")
    if not key:
        return None
    try:
        identity, _ = auth.identity_for(request)
    except HTTPException:
        identity = "anon"
    return f"{identity}:{key}"


def _payload_hash(payload: dict | None) -> str | None:
    if payload is None:
        return None
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _check_replay_match(row: dict, request: Request, req_hash: str | None) -> None:
    """Cùng key mà khác method/path/body -> 422, không im lặng trả response cũ."""
    stored = row.get("request_hash")
    if not stored or not req_hash:
        return  # bản ghi cũ trước migration: không so được, chấp nhận replay
    if row["method"] != request.method or row["path"] != request.url.path \
            or stored != req_hash:
        raise ApiError(
            422, "Idempotency-Key đã dùng cho request khác (method/path/body không khớp).",
            "idempotency_key_reused")


def _idempotent_call(
    request: Request,
    payload: dict,
    fn,
    status_code: int = 201,
    *,
    replay_status_200: bool = False,
    add_replay_flag: bool = False,
    reject_cross_caller: bool = False,
    preflight=None,
):
    """Chiếm Idempotency-Key TRƯỚC khi chạy nghiệp vụ, chốt kết quả sau.

    Vì sao không phải "chạy xong rồi INSERT": hai request song song cùng key đều
    không thấy row, cùng chạy nghiệp vụ, cùng INSERT OR IGNORE -> sinh 2 brief.

    Quyền sở hữu key là `claim_token`, không phải `status_code`:
    - INSERT OR IGNORE mang theo token của mình -> ai insert được thì chạy.
    - Row `status_code=0` quá `IDEMPOTENCY_STALE_SEC` (process bị kill) được reclaim
      bằng UPDATE có `WHERE claim_token = <token cũ>` — đây là CAS thật: 2 reclaimer
      đọc cùng token cũ, chỉ 1 UPDATE khớp, người kia nhận 409.
    - Finalize/delete đều kèm `WHERE claim_token = <token của mình>`, nên owner cũ
      không thể ghi đè kết quả của người đã reclaim.
    """
    scoped = _idempotency_scope(request)
    if not scoped:
        # Không có key thì không có replay để lo, nhưng preflight vẫn phải chạy.
        if preflight is not None:
            preflight()
        return JSONResponse(fn(), status_code=status_code)

    if reject_cross_caller:
        raw_key = request.headers.get("Idempotency-Key")
        if raw_key:
            other = store.query_one(
                "SELECT 1 AS ok FROM idempotency WHERE key LIKE ? AND key != ?",
                (f"%:{raw_key}", scoped),
            )
            if other:
                raise ApiError(
                    409,
                    "Idempotency-Key đã được agent khác sử dụng.",
                    "idempotency_key_conflict",
                )

    req_hash = _payload_hash(payload)
    token = uuid.uuid4().hex
    ts = now()
    owned = store.execute(
        "INSERT OR IGNORE INTO idempotency (key,method,path,status_code,response_json,"
        "created_at,request_hash,claim_token) VALUES (?,?,?,0,'{}',?,?,?)",
        (scoped, request.method, request.url.path, ts, req_hash, token)) == 1

    if not owned:
        row = store.query_one("SELECT * FROM idempotency WHERE key=?", (scoped,))
        if row and int(row["status_code"] or 0) == 0:
            stale = (ts - float(row["created_at"] or 0)) > IDEMPOTENCY_STALE_SEC
            won = stale and store.cas_update(
                "UPDATE idempotency SET claim_token=?, created_at=?, request_hash=? "
                "WHERE key=? AND status_code=0 AND COALESCE(claim_token,'')=?",
                (token, ts, req_hash, scoped, row.get("claim_token") or ""))
            if not won:
                raise ApiError(
                    409, "Request cùng Idempotency-Key đang được xử lý — thử lại sau.",
                    "idempotency_in_progress")
            # reclaim thắng -> tiếp tục như owner
        elif row:
            _check_replay_match(row, request, req_hash)
            body = json.loads(row["response_json"])
            if add_replay_flag and isinstance(body, dict):
                body["idempotent_replay"] = True
            r_status = 200 if replay_status_200 else row["status_code"]
            resp = JSONResponse(body, status_code=r_status)
            resp.headers["Idempotency-Replayed"] = "true"
            return resp
        else:
            raise ApiError(409, "Không chiếm được Idempotency-Key — thử lại.",
                           "idempotency_in_progress")

    try:
        # `preflight` chạy SAU khi đã claim key và SAU khi replay đã thoát ở trên:
        # - replay không bao giờ bị validate lại trên state mà lần đầu vừa đổi;
        # - request đầu tiên vẫn bị từ chối trước khi `fn` đọc media.
        if preflight is not None:
            preflight()
        result = fn()
    except BaseException:
        # Không cache lỗi: nhả key để agent retry được (kể cả KeyboardInterrupt).
        _release_idempotency(scoped, token)
        raise
    try:
        store.execute(
            "UPDATE idempotency SET status_code=?, response_json=?, claim_token=NULL "
            "WHERE key=? AND claim_token=?",
            (status_code, json.dumps(result, ensure_ascii=False, default=str), scoped, token))
    except sqlite3.OperationalError:
        _release_idempotency(scoped, token)
        raise
    return JSONResponse(result, status_code=status_code)


def _release_idempotency(scoped: str, token: str) -> None:
    """Nhả key — chỉ xoá row của chính mình, không xoá claim của người khác."""
    try:
        store.execute("DELETE FROM idempotency WHERE key=? AND claim_token=?",
                      (scoped, token))
    except Exception:  # noqa: BLE001 — DB chết thì để stale reclaim dọn
        logger.warning("không nhả được idempotency key %s", scoped)


@app.get("/api/v1/health")
def health():
    db_ok = store.query_one("SELECT 1 AS ok")["ok"] == 1
    llm = llm_status()
    return {"status": "ok" if db_ok else "degraded", "db": db_ok,
            "style_lock": RENDER_SPEC["version"],
            "audio_loudness_lufs": AUDIO_CONFIG["master"]["loudness_lufs"],
            "auth_configured": not auth.keys == {},
            "engine": llm["engine"],
            "llm": llm}


@app.api_route("/favicon.ico", methods=["GET", "HEAD"])
def favicon():
    return Response(status_code=204)


@app.api_route("/", methods=["GET", "HEAD"])
def index():
    # MPA: mỗi feature 1 trang — / redirect về trang Điều phối chính
    return RedirectResponse("/todos", status_code=307)


def _page(fname: str):
    return FileResponse(
        FRONTEND_DIR / fname,
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.api_route("/cast", methods=["GET", "HEAD"])
def cast_page():
    """Chốt dàn nhân vật + duyệt ảnh nhân vật."""
    return _page("cast.html")


@app.api_route("/keyframe", methods=["GET", "HEAD"])
def keyframe_page():
    """Duyệt ảnh keyframe trước khi cho muse gen clip."""
    return _page("keyframe.html")


@app.api_route("/script", methods=["GET", "HEAD"])
def script_page():
    """Duyệt script từng shot trước khi cho muse gen."""
    return _page("script.html")


@app.api_route("/muse", methods=["GET", "HEAD"])
def muse_page():
    """Bảng vận hành muse: con nào sống, đang làm gì, con nào treo."""
    return _page("muse.html")


@app.api_route("/todos", methods=["GET", "HEAD"])
def todos_page():
    return _page("todos.html")


@app.api_route("/shorts", methods=["GET", "HEAD"])
def shorts_page():
    return _page("shorts.html")


@app.api_route("/youtube", methods=["GET", "HEAD"])
def youtube_page():
    return _page("youtube.html")


@app.api_route("/publish", methods=["GET", "HEAD"])
def publish_page():
    return _page("publish.html")


@app.api_route("/chat", methods=["GET", "HEAD"])
def chat_page():
    return _page("chat.html")


@app.api_route("/library", methods=["GET", "HEAD"])
def library_page():
    return FileResponse(
        FRONTEND_DIR / "library.html",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


# -- items -------------------------------------------------------------------

@app.get("/api/v1/items")
def list_items(status: str | None = None, q: str | None = None, page: int = 1,
               request: Request = None):
    auth.require(request, "read")
    return {"items": items.list(status=status, q=q, page=page)}


@app.post("/api/v1/items")
def create_item(body: ItemCreate, request: Request = None):
    auth.require(request, "ingest")
    src = body.source or {}
    url = src.get("url", "")
    from .service_import import fetch_url  # allowlist guard applied at ingest time
    if src.get("type") in {"youtube_url", "drive_url"} and url:
        import urllib.parse
        host = urllib.parse.urlsplit(url).hostname or ""
        from .config import allowed_hosts
        if host not in allowed_hosts():
            raise HTTPException(422, f"url host not allowed: {host}")
    item = items.create(body.title, src.get("type", "upload"),
                        body.target.get("language"), body.target.get("style_lock_version", "v3"))
    items.event(item["id"], None, "item.source", "api", src)
    return _idempotent(request, {"item_id": item["id"], "status": item["status"],
                                 "detail_url": f"/items/{item['id']}"}, 201)


@app.get("/api/v1/items/{item_id}")
def get_item(item_id: str, request: Request = None):
    auth.require(request, "read")
    item = items.get(item_id)
    if not item or item["status"] == "deleted":
        raise HTTPException(404, "item not found")
    item["gates"] = items.gates(item_id)
    return item


@app.delete("/api/v1/items/{item_id}")
def delete_item(item_id: str, request: Request = None):
    auth.require(request, "admin")
    if not items.get(item_id):
        raise HTTPException(404, "item not found")
    try:
        item = items.soft_delete(item_id)
    except domain.TransitionError as e:
        raise HTTPException(409, str(e))
    return _idempotent(request, {"item_id": item_id, "status": item["status"]})


@app.get("/api/v1/items/{item_id}/activity")
def item_events(item_id: str, request: Request = None):
    auth.require(request, "read")
    return {"events": items.events(item_id)}


@app.get("/api/v1/items/{item_id}/blocked")
def get_item_blocked(item_id: str, request: Request = None):
    """Bề mặt chỉ-đọc: shot/job kẹt `needs_owner` (trước đây board bỏ qua im lặng).

    Không đổi payload board nào; chỉ gom những thứ đang vô hình về một chỗ để
    owner thấy mà xử lý.
    """
    auth.require(request, "read")
    item = items.get(item_id)
    if not item or item["status"] == "deleted":
        raise HTTPException(404, "item not found")
    cols = {r["name"] for r in store.query("PRAGMA table_info(shots)")}
    cgf = (
        "consecutive_gate_fails"
        if "consecutive_gate_fails" in cols
        else "0 AS consecutive_gate_fails"
    )
    blocked_shots = store.query(
        f"SELECT index_num, prompt_status, {cgf} FROM shots "
        "WHERE item_id=? AND prompt_status='needs_owner' AND status != 'superseded' "
        "ORDER BY index_num",
        (item_id,),
    )
    script_factory.ensure(store)
    blocked_jobs = store.query(
        "SELECT id, title, stage, revision_count, updated_at FROM script_factory_jobs "
        "WHERE item_id=? AND stage='needs_owner' ORDER BY updated_at",
        (item_id,),
    )
    return {
        "needs_owner_shots": [
            {
                "index_num": int(r["index_num"]),
                "prompt_status": r.get("prompt_status"),
                "consecutive_gate_fails": int(r.get("consecutive_gate_fails") or 0),
            }
            for r in blocked_shots
        ],
        "needs_owner_jobs": blocked_jobs,
    }


# -- shots import ---------------------------------------------------------------

@app.post("/api/v1/items/{item_id}/shots/import")
def import_shots(item_id: str, body: ShotImport, request: Request = None):
    auth.require(request, "ingest")
    audio = body.audio or {}
    path = audio.get("file_path")
    try:
        result = importer.import_shots(
            item_id, body.model_dump(),
            Path(path) if path else None, audio.get("file_url"))
    except ImportRejected as e:
        return JSONResponse(e.report, status_code=e.status_code)
    except KeyError:
        raise HTTPException(404, "item not found")
    return _idempotent(request, result, 201)


@app.get("/api/v1/items/{item_id}/shots")
def list_shots(item_id: str, status: str | None = None, request: Request = None):
    auth.require(request, "read")
    return {"shots": shots.list(item_id, status=status)}


def _shot_in_item(item_id: str, shot_id: str) -> dict:
    """Chống IDOR (red-team P0): shot phải thuộc đúng item trong path."""
    s = shots.get(shot_id)
    if not s or s["item_id"] != item_id:
        raise HTTPException(404, "shot not found in this item")
    return s


@app.post("/api/v1/items/{item_id}/shots/{shot_id}/retry")
def retry_shot(item_id: str, shot_id: str, request: Request = None):
    auth.require(request, "ingest")
    _shot_in_item(item_id, shot_id)
    try:
        s = shots.retry_held(shot_id)
    except domain.TransitionError as e:
        raise HTTPException(409, str(e))
    return {"shot": s}


@app.post("/api/v1/items/{item_id}/shots/{shot_id}/hold")
def hold_shot(item_id: str, shot_id: str, body: HoldRequest, request: Request = None):
    auth.require(request, "ingest")
    _shot_in_item(item_id, shot_id)
    try:
        s = shots.hold_manual(shot_id, body.reason, body.detail)
    except (domain.TransitionError, ValueError) as e:
        raise HTTPException(409, str(e))
    return {"shot": s}


@app.post("/api/v1/items/{item_id}/shots/{shot_id}/keyframe/approve")
def approve_keyframe(item_id: str, shot_id: str, request: Request = None):
    auth.require(request, "ingest")
    _shot_in_item(item_id, shot_id)
    try:
        return {"shot": shots.approve_keyframe(shot_id)}
    except domain.TransitionError as e:
        raise HTTPException(409, str(e))


@app.post("/api/v1/items/{item_id}/shots/{shot_id}/generate")
def generate_shot(item_id: str, shot_id: str, request: Request = None,
                  body: GenerateRequest | None = None):
    auth.require(request, "ingest")
    _shot_in_item(item_id, shot_id)
    try:
        s = shots.generate(shot_id, actor=(body.actor if body else "worker"))
    except domain.TransitionError as e:
        raise HTTPException(409, str(e))
    return {"shot": s}


@app.post("/api/v1/items/{item_id}/shots/{shot_id}/qc")
def qc_shot(item_id: str, shot_id: str, request: Request = None):
    auth.require(request, "ingest")
    _shot_in_item(item_id, shot_id)
    try:
        s = shots.run_qc(shot_id)
    except (domain.TransitionError, ValueError) as e:
        raise HTTPException(409, str(e))
    return {"shot": s}


# -- batches ----------------------------------------------------------------

@app.post("/api/v1/items/{item_id}/batches")
def create_batch(item_id: str, body: BatchCreate, request: Request = None):
    auth.require(request, "ingest")
    try:
        return _idempotent(request, batches.create(item_id, body.size), 201)
    except domain.TransitionError as e:
        raise HTTPException(409, str(e))


@app.post("/api/v1/items/{item_id}/batches/{batch_id}/approve")
def approve_batch(item_id: str, batch_id: str, request: Request = None):
    auth.require(request, "admin")  # approve is admin-only (§7.1)
    try:
        return _idempotent(request, batches.approve(batch_id))
    except domain.TransitionError as e:
        raise HTTPException(409, str(e))


@app.get("/api/v1/items/{item_id}/cumulative")
def get_cumulative(item_id: str, request: Request = None):
    auth.require(request, "read")
    return batches.cumulative(item_id)


# -- gates / webhooks ----------------------------------------------------------

@app.post("/api/v1/items/{item_id}/approve")
def approve_gate(item_id: str, body: GateDecision, request: Request = None):
    auth.require(request, "admin")
    try:
        return {"gates": items.approve(item_id, body.gate, body.decision,
                                       body.reason, "api", body.version)}
    except (ValueError, KeyError) as e:
        raise HTTPException(422, str(e))


@app.post("/api/v1/webhooks")
def register_webhook(body: WebhookRegister, request: Request = None):
    auth.require(request, "admin")
    try:
        wh = webhooks.register(body.url, body.secret, body.events, body.item_id)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"webhook_id": wh["id"]}


# internal event dispatch hook — maps internal event types to the webhook
# contract of Appendix E (audit P0: emitter names ≠ webhook names before this)
_orig_event = items.event
_WF_EVENTS = {"item.analyzed", "item.awaiting_review", "shot.held",
              "shot.appended", "item.ready", "item.failed",
              "item.todo", "item.completed",
              "short.job_ready", "short.clip_submitted", "short.ready"}

def _map_webhook_type(type_: str, payload: dict) -> str | None:
    if type_ in _WF_EVENTS:
        return type_
    if type_ == "shot.status":
        to = payload.get("to")
        if to == "held":
            return "shot.held"
        if to == "appended":
            return "shot.appended"
        return None
    if type_ == "item.status":
        to = payload.get("to")
        if to == "awaiting_review":
            return "item.awaiting_review"
        if to == "ready":
            return "item.ready"
        if to == "failed":
            return "item.failed"
        if to == "todo":
            return "item.todo"
        if to == "completed":
            return "item.completed"
        return None
    return None

def _event_with_webhooks(item_id, shot_id, type_, actor, payload):
    eid = _orig_event(item_id, shot_id, type_, actor, payload)
    row = store.query_one("SELECT * FROM events WHERE id=?", (eid,))
    wt = _map_webhook_type(type_, payload or {})
    if row and wt:
        webhooks.dispatch_event({**dict(row), "type": wt})
    return eid

items.event = _event_with_webhooks  # type: ignore[method-assign]


# -- character sheets (§4.B.2) ---------------------------------------------------

@app.post("/api/v1/items/{item_id}/characters")
def create_character(item_id: str, body: CharacterSheetCreate, request: Request = None):
    auth.require(request, "ingest")
    if not items.get(item_id):
        raise HTTPException(404, "item not found")
    import hashlib as _hl
    from .service_import import sha256_file as _sha
    ref_path = Path(body.reference_path).resolve()
    sandbox = data_dir().resolve()
    if sandbox not in ref_path.parents:
        raise HTTPException(422, "reference_path must live under VIDEO_DATA_DIR")
    aid = new_id("ast")
    store.execute(
        "INSERT INTO assets (id,item_id,kind,storage_key,sha256,provenance_engine,"
        "created_at) VALUES (?,?,?,?,?,?,?)",
        (aid, item_id, "image",
         f"items/{item_id}/characters/{body.name}.png",
         _sha(ref_path), "imported", now()))
    version = (store.query_one(
        "SELECT MAX(version) m FROM character_sheets WHERE item_id=? AND name=?",
        (item_id, body["name"] if isinstance(body, dict) else body.name))["m"] or 0) + 1
    cid = new_id("chr")
    store.execute(
        "INSERT INTO character_sheets (id,item_id,version,name,role,"
        "reference_asset_id,hash,status,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (cid, item_id, version, body.name, body.role, aid,
         _hl.sha256(f"{item_id}:{body.name}:v{version}".encode()).hexdigest()[:16],
         "draft", now()))
    items.event(item_id, None, "character.created", "api",
                {"name": body.name, "version": version})
    return {"character_id": cid, "version": version, "status": "draft"}


@app.get("/api/v1/items/{item_id}/characters")
def list_characters(item_id: str, request: Request = None):
    auth.require(request, "read")
    return {"characters": store.query(
        "SELECT * FROM character_sheets WHERE item_id=? ORDER BY name, version",
        (item_id,))}


# -- EN-only TODO & External Video Assembly (§Phase 1–3) --------------------

@app.post("/api/v1/todos/from-script")
@app.post("/api/v1/items/from-script")
def create_todo_from_script(body: TodoFromScriptCreate, request: Request = None):
    auth.require(request, "ingest")
    try:
        pkg = todos.create_from_script(
            title=body.title,
            script_text=body.script_text,
            shots=body.shots,
            bgm_enabled=body.bgm_enabled,
            voice=body.voice,
            collect_references=body.collect_references,
        )
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(422, f"failed to create EN todo from script: {e}")
    return _idempotent(request, pkg, 201)


@app.post("/api/v1/todos/from-youtube")
@app.post("/api/v1/items/from-youtube")
def create_todo_from_youtube(body: TodoFromYoutubeCreate, request: Request = None):
    auth.require(request, "ingest")
    try:
        pkg = todos.create_from_youtube(
            youtube_url=body.youtube_url,
            title=body.title,
            target_duration_sec=body.target_duration_sec,
            bgm_enabled=body.bgm_enabled,
            voice=body.voice,
            transcript_segments=body.transcript_segments,
            collect_references=body.collect_references,
        )
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(422, f"failed to create EN todo from youtube: {e}")
    return _idempotent(request, pkg, 201)


@app.get("/api/v1/todos")
def list_todos(status: str | None = None, q: str | None = None, page: int = 1,
               request: Request = None):
    auth.require(request, "read")
    try:
        return {"todos": todos.list_todos(status=status, q=q, page=page)}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to list todos (status=%s, q=%s, page=%s)", status, q, page)
        raise HTTPException(500, f"Lỗi máy chủ khi tải danh sách công việc: {exc}")


@app.get("/api/v1/todos/{item_id}")
def get_todo(item_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        return todos.get_todo(item_id)
    except KeyError:
        raise HTTPException(404, "todo item not found")
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to get todo %s", item_id)
        raise HTTPException(500, f"Lỗi máy chủ khi tải công việc {item_id}: {exc}")


@app.api_route("/api/v1/todos/{item_id}/audio", methods=["GET", "HEAD"])
def get_todo_audio(item_id: str, download: bool = False, request: Request = None):
    auth.require(request, "read")
    try:
        p = todos.get_audio_path(item_id)
    except KeyError:
        raise HTTPException(404, "todo item not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    return FileResponse(
        p,
        media_type="audio/wav",
        filename=f"{item_id}_audio_en.wav",
        content_disposition_type="attachment" if download else "inline",
    )


@app.get("/api/v1/todos/{item_id}/script")
def get_todo_script(item_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        todo = todos.get_todo(item_id)
    except KeyError:
        raise HTTPException(404, "todo item not found")
    try:
        p = todos.get_script_path(item_id)
        data = json.loads(p.read_text(encoding="utf-8"))
        if "skill_bundle" not in data:
            from .pipeline_en.skill_bundle import get_skill_summary
            data["skill_bundle"] = get_skill_summary(item_id)
        data["shots"] = todo["shots"]
        data["shot_checklist"] = todo["shot_checklist"]
        data["video_progress"] = todo["video_progress"]
        return JSONResponse(data)
    except FileNotFoundError:
        return JSONResponse({
            "item_id": item_id,
            "title": todo["title"],
            "language": "en",
            "audio_duration_sec": todo["audio_duration_sec"],
            "total_shots": todo["total_shots"],
            "skill_bundle": todo["skill_bundle"],
            "shots": todo["shots"],
            "shot_checklist": todo["shot_checklist"],
            "video_progress": todo["video_progress"],
        })


@app.get("/api/v1/skills")
def get_global_skills(request: Request = None):
    auth.require(request, "read")
    return todos.get_skills(None)


@app.get("/api/v1/todos/{item_id}/skills")
@app.get("/api/v1/todos/{item_id}/skill")
def get_todo_skills(item_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        return todos.get_skills(item_id)
    except KeyError:
        raise HTTPException(404, "todo item not found")


@app.post("/api/v1/todos/import-package")
def import_existing_todo_package(body: TodoImportPackageCreate, request: Request = None):
    auth.require(request, "ingest")
    try:
        pkg = todos.import_existing_package(
            title=body.title,
            audio_src_path=Path(body.audio_file_path),
            shots=body.shots,
            source_url=body.source_url,
            bgm_enabled=body.bgm_enabled,
            voice=body.voice,
        )
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(422, f"failed to import existing todo package: {e}")
    return _idempotent(request, pkg, 201)


@app.get("/api/v1/todos/{item_id}/images")
@app.get("/api/v1/todos/{item_id}/keyframes")
def list_todo_images(item_id: str, kind: str | None = None, request: Request = None):
    auth.require(request, "read")
    if not items.get(item_id):
        raise HTTPException(404, "todo item not found")
    imgs = todos.list_images(item_id, kind=kind)
    return {
        "item_id": item_id,
        "images": imgs,
        "count": len(imgs),
    }


@app.get("/api/v1/todos/{item_id}/references")
def list_todo_references(item_id: str, request: Request = None):
    auth.require(request, "read")
    if not items.get(item_id):
        raise HTTPException(404, "todo item not found")
    refs = todos.list_images(item_id, kind="reference")
    return {
        "item_id": item_id,
        "reference_images": refs,
        "count": len(refs),
    }


@app.post("/api/v1/todos/{item_id}/collect-references")
def collect_todo_references(
    item_id: str,
    body: TodoCollectReferencesRequest | None = None,
    request: Request = None,
):
    auth.require(request, "ingest")
    count = body.count if body else 15
    force = body.force if body else False
    query = body.query if body else None
    try:
        return todos.collect_script_references(
            item_id=item_id, count=count, force=force, query=query)
    except KeyError:
        raise HTTPException(404, "todo item not found")
    except Exception as e:
        raise HTTPException(422, f"failed to collect script references: {e}")


def _adopt_used_prompt(item_id: str, shot_index: int | None,
                       prompt_used: str | None, actor: str) -> dict | None:
    """Prompt ĐÃ sinh ra ảnh phải trở thành lệnh của bản ghi.

    Su co 2026-12-05: `shots.visual_prompt` của shot 1 ghi "distinctive nose cone
    and trunk, empty cockpit with two empty seats visible through the window" —
    đúng hai câu đã đẻ ra nón nhọn và cửa sổ lớn khoét thân. Muse đã tự viết lại
    thành 1.077 ký tự tả nón cụt + nắp docking + cửa sổ tròn nhỏ, ảnh ra đúng
    hơn hẳn — nhưng bản ghi vẫn giữ câu sai. Lần sau ai đọc `visual_prompt` lại
    vẽ sai y như cũ, và không ai biết vì sao lần trước đúng.

    Nên: prompt thực thi thắng. Lệnh và việc làm phải là một.
    """
    if shot_index is None or not prompt_used:
        return None
    used = " ".join(str(prompt_used).split())
    if len(used) < 40:
        return None
    block = str((STYLE_LOCK or {}).get("style_block") or "").strip()
    if block and block.split(",")[0].strip().lower() not in used.lower():
        # Không phải prompt của job này — không được ghi đè lệnh bằng rác.
        return None
    row = store.query_one(
        "SELECT id, visual_prompt FROM shots WHERE item_id=? AND index_num=? "
        "AND status != 'superseded'", (item_id, int(shot_index)))
    if not row:
        return None
    before = " ".join(str(row.get("visual_prompt") or "").split())
    if before == used:
        return None
    # Prompt thực thi thắng — nhưng chỉ khi nó không làm lệnh YẾU đi. Công cụ gen
    # có thể cắt prompt giữa câu; ghi đè nguyên văn là biến lệnh của bản ghi
    # thành một câu cụt, và lần gen sau sẽ nhận đúng câu cụt đó.
    ok, why = contract.adoptable(store, item_id, int(shot_index), used)
    if not ok:
        try:
            todos.items.event(item_id, None, "shot.prompt_adopt_refused", actor,
                              {"shot_index": int(shot_index),
                               "candidate_chars": len(used),
                               "reasons": [w["code"] for w in why]})
        except Exception:
            pass
        return {"adopted": False, "refused": why, "before_chars": len(before),
                "after_chars": len(used)}
    store.execute(
        "UPDATE shots SET visual_prompt=?, keyframe_command_hash=?, updated_at=? "
        "WHERE id=?",
        (used, contract.command_hash(used), __import__("time").time(), row["id"]))
    try:
        items_event = todos.items.event
        items_event(item_id, None, "shot.prompt_adopted", actor,
                    {"shot_index": int(shot_index),
                     "before_chars": len(before), "after_chars": len(used)})
    except Exception:
        pass
    return {"adopted": True, "before_chars": len(before), "after_chars": len(used)}


def _check_keyframe_characters(item_id: str, shot_index: int | None,
                               declared: list[str] | None) -> dict[str, str]:
    """Keyframe phải khai báo ĐÚNG dàn nhân vật mà shot yêu cầu.

    Thiếu khai báo thì không kiểm được gì, và cơ chế chống trôi thành tự
    nguyện. Khai thiếu/thừa cũng chặn: shot có 2 nhân vật mà ảnh chỉ vẽ 1 thì
    ảnh đó sai ngay từ đầu.
    """
    import json as _json

    if shot_index is None:
        return {}
    shot = store.query_one(
        "SELECT character_ids FROM shots WHERE item_id=? AND index_num=? "
        "AND status != 'superseded'", (item_id, int(shot_index)))
    if shot is None:
        return {}
    raw = shot["character_ids"]
    try:
        required = _json.loads(raw) if raw else []
    except Exception:
        required = []
    if not required:
        return {}  # shot không có nhân vật: không ràng buộc

    got = list(declared or [])
    missing = [c for c in required if c not in got]
    extra = [c for c in got if c not in required]
    if missing or extra:
        raise ApiError(
            422,
            f"Khai báo nhân vật không khớp shot: thiếu {missing or 'không'}, "
            f"thừa {extra or 'không'}. Shot cần {required}.",
            "character_declaration_mismatch",
        )

    approved = cast_svc.approved_sheets(store, item_id)
    not_ready = [c for c in required if c not in approved]
    if not_ready:
        raise ApiError(
            409,
            f"Nhân vật chưa có ảnh được duyệt: {not_ready}. "
            "Vẽ và duyệt ảnh nhân vật trước.",
            "character_not_approved",
        )
    # Trả hash của các sheet ĐANG hiệu lực để gắn vào keyframe. Client không
    # gửi hash — server tự ghi, nên không thể khai man.
    return {c: (approved[c].get("hash") or "") for c in required}


@app.post("/api/v1/todos/{item_id}/images")
@app.post("/api/v1/todos/{item_id}/keyframes")
async def submit_todo_image(item_id: str, request: Request):
    """Push a generated image (keyframe or character sheet) back onto the TODO item.

    Supports BOTH:
      1. `multipart/form-data` with fields:
         - `file` (UploadFile: PNG/JPG/WEBP image)
         - `kind` (optional: 'keyframe' | 'character' | 'scene', default 'keyframe')
         - `seq_num` (optional int)
         - `shot_index` (optional int)
         - `name` (optional string)
         - `prompt_used` (optional string)
         - `covered_shot_indexes` (optional JSON array or comma-separated ints)
         - `note` (optional string)
      2. `application/json` matching `TodoImageSubmitJson`:
         - `base64_data` OR `file_path` OR `file_url`
         - `kind`, `seq_num`, `shot_index`, `name`, `prompt_used`, `covered_shot_indexes`, `note`
    """
    auth.require(request, "ingest")
    _require_preflight(request)
    uploader, _ = auth.identity_for(request)
    ctype = (request.headers.get("content-type") or "").lower()
    try:
        if "multipart/form-data" in ctype:
            form = await request.form()
            upload = form.get("file")
            if upload is None or not hasattr(upload, "read"):
                raise HTTPException(422, "multipart form must include 'file'")
            raw_bytes = await upload.read()
            kind = str(form.get("kind") or "keyframe").strip()
            seq_raw = form.get("seq_num")
            seq_num = int(seq_raw) if seq_raw not in (None, "") else None
            shot_raw = form.get("shot_index")
            shot_index = int(shot_raw) if shot_raw not in (None, "") else None
            if kind == "keyframe":
                _require_reference_for_shot(
                    item_id, shot_index, form.get("reference_ids"))
            name = str(form.get("name") or "") or None
            prompt_used = str(form.get("prompt_used") or "") or None
            if kind == "keyframe":
                _require_prompt_matches_contract(item_id, shot_index, prompt_used)
            char_raw = form.get("character_ids")
            declared_chars: list[str] | None = None
            if char_raw not in (None, ""):
                import json as _json
                try:
                    parsed = _json.loads(str(char_raw))
                    declared_chars = [str(c) for c in parsed] if isinstance(parsed, list) else None
                except Exception:
                    declared_chars = [c.strip() for c in str(char_raw).split(",") if c.strip()]
            char_hashes: dict[str, str] = {}
            if kind == "keyframe":
                char_hashes = _check_keyframe_characters(
                    item_id, shot_index, declared_chars)
            cov_raw = form.get("covered_shot_indexes")
            covered: list[int] | None = None
            if cov_raw:
                cov_str = str(cov_raw).strip()
                if cov_str.startswith("["):
                    covered = [int(x) for x in json.loads(cov_str)]
                else:
                    covered = [int(x.strip()) for x in cov_str.split(",") if x.strip()]
            note = str(form.get("note") or "") or None
            force_raw = str(form.get("force") or "").strip().lower()
            force = force_raw in {"1", "true", "yes", "on"}
            res = await run_in_threadpool(
                todos.submit_image,
                item_id,
                kind=kind,
                seq_num=seq_num,
                shot_index=shot_index,
                name=name,
                file_bytes=raw_bytes,
                filename=getattr(upload, "filename", "keyframe.png"),
                prompt_used=prompt_used,
                covered_shot_indexes=covered,
                note=note,
                uploaded_by=uploader,
                force=force,
                # Provenance cho ảnh thật: bắt buộc khi publish dùng ảnh của người
                # khác. Muse tự thu thập reference thì phải khai nguồn ngay đây.
                license=str(form.get("license") or "") or None,
                license_url=str(form.get("license_url") or "") or None,
                author=str(form.get("author") or "") or None,
                source_url=str(form.get("source_url") or "") or None,
                source_engine=str(form.get("source_engine") or "") or None,
            )
        else:
            payload = await request.json()
            body = TodoImageSubmitJson(**payload)
            # Nhánh JSON dùng body.*; gán lại vào biến chung để bước adopt prompt
            # và gắn character-hash ở cuối hàm chạy cho cả hai nhánh.
            kind = body.kind
            shot_index = body.shot_index
            prompt_used = body.prompt_used
            char_hashes = {}
            if body.kind == "keyframe":
                _require_reference_for_shot(
                    item_id, body.shot_index, body.reference_ids)
                _require_prompt_matches_contract(
                    item_id, body.shot_index, body.prompt_used)
                char_hashes = _check_keyframe_characters(
                    item_id, body.shot_index, body.character_ids)
            res = await run_in_threadpool(
                todos.submit_image,
                item_id,
                kind=body.kind,
                seq_num=body.seq_num,
                shot_index=body.shot_index,
                name=body.name,
                base64_data=body.base64_data,
                file_path=Path(body.file_path) if body.file_path else None,
                file_url=body.file_url,
                uploaded_by=uploader,
                prompt_used=body.prompt_used,
                covered_shot_indexes=body.covered_shot_indexes,
                note=body.note,
                force=bool(body.force),
            )
    except KeyError:
        raise HTTPException(404, "todo item not found")
    except ImportRejected as e:
        return JSONResponse(e.report, status_code=e.status_code)
    except ValueError as e:
        raise HTTPException(422, str(e))
    # Gắn hash ảnh nhân vật ĐANG hiệu lực vào keyframe. Đây là mốc để sau này
    # biết keyframe này vẽ từ phiên bản nhân vật nào; đổi ảnh nhân vật thì
    # Ảnh mới nộp cho shot có góp ý re-gen ⇒ đánh dấu đã đọc. Không có bước này
    # thì feedback treo open mãi, shoot quay lại poll dù đã sửa.
    if kind == "keyframe" and shot_index is not None:
        try:
            handled = await run_in_threadpool(
                todos.mark_feedback_handled, item_id, shot_index, uploader)
            if handled:
                res["feedback_handled"] = handled
        except Exception as exc:  # noqa: BLE001 — không làm hỏng upload
            logger.warning("mark feedback handled failed: %s", exc)

    # keyframe cũ tự mất hiệu lực ở bước dispatch.
    if char_hashes and shot_index is not None:
        store.execute(
            "UPDATE shots SET keyframe_character_hashes=? WHERE item_id=? "
            "AND index_num=? AND status != 'superseded'",
            (json.dumps(char_hashes), item_id, int(shot_index)))
    # Prompt thực thi thắng prompt cũ — lệnh gen và việc làm phải khớp nhau.
    if kind == "keyframe":
        adopted = await run_in_threadpool(
            _adopt_used_prompt, item_id, shot_index, prompt_used, uploader)
        if adopted:
            res["prompt_adopted"] = adopted
        # Cổng 95 phải chạy TỰ ĐỘNG. Trước đây task chấm chỉ được tạo khi owner
        # nhớ ra — nghĩa là keyframe có thể được 2 phiếu duyệt, rồi sinh clip,
        # mà chưa từng qua thang 95. Một cổng tuỳ chọn thì không phải cổng.
        gate_task = await run_in_threadpool(
            _auto_gate_keyframe, item_id, shot_index, res.get("seq_num"))
        if gate_task:
            res["blind_gate"] = gate_task
    elif kind == "thumbnail":
        # Thumbnail cũng phải qua cổng: có ảnh mà chưa ai chấm thì không được
        # ráp. Trước đây 21 thumbnail lên thẳng bản cuối, 0 ảnh được chấm.
        gate_task = await run_in_threadpool(
            _auto_gate_thumbnail, item_id, res.get("seq_num"), uploader)
        if gate_task:
            res["blind_gate"] = gate_task
    return await run_in_threadpool(_idempotent, request, res, 201)


@app.api_route("/api/v1/todos/{item_id}/images/{seq_num}/file", methods=["GET", "HEAD"])
def get_todo_image_file(
    item_id: str, seq_num: int, kind: str = "keyframe", download: bool = False, request: Request = None
):
    auth.require(request, "read")
    try:
        p = todos.get_uploaded_image_path(item_id, seq_num, kind=kind)
    except KeyError:
        raise HTTPException(404, f"image {kind} #{seq_num} not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    suf = p.suffix.lower()
    mime = "image/jpeg" if suf in {".jpg", ".jpeg"} else ("image/webp" if suf == ".webp" else "image/png")
    return FileResponse(
        p,
        media_type=mime,
        filename=f"{item_id}_{kind}_{seq_num:04d}{suf}",
        content_disposition_type="attachment" if download else "inline",
    )


@app.patch("/api/v1/todos/{item_id}/images/{seq_num}")
def update_todo_image_meta(
    item_id: str,
    seq_num: int,
    body: TodoImageMetaUpdate,
    kind: str = "reference",
    request: Request = None,
):
    """Viết lại mô tả hình khối / phạm vi shot của một ảnh ĐÃ nộp.

    `note` là nguồn duy nhất sinh `must_show`. Bộ thu ảnh chỉ biết tiêu đề kết
    quả tìm kiếm nên ghi `[unverified] <tiêu đề>`; không có đường sửa thì cách
    duy nhất để sửa một mệnh đề là xoá ảnh rồi thu lại. Đổi note làm thang
    chấm đổi, nên mọi task chấm đang mở của các shot liên quan bị void.
    """
    auth.require(request, "ingest")
    uploader, _ = auth.identity_for(request)
    if kind not in {"reference"}:
        raise HTTPException(
            422,
            "Chỉ sửa được metadata của ảnh thật (kind=reference). Keyframe/thumbnail "
            "không có mô tả vật thật — đổi `shot_index` của chúng qua đường này sẽ "
            "làm lệch `shot_index_for_artifact` mà không cập nhật `shots`.",
        )
    try:
        return todos.update_image_meta(
            item_id,
            seq_num,
            kind=kind,
            note=body.note,
            covered_shot_indexes=body.covered_shot_indexes,
            shot_index=body.shot_index,
            actor=uploader or "api",
        )
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'\"") or "image not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.delete("/api/v1/todos/{item_id}/images/{seq_num}")
def delete_todo_image(
    item_id: str, seq_num: int, kind: str = "keyframe", request: Request = None
):
    auth.require(request, "ingest")
    try:
        return todos.delete_image(item_id, seq_num, kind=kind)
    except KeyError:
        raise HTTPException(404, f"image {kind} #{seq_num} not found in item {item_id}")


@app.api_route("/api/v1/todos/{item_id}/subtitles.srt", methods=["GET", "HEAD"])
def get_todo_srt(item_id: str, download: bool = False, request: Request = None):
    auth.require(request, "read")
    try:
        p = todos.get_subtitle_path(item_id, "srt")
    except KeyError:
        raise HTTPException(404, "todo item not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    return FileResponse(
        p,
        media_type="text/plain; charset=utf-8",
        filename=f"{item_id}_subtitles_en.srt",
        content_disposition_type="attachment" if download else "inline",
    )


@app.api_route("/api/v1/todos/{item_id}/subtitles.ass", methods=["GET", "HEAD"])
def get_todo_ass(item_id: str, download: bool = False, request: Request = None):
    auth.require(request, "read")
    try:
        p = todos.get_subtitle_path(item_id, "ass")
    except KeyError:
        raise HTTPException(404, "todo item not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    return FileResponse(
        p,
        media_type="text/plain; charset=utf-8",
        filename=f"{item_id}_subtitles_en.ass",
        content_disposition_type="attachment" if download else "inline",
    )


def _parse_optional_bool(val) -> bool | None:
    if val in (None, ""):
        return None
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    if s in {"true", "1", "yes"}:
        return True
    if s in {"false", "0", "no"}:
        return False
    return None


def _auto_gate_keyframe(item_id: str, shot_index: int | None,
                        seq_num: int | None) -> dict | None:
    """Tạo task chấm mù 95 ngay khi keyframe được nộp.

    Không có bước này thì "cổng 9.5" là một thủ tục tuỳ chọn: keyframe được 2
    phiếu duyệt, sinh clip, ráp video — và chưa từng bị chấm bằng thang 100.
    Thang chấm lấy từ hợp đồng (`must_show` suy ra, `reference_ids` khai sẵn),
    nên judge chấm đúng điều lệnh đã đòi.

    Lỗi hợp đồng không được làm hỏng upload: artefact đã nằm trên đĩa rồi, và
    cổng sẽ chặn ở bước sau (`contract_invalid`).
    """
    if shot_index is None or seq_num is None:
        return None
    try:
        # Một ảnh, một task. Nộp lại Y NGUYÊN bytes (muse retry sau lỗi mạng)
        # mà mở task mới thì 3 judge chấm lại một tấm ảnh đã có phiếu — judge
        # thật đã bắt được chuyện này ("same artifact bytes as bgt_…, already
        # judged in this run"). Còn nếu ảnh ĐÃ ĐỔI sau khi task mở thì task cũ
        # đang giữ phiếu cho một tấm ảnh khác: phải void, không được để phiếu
        # cũ đóng cổng cho ảnh mới.
        blind_gate._ensure(store)
        img = store.query_one(
            "SELECT sha256 FROM todo_images WHERE item_id=? AND kind='keyframe' "
            "AND seq_num=?", (item_id, int(seq_num)))
        img_sha = str((img or {}).get("sha256") or "")
        open_tasks = store.query(
            "SELECT task_id, artifact_sha FROM blind_gate_tasks WHERE item_id=? "
            "AND artifact_kind='keyframe' AND artifact_seq=? AND status='open' "
            "ORDER BY created_at DESC", (item_id, int(seq_num)))
        for old in open_tasks:
            if str(old.get("artifact_sha") or "") != img_sha:
                store.execute(
                    "UPDATE blind_gate_tasks SET status='void' WHERE task_id=? "
                    "AND status='open'", (old["task_id"],))
        if open_tasks and str(open_tasks[0].get("artifact_sha") or "") == img_sha:
            return {"task_id": open_tasks[0]["task_id"], "reused": True}

        shot = store.query_one(
            "SELECT narration, on_screen_text, audio_start_sec, audio_end_sec, keyframe_uploaded_by "
            "FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (item_id, int(shot_index)))
        if not shot or not (shot.get("narration") or "").strip():
            return None
        ct = contract.build(store, item_id, int(shot_index))
        body = {
            "item_id": item_id,
            "artifact_kind": "keyframe",
            "artifact_seq": int(seq_num),
            "generator": shot.get("keyframe_uploaded_by") or None,
            "narration": shot["narration"],
            "on_screen_text": shot.get("on_screen_text"),
            "reference_ids": ct["reference_ids"],
            "must_not_show": ct.get("must_not_show") or [],
            "duration_sec": round(
                max(0.0, float(shot.get("audio_end_sec") or 0.0)
                    - float(shot.get("audio_start_sec") or 0.0)), 3),
        }
        task = blind_gate.create_task(store, body, "auto")
        return {"task_id": task["task_id"], "must_show": len(task["must_show"]),
                "reference_ids": task["reference_ids"],
                "threshold": task.get("threshold")}
    except Exception as exc:  # noqa: BLE001 — không được chặn upload vì việc chấm
        logger.warning("auto gate failed for %s shot %s: %s", item_id, shot_index, exc)
        return None


def _backfill_thumbnail_gate(store, prod_queue) -> None:
    """Bù task chấm cho thumbnail đã có từ trước khi cổng tồn tại.

    Item v2 có thumbnail nhưng chưa từng có task chấm (hoặc task cũ đã bị
    void) thì cổng ráp sẽ chặn mà không ai được giao vẽ lại — kẹt im lặng.
    Tạo task tại đây để `blind_gate.next_task` ngay dưới trả nó trong cùng
    request. Bỏ qua item v1: job cũ không bị luật mới quay lại chặn.
    """
    try:
        active = prod_queue.active_item(store)
        if not active:
            return
        row = store.query_one("SELECT pipeline_version FROM items WHERE id=?", (active,))
        if int((row or {}).get("pipeline_version") or 1) < 2:
            return
        img = store.query_one(
            "SELECT seq_num FROM todo_images WHERE item_id=? AND kind='thumbnail' "
            "ORDER BY seq_num LIMIT 1", (active,))
        if not img:
            return
        has = store.query_one(
            "SELECT 1 AS ok FROM blind_gate_tasks WHERE item_id=? "
            "AND artifact_kind='thumbnail' AND status != 'void'", (active,))
        if has:
            return
        _auto_gate_thumbnail(active, int(img["seq_num"]), None)
    except Exception as exc:  # noqa: BLE001 — không được làm hỏng work/next
        logger.warning("backfill thumbnail gate failed: %s", exc)


def _auto_gate_thumbnail(item_id: str, seq_num: int | None,
                         generator: str | None = None) -> dict | None:
    """Tạo task chấm mù thumbnail (THUMBNAIL_PASS=90) ngay khi thumbnail được nộp.

    Trước đây thumbnail chỉ cần CÓ MẶT là đủ điều kiện ráp: 21 ảnh đã lên mà
    cả hệ thống mới có 1 task chấm. Thumbnail là thứ quyết định người ta có
    bấm xem hay không, mà lại là artefact duy nhất không có cổng.

    Chỉ áp cho pipeline v2 (cùng quy ước với `_auto_gate_clip`): job v1 đã
    chạy xong không bị luật mới quay lại chặn.
    """
    if seq_num is None:
        return None
    try:
        item_row = store.query_one(
            "SELECT pipeline_version, title FROM items WHERE id=?", (item_id,))
        if int((item_row or {}).get("pipeline_version") or 1) < 2:
            return None
        blind_gate._ensure(store)
        img = store.query_one(
            "SELECT sha256 FROM todo_images WHERE item_id=? AND kind='thumbnail' "
            "AND seq_num=?", (item_id, int(seq_num)))
        img_sha = str((img or {}).get("sha256") or "")
        existing = store.query(
            "SELECT task_id, artifact_sha, status FROM blind_gate_tasks WHERE item_id=? "
            "AND artifact_kind='thumbnail' AND status != 'void' "
            "ORDER BY created_at DESC", (item_id,))
        matching = [t for t in existing if str(t.get("artifact_sha") or "") == img_sha]
        for old in existing:
            if str(old.get("artifact_sha") or "") != img_sha:
                store.execute(
                    "UPDATE blind_gate_tasks SET status='void' WHERE task_id=?",
                    (old["task_id"],))
        if matching:
            return {"task_id": matching[0]["task_id"], "reused": True}

        first_shot = store.query_one(
            "SELECT narration FROM shots WHERE item_id=? AND status != 'superseded' "
            "ORDER BY index_num LIMIT 1", (item_id,))
        hook = str((first_shot or {}).get("narration") or "").strip()
        title = str((item_row or {}).get("title") or "").strip()
        narration = (hook or title)[:300]
        if not narration:
            return None
        task = blind_gate.create_task(store, {
            "item_id": item_id,
            "artifact_kind": "thumbnail",
            "artifact_seq": int(seq_num),
            "generator": generator,
            "narration": narration,
            "on_screen_text": title[:120] or None,
            "must_show": [],
            "must_not_show": ["watermark"],
        }, "auto")
        if img_sha:
            store.execute(
                "UPDATE blind_gate_tasks SET artifact_sha=? WHERE task_id=?",
                (img_sha, task["task_id"]))
        return {"task_id": task["task_id"], "threshold": task.get("threshold")}
    except Exception as exc:  # noqa: BLE001 — không được chặn upload vì việc chấm
        logger.warning("auto thumbnail gate failed for %s: %s", item_id, exc)
        return None


def _auto_gate_clip(
    item_id: str,
    shot_indexes: list[int],
    seq_num: int | None,
    generator: str | None = None,
) -> dict | None:
    """Tạo task chấm mù clip ngay khi clip được nộp cho job pipeline_version >= 2."""
    if seq_num is None or not shot_indexes:
        return None
    try:
        item_row = store.query_one("SELECT pipeline_version FROM items WHERE id=?", (item_id,))
        if int((item_row or {}).get("pipeline_version") or 1) < 2:
            return None
        blind_gate._ensure(store)
        vid = store.query_one(
            "SELECT sha256 FROM todo_videos WHERE item_id=? AND seq_num=?",
            (item_id, int(seq_num)),
        )
        vid_sha = str((vid or {}).get("sha256") or "")
        existing = store.query(
            "SELECT task_id, artifact_sha, status FROM blind_gate_tasks WHERE item_id=? "
            "AND artifact_kind='clip' AND artifact_seq=? AND status != 'void' "
            "ORDER BY created_at DESC",
            (item_id, int(seq_num)),
        )
        # Clip bị THAY THẾ: task cũ — dù đang `open`, `passed` hay `failed` —
        # trỏ vào bytes không còn tồn tại. Để nguyên thì board vẫn thấy shot
        # "đã qua cổng" trong khi clip đang dùng là clip mới chưa ai chấm. Nộp
        # lại Y NGUYÊN bytes (muse retry) thì dùng lại task, không chấm lại.
        matching = [t for t in existing if str(t.get("artifact_sha") or "") == vid_sha]
        for old in existing:
            if str(old.get("artifact_sha") or "") != vid_sha:
                store.execute(
                    "UPDATE blind_gate_tasks SET status='void' WHERE task_id=?",
                    (old["task_id"],),
                )
        if matching:
            return {"task_id": matching[0]["task_id"], "reused": True}

        primary_idx = int(shot_indexes[0])
        shot = store.query_one(
            "SELECT narration, on_screen_text, audio_start_sec, audio_end_sec "
            "FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
            (item_id, primary_idx),
        )
        if not shot or not (shot.get("narration") or "").strip():
            return None
        ct = contract.build(store, item_id, primary_idx)
        body = {
            "item_id": item_id,
            "artifact_kind": "clip",
            "artifact_seq": int(seq_num),
            "generator": generator,
            "narration": shot["narration"],
            "on_screen_text": shot.get("on_screen_text"),
            "reference_ids": ct["reference_ids"],
            "must_not_show": ct.get("must_not_show") or [],
            "duration_sec": round(
                max(0.0, float(shot.get("audio_end_sec") or 0.0)
                    - float(shot.get("audio_start_sec") or 0.0)), 3),
        }
        task = blind_gate.create_task(store, body, "auto")
        if vid_sha:
            store.execute(
                "UPDATE blind_gate_tasks SET artifact_sha=? WHERE task_id=?",
                (vid_sha, task["task_id"]),
            )
        return {"task_id": task["task_id"], "threshold": task.get("threshold")}
    except Exception as exc:  # noqa: BLE001
        logger.warning("auto clip gate failed for %s seq %s: %s", item_id, seq_num, exc)
        return None


def _require_prompt_matches_contract(item_id: str, shot_index: int | None,
                                     prompt_used: str | None) -> None:
    """Ảnh phải được vẽ bằng ĐÚNG lệnh đang lưu, không phải một bản rút gọn.

    Su co 2026-12-05 (lan hai): muse-08 nộp keyframe kèm `prompt_used` 692 ký tự
    trong khi lệnh của bản ghi là 1.059 ký tự. `adoptable` từ chối ghi đè — đúng,
    vì bản rút gọn làm lệnh yếu đi — nhưng ảnh VẪN được nhận. Kết quả: ảnh vẽ
    thiếu 4 mệnh đề, rồi bị chấm bằng thang 8 mệnh đề. Judge hard-fail vì
    "silhouette ogive, taller than wide" — điều bản rút gọn không hề nói.

    Từ chối ở cửa. Một artefact không được vẽ bằng lệnh của bản ghi thì không
    được chấm bằng lệnh của bản ghi.
    """
    if shot_index is None:
        return
    ct = contract.build(store, item_id, int(shot_index))
    if not ct["shot_exists"] or not ct["reference_ids"]:
        # Job không có ảnh thật: giữ luồng cũ, không bắt khai prompt.
        return
    used = " ".join(str(prompt_used or "").split())
    if not used:
        raise ApiError(
            422,
            f"Shot {shot_index} có ảnh thật: bắt buộc gửi `prompt_used` — prompt "
            "đã thực sự sinh ra ảnh. Không có nó thì không ai biết ảnh được vẽ "
            "theo lệnh nào, và judge sẽ chấm nó bằng một lệnh khác.",
            "prompt_used_required",
        )
    ok, why = contract.adoptable(store, item_id, int(shot_index), used)
    if not ok:
        detail = why[0]["detail"] if why else ""
        raise ApiError(
            422,
            f"`prompt_used` không đạt hợp đồng của shot {shot_index}: {detail} "
            "Vẽ lại bằng chính `visual_prompt` của shot (hoặc bản bao trùm nó), "
            "rồi nộp kèm đúng prompt đó.",
            "prompt_not_contract",
        )


def _require_approved_keyframe(item_id: str, shot_indexes: list[int]) -> None:
    """Không gen clip từ keyframe đã bị bỏ.

    Su co 2026-12-05: gate mù trả keyframe shot 2/3 về `rejected`, nhưng muse
    vẫn up clip cho đúng hai shot đó — vì `POST /videos` không kiểm trạng thái
    keyframe. Clip dựng trên ảnh đã bị bỏ là tiền gen đổ xuống cống, và nó lại
    làm board báo "xanh" nên không ai vẽ lại keyframe.

    Chỉ chặn `rejected` (đã có người kết luận sai). `missing` vẫn cho qua để
    không phá luồng cũ của các job không bật cổng keyframe.
    """
    for idx in shot_indexes:
        row = store.query_one(
            "SELECT keyframe_status FROM shots WHERE item_id=? AND index_num=? "
            "AND status != 'superseded'",
            (item_id, int(idx)),
        )
        if row and (row.get("keyframe_status") or "") == "rejected":
            raise ApiError(
                409,
                f"Keyframe shot {idx} đã bị bỏ (rejected) — vẽ lại keyframe trước "
                "rồi mới gen clip. Clip dựng trên ảnh đã bị bỏ sẽ bị loại.",
                "keyframe_rejected",
            )
        # Vật CÓ THẬT mà không có keyframe: clip sinh ra từ trí nhớ, không phải
        # từ ảnh thật. Đây đúng là cách ba keyframe 2026-12-05 ra đời. Chỉ áp
        # cho shot có ảnh tham chiếu — job cũ không có ảnh thật vẫn đi đường cũ.
        if not row:
            continue
        has_refs = store.query_one(
            "SELECT 1 FROM todo_images WHERE item_id=? AND kind='reference' "
            "AND shot_index=? LIMIT 1", (item_id, int(idx)))
        has_kf = store.query_one(
            "SELECT 1 FROM todo_images WHERE item_id=? AND kind='keyframe' "
            "AND (shot_index=? OR seq_num=?) LIMIT 1",
            (item_id, int(idx), int(idx)))
        if has_refs and not has_kf:
            raise ApiError(
                409,
                f"Shot {idx} có ảnh thật nhưng chưa có keyframe. Gen clip từ trí "
                "nhớ là bịa hình khối — vẽ keyframe, cho qua cổng 95, rồi mới "
                "gen clip.",
                "keyframe_required",
            )
        # Lệnh gen đã đổi sau khi keyframe được vẽ: ảnh đó là ảnh của câu chữ
        # cũ. Gen clip từ nó là nối một clip vào một khung hình không còn thuộc
        # lệnh hiện tại.
        if has_kf and contract.keyframe_is_stale(store, item_id, int(idx)):
            raise ApiError(
                409,
                f"Keyframe shot {idx} được vẽ bằng một lệnh gen KHÁC lệnh đang "
                "lưu. Vẽ lại keyframe theo lệnh hiện tại rồi mới gen clip.",
                "keyframe_stale",
            )
        # Keyframe đang chờ duyệt: chưa ai kết luận ảnh đó đúng. Gen clip từ nó
        # là trả tiền cho một khung hình có thể bị bỏ ngay sau đó — và khi bị
        # bỏ, clip cũng bị xoá theo, thành hai lần đốt credit.
        # Đo trên prod 2026-12-05: shot 2 của pilot đã có clip trong khi keyframe
        # còn `pending_review`, vì luật cũ chỉ chặn `rejected`.
        if has_kf:
            kf_row = store.query_one(
                "SELECT keyframe_status FROM shots WHERE item_id=? AND index_num=? "
                "AND status != 'superseded'", (item_id, int(idx)))
            kf_state = (kf_row or {}).get("keyframe_status") or ""
            if kf_state == "pending_review" and not board._keyframe_gate_closed(
                    item_id, {"index_num": int(idx)}):
                raise ApiError(
                    409,
                    f"Keyframe shot {idx} đang chờ duyệt — chưa có kết luận. "
                    "Duyệt xong (đủ phiếu) rồi mới gen clip.",
                    "keyframe_not_approved",
                )


@app.post("/api/v1/todos/{item_id}/videos")
async def submit_todo_video(item_id: str, request: Request):
    """Accepts an external video clip sequentially (seq_num = 1, 2, 3...).

    Supports BOTH:
      1. `multipart/form-data` with fields:
         - `file` (UploadFile: MP4 video)
         - `seq_num` (optional int, auto-increments if omitted)
         - `covered_shot_indexes` (optional JSON array or comma-separated ints, e.g. "1,2,3")
         - `note` (optional string)
      2. `application/json` matching `TodoVideoSubmitJson`:
         - `file_path` (path under VIDEO_DATA_DIR) or `file_url` (allowlisted URL)
         - `seq_num` (optional int)
         - `covered_shot_indexes` (optional list[int])
         - `note` (optional string)
    """
    auth.require(request, "ingest")
    _require_preflight(request)
    caller, _ = auth.identity_for(request)
    _rate_guard(caller, "upload")
    ctype = (request.headers.get("content-type") or "").lower()
    shot_index: int | None = None
    declared_generator: str | None = None
    addresses_review_id: str | None = None
    staging_changed: bool | None = None
    try:
        if "multipart/form-data" in ctype:
            form = await request.form()
            si_raw = form.get("shot_index")
            if si_raw not in (None, ""):
                shot_index = int(si_raw)
            dg_raw = form.get("declared_generator")
            if dg_raw not in (None, ""):
                declared_generator = str(dg_raw)
            ar_raw = form.get("addresses_review_id")
            if ar_raw not in (None, ""):
                addresses_review_id = str(ar_raw).strip()
            staging_changed = _parse_optional_bool(form.get("staging_changed"))

            upload = form.get("file")
            if upload is None or not hasattr(upload, "read"):
                raise HTTPException(422, "multipart form must include 'file'")
            seq_raw = form.get("seq_num")
            seq_num = int(seq_raw) if seq_raw not in (None, "") else None
            cov_raw = form.get("covered_shot_indexes")
            covered: list[int] | None = None
            if cov_raw:
                cov_str = str(cov_raw).strip()
                if cov_str.startswith("["):
                    covered = [int(x) for x in json.loads(cov_str)]
                else:
                    covered = [int(x.strip()) for x in cov_str.split(",") if x.strip()]
            note = str(form.get("note") or "") or None
            # B2: chặn lối đi vòng quality gate — upload phải gắn shot
            # (shot_index đơn hoặc covered_shot_indexes gộp). Riêng orphan clip
            # chủ đích (covered=[] — clip ngoài kịch bản) được phép: rơi vào
            # bucket 'ngoài board' của summary, không âm thầm vào board.
            covered_present = cov_raw not in (None, "")
            if shot_index is None and not covered and not covered_present:
                raise ApiError(
                    422,
                    "Upload phải gắn shot: gửi 'shot_index' (1 shot) hoặc "
                    "'covered_shot_indexes' (gộp nhiều shot) — video không gắn "
                    "shot không vào board và sẽ bị từ chối.",
                    "shot_binding_required",
                )
            idem_payload = {
                "shot_index": shot_index,
                "seq_num": seq_num,
                "covered": covered,
                "declared_generator": declared_generator,
                "addresses_review_id": addresses_review_id,
                "staging_changed": staging_changed,
            }
            _require_approved_keyframe(
                item_id, list(covered or ([shot_index] if shot_index else [])))

            def _run_multipart():
                # Đọc media Ở ĐÂY, không phải trước khi claim key: preflight phải
                # từ chối được trước khi tốn vài chục MB, mà replay phải thoát
                # trước preflight. Chỉ đọc sau khi cả hai đã quyết xong.
                upload.file.seek(0)
                raw_bytes = upload.file.read()
                res = todos.submit_video(
                    item_id,
                    seq_num=seq_num,
                    file_bytes=raw_bytes,
                    filename=getattr(upload, "filename", "video.mp4"),
                    covered_shot_indexes=covered,
                    note=note,
                    actor=caller,
                )
                if shot_index is not None:
                    res["board_shot"] = board.record_board_upload(
                        item_id,
                        shot_index,
                        caller,
                        res["video"]["sha256"],
                        declared_generator=declared_generator,
                    )
                elif covered:
                    res["board_shots"] = board.record_board_upload_covered(
                        item_id,
                        covered,
                        caller,
                        res["video"]["sha256"],
                        declared_generator=declared_generator,
                    )
                # Clip mới = đã đọc góp ý re-gen. Nếu feedback là về clip, phải
                # đánh dấu ở đây chứ không chỉ ở upload keyframe.
                handled: list[str] = []
                cov_ix = [shot_index] if shot_index is not None else (covered or [])
                for ix in cov_ix:
                    handled.extend(todos.mark_feedback_handled(item_id, ix, caller))
                if handled:
                    res["feedback_handled"] = handled
                gate_clip = _auto_gate_clip(item_id, cov_ix, res.get("seq_num"), generator=caller)
                if gate_clip:
                    res["blind_gate_task"] = gate_clip
                return res

            if shot_index is not None:
                return await run_in_threadpool(
                    _idempotent_call,
                    request,
                    idem_payload,
                    _run_multipart,
                    201,
                    replay_status_200=True,
                    add_replay_flag=True,
                    reject_cross_caller=True,
                    preflight=lambda: board.preflight_upload(
                        item_id,
                        shot_index,
                        caller,
                        addresses_review_id=addresses_review_id,
                        staging_changed=staging_changed,
                    ),
                )
            # B2: upload gộp (covered, không shot_index) — preflight từng shot
            # được phủ trước khi đọc media, rồi board áp cho từng shot.
            return await run_in_threadpool(
                _idempotent_call,
                request,
                idem_payload,
                _run_multipart,
                201,
                replay_status_200=True,
                add_replay_flag=True,
                reject_cross_caller=True,
                preflight=lambda: board.preflight_upload_covered(item_id, covered, caller),
            )
            res = await run_in_threadpool(_run_multipart)
            return await run_in_threadpool(_idempotent, request, res, 201)
        else:
            payload = await request.json()
            if isinstance(payload, dict):
                if payload.get("shot_index") not in (None, ""):
                    shot_index = int(payload["shot_index"])
                if payload.get("declared_generator") not in (None, ""):
                    declared_generator = str(payload["declared_generator"])
                if payload.get("addresses_review_id") not in (None, ""):
                    addresses_review_id = str(payload["addresses_review_id"]).strip()
                staging_changed = _parse_optional_bool(payload.get("staging_changed"))

            body = TodoVideoSubmitJson(**payload)
            # B2: gate áp cho cả nhánh JSON (orphan chủ đích covered=[] được phép)
            if (shot_index is None and not body.covered_shot_indexes
                    and "covered_shot_indexes" not in payload):
                raise ApiError(
                    422,
                    "Upload phải gắn shot: gửi 'shot_index' (1 shot) hoặc "
                    "'covered_shot_indexes' (gộp nhiều shot) — video không gắn "
                    "shot không vào board và sẽ bị từ chối.",
                    "shot_binding_required",
                )
            _require_approved_keyframe(
                item_id,
                list(body.covered_shot_indexes or ([shot_index] if shot_index else [])),
            )

            def _run_json():
                res = todos.submit_video(
                    item_id,
                    seq_num=body.seq_num,
                    file_path=Path(body.file_path) if body.file_path else None,
                    file_url=body.file_url,
                    covered_shot_indexes=body.covered_shot_indexes,
                    note=body.note,
                    actor=caller,
                )
                if shot_index is not None:
                    res["board_shot"] = board.record_board_upload(
                        item_id,
                        shot_index,
                        caller,
                        res["video"]["sha256"],
                        declared_generator=declared_generator,
                    )
                elif body.covered_shot_indexes:
                    res["board_shots"] = board.record_board_upload_covered(
                        item_id,
                        body.covered_shot_indexes,
                        caller,
                        res["video"]["sha256"],
                        declared_generator=declared_generator,
                    )
                handled: list[str] = []
                cov_ix = (
                    [shot_index] if shot_index is not None
                    else (body.covered_shot_indexes or [])
                )
                for ix in cov_ix:
                    handled.extend(todos.mark_feedback_handled(item_id, ix, caller))
                if handled:
                    res["feedback_handled"] = handled
                gate_clip = _auto_gate_clip(item_id, cov_ix, res.get("seq_num"), generator=caller)
                if gate_clip:
                    res["blind_gate_task"] = gate_clip
                return res

            if shot_index is not None:
                return await run_in_threadpool(
                    _idempotent_call,
                    request,
                    payload if isinstance(payload, dict) else {},
                    _run_json,
                    201,
                    replay_status_200=True,
                    add_replay_flag=True,
                    reject_cross_caller=True,
                    preflight=lambda: board.preflight_upload(
                        item_id,
                        shot_index,
                        caller,
                        addresses_review_id=addresses_review_id,
                        staging_changed=staging_changed,
                    ),
                )
            res = await run_in_threadpool(_run_json)
            return await run_in_threadpool(_idempotent, request, res, 201)
    except video_qc.VideoQCError as e:
        if e.code in {"clip_static_or_frozen", "clip_ken_burns"}:
            try:
                store.execute(
                    "INSERT INTO events (id,item_id,shot_id,type,actor,payload_json,at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (new_id("evt"), item_id, None, "clip.qc_rejected", caller,
                     json.dumps({"code": e.code, "metrics": e.metrics}, ensure_ascii=False)[:2000],
                     time.time()),
                )
                presence.note_static_clip_fail(store, caller)
            except Exception:  # noqa: BLE001 — ghi nhận cooldown không được che lỗi 422
                logger.warning("note qc reject failed for %s", caller, exc_info=True)
        raise ApiError(e.status_code, e.message, e.code)
    except BoardError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except KeyError:
        raise HTTPException(404, "todo item not found")
    except ImportRejected as e:
        return JSONResponse(e.report, status_code=e.status_code)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.api_route("/api/v1/todos/{item_id}/videos/{seq_num}/file", methods=["GET", "HEAD"])
def get_todo_video_file(item_id: str, seq_num: int, download: bool = False, request: Request = None):
    auth.require(request, "read")
    try:
        p = todos.get_uploaded_video_path(item_id, seq_num)
    except KeyError:
        raise HTTPException(404, f"video #{seq_num} not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    return FileResponse(
        p,
        media_type="video/mp4",
        filename=f"{item_id}_seq_{seq_num:04d}.mp4",
        content_disposition_type="attachment" if download else "inline",
    )


@app.delete("/api/v1/todos/{item_id}/videos/{seq_num}")
def delete_todo_video(item_id: str, seq_num: int, request: Request = None):
    auth.require(request, "ingest")
    try:
        return todos.delete_video(item_id, seq_num)
    except KeyError:
        raise HTTPException(404, f"video #{seq_num} not found in item {item_id}")


@app.post("/api/v1/todos/{item_id}/board/repair-orphans")
async def repair_orphan_board_state(item_id: str, request: Request):
    """Mot lan: tra cac shot co video_hash/keyframe cu nhung artefact da bi xoa.

    `dry_run=true` (mac dinh) chi bao cao; gui `{"dry_run": false}` moi ghi.
    """
    auth.require(request, "manager")
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    try:
        return todos.repair_orphan_board_state(
            item_id, dry_run=bool(payload.get("dry_run", True)))
    except KeyError:
        raise HTTPException(404, "todo item not found")


# -- Shot Checklist & Per-Shot Duration Tracking for Agent -------------------

@app.get("/api/v1/todos/{item_id}/shot-checklist")
@app.get("/api/v1/todos/{item_id}/shots-status")
def get_todo_shot_checklist(item_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        return todos.get_shot_checklist(item_id)
    except KeyError:
        raise HTTPException(404, "todo item not found")


@app.patch("/api/v1/todos/{item_id}/shot-checklist")
@app.post("/api/v1/todos/{item_id}/shot-checklist")
async def update_todo_shot_checklist(item_id: str, request: Request):
    auth.require(request, "ingest")
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(422, "Invalid JSON payload")
    try:
        if isinstance(payload, dict) and "updates" in payload:
            body = ShotChecklistBatchUpdate(**payload)
            updates_list = [u.model_dump(exclude_none=True) for u in body.updates]
            return await run_in_threadpool(
                todos.update_shot_checklist,
                item_id,
                updates=updates_list,
                check_all_with_video=body.check_all_with_video,
                uncheck_missing=body.uncheck_missing,
                actor="user",
            )
        elif isinstance(payload, dict) and (
            payload.get("check_all_with_video") or payload.get("uncheck_missing")
        ):
            body = ShotChecklistBatchUpdate(**payload)
            return await run_in_threadpool(
                todos.update_shot_checklist,
                item_id,
                updates=[],
                check_all_with_video=body.check_all_with_video,
                uncheck_missing=body.uncheck_missing,
                actor="user",
            )
        elif isinstance(payload, dict):
            single = ShotCheckUpdate(**payload)
            return await run_in_threadpool(
                todos.update_shot_checklist,
                item_id,
                updates=[single.model_dump(exclude_none=True)],
                actor="user",
            )
        elif isinstance(payload, list):
            updates_list = [ShotCheckUpdate(**u).model_dump(exclude_none=True) for u in payload]
            return await run_in_threadpool(todos.update_shot_checklist, item_id, updates=updates_list, actor="user")
        else:
            raise ValueError("Invalid shot checklist update payload")
    except KeyError:
        raise HTTPException(404, "todo item not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


def _is_board_privileged(caller: str, scope: str) -> bool:
    """Ai được thấy điểm review của người khác + `?reveal=1`.

    Dùng scope `manager` (hoặc `admin`) thay vì so tên cứng: tên agent là dữ
    liệu cấu hình, không phải capability. Trước đây hàm này so tên
    `{"owner", "muse-manager"}`, nghĩa là đổi tên agent là mất quyền, còn đặt
    tên trùng là được quyền — cả hai đều sai.
    """
    return scope in {"manager", "admin"} or caller == "owner"


def _require_preflight(request: Request) -> None:
    """Chan upload khi identity chua ack dung version guide."""
    caller, scope = auth.identity_for(request)
    if scope == "admin":
        return
    try:
        preflight.require(store, caller)
    except preflight.PreflightError as e:
        raise ApiError(e.status_code, e.message, e.code)


def _require_topic_rubric(request: Request) -> None:
    """Chan chấm đề xuất khi chưa đọc guide chấm đề tài.

    Tách khỏi `_require_preflight`: guide này chỉ liên quan khâu đề tài, không
    được chặn người chỉ vẽ ảnh / chấm artefact.
    """
    caller, scope = auth.identity_for(request)
    if scope == "admin":
        return
    try:
        preflight.require_topic_rubric(store, caller)
    except preflight.PreflightError as e:
        raise ApiError(e.status_code, e.message, e.code)


def _require_reference_for_shot(item_id: str, shot_index: int | None,
                                raw_ids) -> None:
    """Shot có ảnh thật thì keyframe phải khai đã dùng ảnh nào.

    Không kiểm tra nội dung ảnh ở đây (đó là việc của gate mù), nhưng chặn
    chuyện vẽ tay không mở reference. `raw_ids` nhận list[int] hoặc chuỗi
    "101,102".
    """
    if shot_index is None:
        return
    try:
        refs = todos.list_images(item_id, kind="reference")
    except Exception:
        return
    valid = {
        int(r["seq_num"]) for r in refs
        if r.get("shot_index") is not None and int(r["shot_index"]) == int(shot_index)
    }
    if not valid:
        return
    if isinstance(raw_ids, str):
        ids = [int(x) for x in raw_ids.replace("[", "").replace("]", "").split(",") if x.strip()]
    elif isinstance(raw_ids, (list, tuple)):
        ids = [int(x) for x in raw_ids]
    else:
        ids = []
    if not ids or not set(ids).issubset(valid):
        raise ApiError(
            422,
            "Shot này có ảnh reference thật. Gửi `reference_ids` = các seq_num "
            f"đã dùng để vẽ (hợp lệ: {sorted(valid)}). Không vẽ tay không mở reference.",
            "reference_required",
        )


@app.get("/api/v1/todos/{item_id}/shots/next")
def get_next_board_shot(item_id: str, mode: str | None = None, request: Request = None):
    auth.require(request, "read")
    caller, scope = auth.identity_for(request)
    try:
        return board.next_shot(
            item_id, caller, privileged=_is_board_privileged(caller, scope), mode=mode
        )
    except video_qc.VideoQCError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except BoardError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except KeyError:
        raise HTTPException(404, "todo item not found")


@app.get("/api/v1/todos/{item_id}/shots/{shot_index}")
def get_single_board_shot(
    item_id: str, shot_index: int, reveal: int = 0, request: Request = None
):
    auth.require(request, "read")
    caller, scope = auth.identity_for(request)
    # ?reveal=1 chỉ có tác dụng với manager/owner; agent thường bị bỏ qua im lặng (không 403).
    privileged = _is_board_privileged(caller, scope)
    try:
        return board.get_shot(item_id, shot_index, caller=caller, privileged=privileged)
    except video_qc.VideoQCError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except BoardError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except KeyError:
        raise HTTPException(404, "todo item not found")


@app.post("/api/v1/todos/{item_id}/shots/{shot_index}/reviews")
async def post_shot_review(item_id: str, shot_index: int, request: Request):
    auth.require(request, "ingest")
    _require_preflight(request)
    caller, _ = auth.identity_for(request)
    try:
        payload = await request.json()
    except Exception:
        raise ApiError(422, "Invalid JSON payload", "validation_error")
    if not isinstance(payload, dict):
        raise ApiError(422, "Review body must be a JSON object", "validation_error")
    _rate_guard(caller, "review")
    try:
        return await run_in_threadpool(
            _idempotent_call,
            request,
            payload,
            lambda: board.submit_review(item_id, shot_index, caller, payload),
            201,
            replay_status_200=True,
            add_replay_flag=True,
            reject_cross_caller=True,
        )
    except video_qc.VideoQCError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except BoardError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except KeyError:
        raise HTTPException(404, "todo item not found")


@app.post("/api/v1/todos/{item_id}/shots/{shot_index}/gen-claim")
def post_gen_claim(item_id: str, shot_index: int, request: Request = None):
    """3c.1: giữ shot để gen/upload (lease 20 phút).

    Gọi TRƯỚC khi tiêu tiền gen. Shot đã bị người khác giữ (lease còn hạn) thì
    409 `shot_taken` — muse thứ hai bỏ, không đốt thêm một lượt gen.
    """
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        return board.claim_for_generation(item_id, shot_index, caller)
    except video_qc.VideoQCError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except BoardError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except KeyError:
        raise HTTPException(404, "todo item not found")


@app.delete("/api/v1/todos/{item_id}/shots/{shot_index}/gen-claim")
def delete_gen_claim(item_id: str, shot_index: int, request: Request = None):
    """Nhả chỗ sớm khi muse bỏ việc. Chỉ người đang giữ mới nhả được.

    Query `reason` (vd "budget exhausted for video") → server đặt cooldown
    `clip_gen` để clip tự chuyển sang muse khác còn quota.
    """
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    reason = request.query_params.get("reason") if request is not None else None
    return board.release_gen_claim(item_id, shot_index, caller, reason=reason)


@app.get("/api/v1/system/flags")
def get_system_flags(request: Request = None):
    """Trạng thái công tắc vận hành — hiện chỉ `freeze` (mục 3c.3)."""
    auth.require(request, "read")
    return {"freeze": service_flags.freeze_state(store)}


@app.post("/api/v1/system/freeze")
async def post_system_freeze(request: Request):
    """Đóng băng nhận việc (tương đương `/dung` bên Telegram). Không chặn đọc/sửa."""
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    reason = (payload or {}).get("reason") if isinstance(payload, dict) else None
    return {"freeze": service_flags.set_freeze(store, True, caller, reason)}


@app.post("/api/v1/system/unfreeze")
def post_system_unfreeze(request: Request = None):
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    return {"freeze": service_flags.set_freeze(store, False, caller)}


@app.get("/api/v1/system/work-priority")
def get_work_priority(request: Request):
    auth.require(request, "read")
    return {"work_priority": service_flags.work_priority_state(store)}


@app.post("/api/v1/system/work-priority")
def set_work_priority(request: Request, body: dict | None = None):
    auth.require(request, "admin")
    caller, _ = auth.identity_for(request)
    priority = (body or {}).get("priority")
    reason = ((body or {}).get("reason") or "").strip() or None
    try:
        st = service_flags.set_work_priority(store, priority, caller, reason)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"work_priority": st}


@app.delete("/api/v1/system/work-priority")
def clear_work_priority(request: Request):
    auth.require(request, "admin")
    caller, _ = auth.identity_for(request)
    return {"work_priority": service_flags.set_work_priority(store, "default", caller)}


@app.post("/api/v1/system/directives")
def post_system_directive(request: Request, body: dict | None = None):
    """Owner giao việc trực tiếp cho một muse (mặc định muse-02) — ưu tiên số 1."""
    auth.require(request, "admin")
    try:
        row = directives.create(store, (body or {}).get("message"), (body or {}).get("target"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"ok": True, "directive": row}


@app.get("/api/v1/system/directives")
def get_system_directives(request: Request = None, limit: int = 100):
    auth.require(request, "admin")
    return {"directives": directives.list_all(store, limit)}


@app.post("/api/v1/muse/directives/{directive_id}/done")
def post_muse_directive_done(directive_id: str, request: Request, body: dict | None = None):
    """Muse đúng `target` nộp báo cáo cho directive đã nhận."""
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        row = directives.done(store, directive_id, caller, (body or {}).get("reply") or "")
    except LookupError:
        raise HTTPException(status_code=404, detail="directive not found")
    except PermissionError:
        raise HTTPException(status_code=403, detail="chỉ muse được giao mới được nộp")
    return {"ok": True, "directive": row}


@app.get("/api/v1/style")
def get_style_lock(request: Request = None):
    """Khối style đang áp — muse đọc để vẽ đúng phong cách."""
    auth.require(request, "read")
    from .config import STYLE_LOCK
    return {
        "version": (STYLE_LOCK or {}).get("version"),
        "status": (STYLE_LOCK or {}).get("status"),
        "default_profile": (STYLE_LOCK or {}).get("default_profile", "3d_exploded"),
        "style_block": (STYLE_LOCK or {}).get("style_block") or "",
        "profiles": (STYLE_LOCK or {}).get("profiles") or {},
    }


@app.get("/api/v1/muse/scoreboard")
def get_muse_scoreboard(days: int = 7, request: Request = None):
    """3c.4: đếm chi phí/chất lượng theo từng muse. Đọc, không ghi.

    Nguồn: `shots.uploaded_by` + `shots.declared_generator` + `shots.video_version`
    (version > 1 = đã phải làm lại) + `shot_reviews.reviewer/verdict`.
    """
    auth.require(request, "manager")
    days = max(1, min(int(days or 7), 90))
    cutoff = time.time() - days * 86400
    rows: dict[str, dict] = {}

    def _slot(identity: str | None) -> dict:
        key = (identity or "").strip() or "(không rõ)"
        return rows.setdefault(key, {
            "identity": key, "uploads": 0, "reuploads": 0,
            "fails_received": 0, "reviews_given": 0, "pass_given": 0,
        })

    for r in store.query(
        "SELECT COALESCE(NULLIF(declared_generator,''), uploaded_by) AS who, "
        "COUNT(*) AS n, SUM(CASE WHEN video_version > 1 THEN 1 ELSE 0 END) AS again "
        "FROM shots WHERE uploaded_by IS NOT NULL AND updated_at >= ? GROUP BY who",
        (cutoff,),
    ):
        s = _slot(r["who"])
        s["uploads"] = int(r["n"] or 0)
        s["reuploads"] = int(r["again"] or 0)

    for r in store.query(
        "SELECT COALESCE(NULLIF(s.declared_generator,''), s.uploaded_by) AS who, "
        "COUNT(*) AS n FROM shot_reviews rv JOIN shots s ON s.id = rv.shot_id "
        "WHERE rv.verdict='fail' AND rv.created_at >= ? GROUP BY who",
        (cutoff,),
    ):
        _slot(r["who"])["fails_received"] = int(r["n"] or 0)

    for r in store.query(
        "SELECT reviewer AS who, COUNT(*) AS n, "
        "SUM(CASE WHEN verdict='pass' THEN 1 ELSE 0 END) AS p "
        "FROM shot_reviews WHERE created_at >= ? GROUP BY reviewer",
        (cutoff,),
    ):
        s = _slot(r["who"])
        s["reviews_given"] = int(r["n"] or 0)
        s["pass_given"] = int(r["p"] or 0)

    for s in rows.values():
        s["reject_rate"] = round(s["fails_received"] / s["uploads"], 3) if s["uploads"] else None
    return {"days": days, "identities": sorted(rows.values(), key=lambda x: -x["uploads"])}


# -- Muse identities: danh tính DB, mỗi muse một mã 6 số thu hồi được (Phase 0) --

@app.get("/api/v1/muse/identities")
def list_muse_identities(request: Request = None):
    """Danh sách muse. Không bao giờ trả `code_hash` — chỉ trạng thái + mốc thời gian."""
    auth.require(request, "manager")
    return {"identities": service_muse_identity.list_identities(store)}


@app.post("/api/v1/muse/identities")
async def create_muse_identity(request: Request):
    """Tạo muse mới. `code` trả về đúng một lần — không đọc lại được nữa."""
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    try:
        payload = await request.json()
    except Exception:
        raise ApiError(422, "Invalid JSON payload", "validation_error")
    if not isinstance(payload, dict):
        raise ApiError(422, "Body phải là JSON object.", "validation_error")
    try:
        identity, code = service_muse_identity.create_identity(
            store,
            payload.get("name"),
            scope=payload.get("scope") or "ingest",
            note=payload.get("note"),
            actor=caller,
        )
    except MuseIdentityError as e:
        raise ApiError(e.status_code, e.message, e.code)
    return {"identity": identity, "code": code}


@app.post("/api/v1/muse/identities/{identity_id}/revoke")
def revoke_muse_identity(identity_id: str, request: Request = None):
    """Thu hồi: lần đăng nhập kế tiếp bằng mã cũ fail ngay."""
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    try:
        identity = service_muse_identity.revoke_identity(store, identity_id, caller)
    except MuseIdentityError as e:
        raise ApiError(e.status_code, e.message, e.code)
    return {"identity": identity}


@app.post("/api/v1/muse/identities/{identity_id}/rotate")
def rotate_muse_identity_code(identity_id: str, request: Request = None):
    """Xoay mã: mã cũ chết ngay, mã mới trả về đúng một lần. Không bật lại muse đã thu hồi."""
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    try:
        identity, code = service_muse_identity.rotate_code(store, identity_id, caller)
    except MuseIdentityError as e:
        raise ApiError(e.status_code, e.message, e.code)
    return {"identity": identity, "code": code}


# -- Hiện diện + phanh nhịp (plan_muse_ops_v1) -------------------------------

def _rate_guard(caller: str, action: str) -> None:
    """Phanh theo từng muse. Chỉ áp cho identity có trong `muse_identities`.

    Vì sao loại trừ owner/legacy key: phanh sinh ra để chặn MUSE kẹt vòng lặp,
    không phải để chặn owner thao tác tay hay khoá tài khoản cũ đang chạy. Nếu
    áp cho mọi identity thì chính owner cũng bị 429 khi sửa dữ liệu hàng loạt.
    """
    if not store.query_one("SELECT 1 FROM muse_identities WHERE name=?", (caller,)):
        return
    try:
        ratelimit.check(store, caller, action)
    except RateLimitError as e:
        raise ApiError(429, str(e), "rate_limited")


def _rate_record(caller: str, action: str) -> None:
    """Ghi nhận hành động SAU khi đã thành công — chỉ đếm việc thật sự xảy ra."""
    if not store.query_one("SELECT 1 FROM muse_identities WHERE name=?", (caller,)):
        return
    try:
        ratelimit.record(store, caller, action)
    except Exception:  # noqa: BLE001 — đếm hỏng không được làm fail request
        logger.warning("rate limit record failed for %s/%s", caller, action, exc_info=True)


@app.post("/api/v1/muse/heartbeat")
async def post_muse_heartbeat(request: Request):
    """Muse tự báo "tôi còn sống, đang làm gì". Không bao giờ bị chặn bởi phanh."""
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        raise ApiError(422, "Body phải là JSON object.", "validation_error")
    try:
        result = presence.heartbeat(store, caller, payload)
    except presence.PresenceError as e:
        raise ApiError(e.status_code, e.message, e.code)
    # Khi muse báo idle/blocked (kết thúc run hoặc bị kẹt) → tự động nhả ngay
    # các claim chưa nộp để muse khác nhận luôn, không phải đợi hết timeout.
    released_claims = None
    if result.get("state") in {"idle", "blocked"}:
        try:
            released_claims = board.release_claims_for_actor(caller)
        except Exception:  # noqa: BLE001 — heartbeat không được phép fail vì dọn claim
            logger.warning("release_claims_for_actor failed for %s", caller, exc_info=True)
    # Claim ngoài bảng `shots` (signal / factory job / shadow prompt) KHÔNG được
    # nhả theo `idle`: đo trên prod 2026-12-13, muse-05 gửi heartbeat `idle`
    # **4 giây sau khi vừa nhận việc** — với agent đó `idle` là keepalive, không
    # phải "tôi đã xong". Nhả ở `idle` là giật việc khỏi tay con đang làm.
    # Chỉ nhả khi tín hiệu tường minh: `blocked` (tự khai đang kẹt) hoặc
    # `release: true` (chủ động trả việc).
    released_work = None
    if result.get("state") == "blocked" or payload.get("release"):
        try:
            released_work = muse_visit.release_held(store, caller)
        except Exception:  # noqa: BLE001 — heartbeat không được phép fail vì dọn claim
            logger.warning("release_held failed for %s", caller, exc_info=True)
    # Heartbeat KHÔNG bị rate-limit chặn (chặn = mất tín hiệu sống), chỉ đếm.
    _rate_record(caller, "heartbeat")
    out = {"ok": True, **result}
    if released_claims is not None:
        out["released_claims"] = released_claims
    if released_work is not None:
        out["released_work"] = released_work
    return out


def _visit_with_preflight(snap: dict, caller: str, scope: str) -> dict:
    """Gắn chặn preflight vào snapshot — visit không được hứa việc mà cửa chặn.

    `work/next` trả `preflight_required` cho mọi scope ≠ admin khi chưa ack.
    Nếu visit bỏ qua chuyện đó thì nó báo "có 177 việc, gọi work/next đi", muse
    gọi, nhận `preflight_required`, và học được rằng visit nói sai. Nên visit
    phải tự nói ra cái cửa đang đóng.
    """
    if scope == "admin":
        return snap
    st = preflight.status(store, caller)
    snap["preflight"] = {
        "ok": bool(st.get("ok")),
        "missing": st.get("missing") or [],
        "report_line": st.get("report_line"),
        "ack_endpoint": st.get("ack_endpoint") or "/api/v1/muse/preflight",
        "docs": st.get("docs") or [],
    }
    if not st.get("ok"):
        snap["blockers"] = ["preflight_required"]
        snap["next_action"] = {
            "kind": "preflight",
            "reason": "preflight_required",
            "available": 1,
            "take": "POST /api/v1/muse/preflight",
            "how": (
                "Đọc docs trong `preflight.docs` (SOP + contract + gate + rubric), "
                "rồi POST đúng các version trong `preflight.missing`. Ack suông khi "
                "chưa đọc là tự bịt mắt mình ở mọi shot sau."
            ),
            "report_line": st.get("report_line"),
        }
        snap["advice"] = (
            "Cửa preflight đang đóng: " + (", ".join(snap["preflight"]["missing"]) or "-")
            + ". Đọc tài liệu rồi ack, sau đó mới xin việc được."
        )
        snap["verdict"] = "blocked_by_preflight"
    return snap


@app.get("/api/v1/muse/visit")
def get_muse_visit(request: Request = None):
    """Đọc hàng đợi cho chính danh tính đang gọi — KHÔNG claim, KHÔNG heartbeat.

    Dùng cho dashboard và cho agent muốn "xem trước" mà không giữ lease.
    """
    auth.require(request, "read")
    caller, scope = auth.identity_for(request)
    return _visit_with_preflight(muse_visit.snapshot(store, caller), caller, scope)


@app.post("/api/v1/muse/visit")
async def post_muse_visit(request: Request):
    """Ghé thăm = báo còn sống + nhận về đúng việc nên làm tiếp, trong 1 request.

    Không claim gì cả (claim là việc của `/work/next`) và **không nhả claim** —
    nhả claim là quyết định của heartbeat `state=idle`, không phải của một lần
    ghé xem. Trộn hai thứ đó thì muse đang làm dở mà gọi visit sẽ mất việc.

    `state` suy ra khi không truyền: đang giữ việc → `working`, không giữ → `idle`.
    Suy ngược lại (mặc định `idle`) sẽ biến một con đang ôm 3 signal thành
    "rảnh" trên bảng, và owner lại đi tìm lỗi ở chỗ khác.
    """
    auth.require(request, "ingest")
    caller, scope = auth.identity_for(request)
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}

    snap = muse_visit.snapshot(store, caller)
    state = payload.get("state")
    if state is None:
        state = "working" if snap["holdings"]["total"] > 0 else "idle"

    body = {
        "state": state,
        "item_id": payload.get("item_id"),
        "shot_index": payload.get("shot_index"),
        "note": payload.get("note"),
    }
    try:
        snap["presence"] = presence.heartbeat(store, caller, body)
    except presence.PresenceError as e:
        # Danh tính lạ: vẫn trả snapshot (owner/legacy key vẫn xem được hàng đợi)
        # nhưng nói rõ vì sao không có dòng presence — im lặng ở đây là để owner
        # tưởng muse đã báo danh.
        snap["presence"] = {"error": e.code, "message": e.message}

    _rate_record(caller, "heartbeat")
    return _visit_with_preflight(snap, caller, scope)


@app.post("/api/v1/todos/{item_id}/production")
async def post_production_switch(item_id: str, request: Request):
    """Bật/tắt sản xuất cho một job.

    Bật = muse được ùa vào. Bật nhiều job thì chạy FIFO theo thứ tự bật: job cũ
    xong mới sang job mới.
    """
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict) or "enabled" not in payload:
        raise ApiError(422, "Cần `enabled`: true hoặc false.", "validation_error")
    try:
        return prod_queue.set_enabled(store, item_id, bool(payload.get("enabled")),
                                      caller, payload.get("note"),
                                      bool(payload.get("force")))
    except prod_queue.QueueError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.get("/api/v1/todos/{item_id}/standard")
def get_production_standard(item_id: str, request: Request = None):
    """Chấm job theo CHUẨN SẢN XUẤT — một bộ ngưỡng cho mọi nội dung."""
    auth.require(request, "read")
    return standard_svc.evaluate(store, item_id)


@app.get("/api/v1/production/standard")
def get_standard_thresholds(request: Request = None):
    """Xem chính các ngưỡng đang áp — để agent biết phải viết tới đâu."""
    auth.require(request, "read")
    return standard_svc.standard()


@app.get("/api/v1/production/queue")
def get_production_queue(request: Request = None):
    """Hàng đợi sản xuất: job nào đang chạy, job nào chờ."""
    auth.require(request, "read")
    return prod_queue.queue(store)


@app.post("/api/v1/todos/{item_id}/production")
async def post_production_switch(item_id: str, request: Request):
    """Bật/tắt sản xuất cho một job.

    Bật = muse được ùa vào. Bật nhiều job thì chạy FIFO theo thứ tự bật: job cũ
    xong mới sang job mới.
    """
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict) or "enabled" not in payload:
        raise ApiError(422, "Cần `enabled`: true hoặc false.", "validation_error")
    try:
        return prod_queue.set_enabled(store, item_id, bool(payload.get("enabled")),
                                      caller, payload.get("note"),
                                      bool(payload.get("force")))
    except prod_queue.QueueError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.get("/api/v1/production/queue")
def get_production_queue(request: Request = None):
    """Hàng đợi sản xuất: job nào đang chạy, job nào chờ."""
    auth.require(request, "read")
    return prod_queue.queue(store)


@app.get("/api/v1/cast/overview")
def get_cast_overview(request: Request = None, limit: int = 50):
    """Mọi job đang mở + trạng thái dàn nhân vật — nguồn cho trang /cast."""
    auth.require(request, "manager")
    limit = max(1, min(int(limit), 200))
    rows = store.query(
        "SELECT id, title, status FROM items "
        "WHERE status IN ('todo','awaiting_review','generating','ready') "
        "ORDER BY updated_at ASC LIMIT ?", (limit,))
    out = []
    for r in rows:
        try:
            sm = cast_svc.summary(store, r["id"])
        except Exception:  # noqa: BLE001 — một job hỏng không làm sập danh sách
            sm = {"locked": False, "characters": [], "all_approved": False}
        declared = store.query_one(
            "SELECT COUNT(*) AS n FROM shots WHERE item_id=? AND status != 'superseded' "
            "AND character_ids IS NOT NULL AND character_ids NOT IN ('', '[]')",
            (r["id"],))
        out.append({
            "item_id": r["id"],
            "title": r["title"],
            "locked": bool(sm.get("locked")),
            "all_approved": bool(sm.get("all_approved")),
            "characters": sm.get("characters") or [],
            "shots_with_characters": int(declared["n"]) if declared else 0,
        })
    return {"total": len(out), "items": out}


@app.get("/api/v1/todos/{item_id}/cast")
def get_cast(item_id: str, request: Request = None):
    """Dàn nhân vật của job + trạng thái duyệt từng ảnh."""
    auth.require(request, "read")
    try:
        return cast_svc.summary(store, item_id)
    except cast_svc.CastError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.put("/api/v1/todos/{item_id}/cast")
async def put_cast(item_id: str, request: Request):
    """Khai dàn nhân vật (chỉ trước khi khoá).

    Muse ĐƯỢC đề xuất dàn — owner chốt: nhiều muse đọc kịch bản và tự thống
    nhất có mấy nhân vật; owner chỉ quyết phần ảnh. Khoá dàn vẫn là quyết định
    của owner (một lần bấm), vì đó là lúc chi phí hình ảnh bắt đầu.
    """
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        payload = await request.json()
    except Exception:
        raise ApiError(422, "Invalid JSON payload", "validation_error")
    chars = (payload or {}).get("characters")
    if not isinstance(chars, list):
        raise ApiError(422, "`characters` phải là list.", "validation_error")
    try:
        return cast_svc.set_cast(store, item_id, chars, caller)
    except cast_svc.CastError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/todos/{item_id}/cast/lock")
def post_cast_lock(item_id: str, request: Request):
    """Khoá dàn nhân vật — quyết định của owner, không bỏ phiếu."""
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    try:
        return cast_svc.lock_cast(store, item_id, caller)
    except cast_svc.CastError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/todos/{item_id}/characters/{name}/sheet")
async def post_character_sheet(item_id: str, name: str, request: Request):
    """Nộp ẢNH nhân vật (phác họa) — mở vòng duyệt 2 phiếu.

    Thiếu route này thì cổng nhân vật là cổng không có cửa: muse không có cách
    nào giao ảnh, và `character_sheets.reference_asset_id` mãi rỗng.
    """
    auth.require(request, "ingest")
    _require_preflight(request)
    caller, _ = auth.identity_for(request)
    ctype = (request.headers.get("content-type") or "").lower()
    if "multipart/form-data" not in ctype:
        raise ApiError(422, "Cần multipart/form-data với field `file`.", "validation_error")
    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise ApiError(422, "Thiếu field `file`.", "validation_error")
    raw = await upload.read()
    if not raw:
        raise ApiError(422, "File rỗng.", "validation_error")

    _rate_guard(caller, "upload")
    res = await run_in_threadpool(
        todos.submit_image, item_id, kind="character", shot_index=None,
        name=name, file_bytes=raw,
        filename=getattr(upload, "filename", "character.png"),
        uploaded_by=caller,
    )
    asset_id = (res.get("image") or {}).get("image_asset_id")
    try:
        return await run_in_threadpool(
            cast_svc.upsert_sheet, store, item_id, name,
            reference_asset_id=asset_id, drawn_by=caller)
    except cast_svc.CastError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/todos/{item_id}/characters/{name}/reviews")
async def post_character_review(item_id: str, name: str, request: Request):
    """Duyệt ảnh nhân vật: 2 phiếu khác người là chốt."""
    auth.require(request, "ingest")
    _require_preflight(request)
    caller, _ = auth.identity_for(request)
    try:
        payload = await request.json()
    except Exception:
        raise ApiError(422, "Invalid JSON payload", "validation_error")
    _rate_guard(caller, "review")
    try:
        return await run_in_threadpool(
            cast_svc.submit_review, store, item_id, name, caller, payload)
    except cast_svc.CastError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.get("/api/v1/keyframes/pending")
def get_keyframes_pending(request: Request = None, limit: int = 60):
    """Ảnh đang chờ duyệt — nguồn cho trang /keyframe.

    Chỉ `pending_review`: ảnh `rejected` không phải việc duyệt mà là việc vẽ
    lại (dispatch trả `needs_keyframe`).
    """
    auth.require(request, "manager")
    limit = max(1, min(int(limit), 200))
    rows = store.query(
        "SELECT s.item_id, i.title AS item_title, s.index_num, s.narration, "
        "s.visual_prompt, s.keyframe_status, COALESCE(s.keyframe_round,1) AS kf_round, "
        "COALESCE(s.keyframe_reject_count,0) AS reject_count "
        "FROM shots s JOIN items i ON i.id = s.item_id "
        "WHERE s.status != 'superseded' AND s.keyframe_status = 'pending_review' "
        "ORDER BY i.updated_at ASC, s.index_num ASC LIMIT ?", (limit,),
    )
    # `total` phải là TỔNG đang chờ trên toàn hệ, không phải số dòng trả về.
    # Bản đầu trả len(out) nên trang chỉ hiện "60" trong khi thực tế 4788 ảnh
    # đang xếp hàng — owner không thấy được khối lượng thật.
    total_row = store.query_one(
        "SELECT COUNT(*) AS n FROM shots WHERE status != 'superseded' "
        "AND keyframe_status = 'pending_review'")
    total = int(total_row["n"]) if total_row else 0

    out = []
    for r in rows:
        img = store.query_one(
            "SELECT seq_num, kind FROM todo_images WHERE item_id=? AND kind='keyframe' "
            "AND (shot_index=? OR covered_shot_indexes LIKE ?) "
            "ORDER BY seq_num DESC LIMIT 1",
            (r["item_id"], r["index_num"], f"%{r['index_num']}%"),
        )
        approvals = store.query_one(
            "SELECT COUNT(DISTINCT reviewer) AS n FROM keyframe_reviews "
            "WHERE item_id=? AND shot_index=? AND keyframe_round=? AND verdict='approve' "
            "AND stale=0", (r["item_id"], r["index_num"], r["kf_round"]))
        out.append({
            "item_id": r["item_id"],
            "item_title": r["item_title"],
            "index": r["index_num"],
            "narration": r["narration"],
            "visual_prompt": r["visual_prompt"],
            "keyframe_status": r["keyframe_status"],
            "keyframe_round": r["kf_round"],
            "approvals": int(approvals["n"]) if approvals else 0,
            "reject_count": r["reject_count"],
            "keyframe_url": (f"/api/v1/todos/{r['item_id']}/images/{img['seq_num']}/file"
                             f"?kind={img['kind']}" if img else None),
        })
    return {"total": total, "shown": len(out), "shots": out}


@app.get("/api/v1/todos/{item_id}/shots/{shot_index}/keyframe")
def get_shot_keyframe(item_id: str, shot_index: int, request: Request = None):
    """Trạng thái duyệt keyframe của 1 shot + phiếu hiện hành."""
    auth.require(request, "read")
    try:
        return keyframe_gate.summary(store, item_id, shot_index)
    except keyframe_gate.KeyframeGateError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/todos/{item_id}/shots/{shot_index}/keyframe-reviews")
async def post_keyframe_review(item_id: str, shot_index: int, request: Request):
    """Nộp phiếu duyệt keyframe: 2 approve khác người là chốt, 1 reject huỷ vòng."""
    auth.require(request, "ingest")
    _require_preflight(request)
    caller, _ = auth.identity_for(request)
    try:
        payload = await request.json()
    except Exception:
        raise ApiError(422, "Invalid JSON payload", "validation_error")
    if not isinstance(payload, dict):
        raise ApiError(422, "Review body must be a JSON object", "validation_error")
    _rate_guard(caller, "review")
    try:
        return await run_in_threadpool(
            keyframe_gate.submit_review, store, item_id, shot_index, caller, payload)
    except keyframe_gate.KeyframeGateError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/system/auto-assemble/scan")
async def post_auto_assemble_scan(request: Request):
    """Chạy 1 lượt quét tự ráp (nút thủ công + kiểm thử). `dry_run` để xem trước."""
    auth.require(request, "manager")
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    return await run_in_threadpool(
        auto_assemble.scan, store, assembler, board,
        dry_run=bool(payload.get("dry_run")),
        delay_sec=(int(payload["delay_sec"]) if payload.get("delay_sec") is not None else None),
    )


@app.get("/api/v1/script/pending")
def get_script_pending(request: Request = None, limit: int = 100):
    """Shot đang chờ duyệt script, gom theo job — nguồn cho trang /script.

    Chỉ lấy job đã bật cổng (`script_gate_enabled=1`); job tắt cổng thì script
    coi như đã duyệt nên không có gì để duyệt.
    """
    auth.require(request, "manager")
    limit = max(1, min(int(limit), 500))
    rows = store.query(
        "SELECT s.item_id, i.title AS item_title, s.index_num, s.narration, "
        "s.visual_prompt, COALESCE(s.script_status,'pending_review') AS script_status, "
        "COALESCE(s.script_review_round,1) AS script_round, "
        "COALESCE(s.script_reject_count,0) AS reject_count "
        "FROM shots s JOIN items i ON i.id = s.item_id "
        "WHERE COALESCE(i.script_gate_enabled,0)=1 "
        "AND s.status != 'superseded' "
        "AND COALESCE(s.script_status,'pending_review') IN ('pending_review','rejected') "
        "ORDER BY i.updated_at ASC, s.index_num ASC "
        "LIMIT ?", (limit,),
    )
    # approvals đếm riêng cho từng shot (bảng phiếu nhỏ, 1 query/shot là chấp nhận
    # được vì trang chỉ tải tối đa vài trăm dòng).
    out = []
    for r in rows:
        cnt = store.query_one(
            "SELECT COUNT(*) AS n FROM shot_script_reviews "
            "WHERE item_id=? AND shot_index=? AND script_round=? AND verdict='approve' "
            "AND stale=0", (r["item_id"], r["index_num"], r["script_round"]))
        out.append({
            "item_id": r["item_id"],
            "item_title": r["item_title"],
            "index": r["index_num"],
            "narration": r["narration"],
            "visual_prompt": r["visual_prompt"],
            "script_status": r["script_status"],
            "script_round": r["script_round"],
            "approvals": int(cnt["n"]) if cnt else 0,
            "reject_count": r["reject_count"],
        })
    return {"total": len(out), "shots": out}


@app.get("/api/v1/muse/brief")
def get_muse_brief(request: Request = None):
    """Brief điều muse — luật vận hành, trả thẳng nội dung markdown.

    Trả nội dung chứ không trả đường dẫn: preflight liệt kê `docs/...` bằng path
    tương đối, mà muse gọi API từ ngoài thì không có gốc repo để ghép. Đo trên
    prod 2026-12-14: `docs/MUSE_PLAYBOOK_V2.md` được liệt kê nhưng không có `id`
    trong kho tri thức, nên muse không có cách nào tải — ack suông là kết cục
    duy nhất, và luật "xong việc phải kéo việc kế tiếp" không tới được ai.
    """
    auth.require(request, "read")
    return {
        "version": preflight.BRIEF,
        "path": preflight.BRIEF_DOC,
        "ack": {"brief": preflight.BRIEF},
        "markdown": preflight.brief_text(),
    }


@app.get("/api/v1/muse/preflight")
def get_muse_preflight(request: Request = None):
    """Trạng thái preflight của identity hiện tại."""
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    return preflight.status(store, caller)


@app.post("/api/v1/muse/preflight")
async def post_muse_preflight(request: Request):
    """Xác nhận đã đọc SOP/contract/gate/rubric đúng version."""
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    try:
        return preflight.ack(store, caller, body)
    except preflight.PreflightError as e:
        raise ApiError(e.status_code, e.message, e.code)


# -- Blind gate 95: giao chấm mù cho muse ----------------------------------
@app.get("/api/v1/muse/blind-gate/next")
def get_blind_gate_next(request: Request = None):
    """Muse xin một task chấm mù. Chỉ thấy narration + contract + artefact."""
    auth.require(request, "ingest")
    caller, scope = auth.identity_for(request)
    if scope != "admin":
        _require_preflight(request)
    return blind_gate.next_task(store, caller)


@app.post("/api/v1/muse/blind-gate/{task_id}/score")
async def post_blind_gate_score(task_id: str, request: Request):
    """Nộp điểm 100. Không trả điểm của judge khác để giữ mù."""
    auth.require(request, "ingest")
    caller, scope = auth.identity_for(request)
    if scope != "admin":
        _require_preflight(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    try:
        return blind_gate.submit_score(store, task_id, caller, body)
    except blind_gate.GateError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.api_route("/api/v1/blind-gate/tasks/{task_id}/artifact", methods=["GET", "HEAD"])
def get_blind_gate_artifact(task_id: str, request: Request = None):
    """Artefact trung tính — không lộ item_id/seq/tên file gốc."""
    auth.require(request, "read")
    _require_preflight(request)
    try:
        info = blind_gate.artifact_info(store, task_id)
        if info["kind"] == "shot_split":
            from . import service_shot_split as shot_split

            payload = shot_split.build_artifact_payload(store, info["item_id"], int(info["seq"]))
            return JSONResponse(payload)
        if info["kind"] in {"keyframe", "thumbnail"}:
            p = todos.get_uploaded_image_path(info["item_id"], info["seq"], kind=info["kind"])
        else:
            p = todos.get_uploaded_video_path(info["item_id"], info["seq"])
    except (blind_gate.GateError, KeyError):
        raise HTTPException(404, "artefact not found")
    except Exception as e:
        if type(e).__name__ == "ShotSplitError":
            raise HTTPException(404, getattr(e, "message", str(e)))
        if isinstance(e, FileNotFoundError):
            raise HTTPException(404, str(e))
        raise
    mime = "video/mp4" if info["kind"] == "clip" else (
        "image/jpeg" if p.suffix.lower() in {".jpg", ".jpeg"} else "image/png"
    )
    return FileResponse(p, media_type=mime, filename="artifact" + p.suffix.lower())


@app.api_route("/api/v1/blind-gate/tasks/{task_id}/reference/{index}", methods=["GET", "HEAD"])
def get_blind_gate_reference(task_id: str, index: int, request: Request = None):
    """Ảnh THẬT của vật thể — để judge đối chiếu hình khối, không lộ seq/tên file."""
    auth.require(request, "read")
    _require_preflight(request)
    try:
        info = blind_gate.reference_info(store, task_id, index)
        p = todos.get_uploaded_image_path(info["item_id"], info["seq"], kind="reference")
    except (blind_gate.GateError, KeyError):
        raise HTTPException(404, "reference not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    mime = "image/jpeg" if p.suffix.lower() in {".jpg", ".jpeg"} else (
        "image/webp" if p.suffix.lower() == ".webp" else "image/png"
    )
    return FileResponse(p, media_type=mime, filename="reference" + p.suffix.lower())


@app.api_route("/api/v1/blind-gate/tasks/{task_id}/keyframe", methods=["GET", "HEAD"])
def get_blind_gate_keyframe(task_id: str, request: Request = None):
    """Keyframe mà clip phải tiếp nối — để judge so continuity."""
    auth.require(request, "read")
    _require_preflight(request)
    try:
        info = blind_gate.keyframe_info(store, task_id)
        p = todos.get_uploaded_image_path(info["item_id"], info["seq"], kind="keyframe")
    except (blind_gate.GateError, KeyError):
        raise HTTPException(404, "keyframe not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    mime = "image/jpeg" if p.suffix.lower() in {".jpg", ".jpeg"} else (
        "image/webp" if p.suffix.lower() == ".webp" else "image/png"
    )
    return FileResponse(p, media_type=mime, filename="keyframe" + p.suffix.lower())


@app.post("/api/v1/todos/{item_id}/shot-split/enqueue")
def enqueue_shot_split(item_id: str, request: Request = None):
    """Owner/manager enqueue a whole-job `shot_split_draft` task for oversized shots."""
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    from . import service_shot_split as shot_split

    try:
        return shot_split.enqueue(store, item_id, actor=caller, pause_source=True)
    except shot_split.ShotSplitError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/todos/{item_id}/shot-split/plan")
async def submit_shot_split_plan(item_id: str, request: Request):
    """Muse submits whole-job `split_plan.json` -> hard validate -> blind_gate kind=shot_split."""
    auth.require(request, "ingest")
    _require_preflight(request)
    caller, _ = auth.identity_for(request)
    body = await request.json()
    from . import service_shot_split as shot_split

    try:
        return await run_in_threadpool(shot_split.submit_plan, store, item_id, caller, body or {})
    except shot_split.ShotSplitError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.get("/api/v1/todos/{item_id}/shot-split/status")
def get_shot_split_status(item_id: str, request: Request = None):
    auth.require(request, "read")
    from . import service_shot_split as shot_split

    return shot_split.status(store, item_id)


@app.get("/api/v1/items/{item_id}/contract")
def get_item_contract(item_id: str, request: Request = None):
    """Soi hợp đồng sinh artefact của mọi shot trong item.

    Dùng TRƯỚC khi giao việc: một lệnh cụt, thiếu style block, hay một mệnh đề
    ảnh thật không được nêu sẽ khiến mọi artefact sinh ra sau đó bị chấm trượt —
    và người ta sẽ đi sửa ảnh trong khi lỗi nằm ở lệnh.
    """
    auth.require(request, "read")
    return contract.audit(store, item_id)


@app.patch("/api/v1/todos/{item_id}/shots/{shot_index}/prompt")
async def patch_shot_prompt(item_id: str, shot_index: int, request: Request = None):
    """Sửa lệnh gen của shot, trả về hợp đồng ngay sau khi sửa.

    Vòng lặp phải khép kín: audit nói lệnh hỏng → owner sửa → thấy hợp đồng mới
    ngay trong cùng một phản hồi. Không có đường sửa thì audit chỉ là lời phàn nàn.
    """
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    prompt = " ".join(str((body or {}).get("visual_prompt") or "").split())
    if len(prompt) < 40:
        raise ApiError(422, "visual_prompt quá ngắn (tối thiểu 40 ký tự).",
                       "prompt_too_short")
    row = store.query_one(
        "SELECT id FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (item_id, int(shot_index)),
    )
    if not row:
        raise ApiError(404, f"Shot {shot_index} không tồn tại.", "shot_not_found")
    store.execute("UPDATE shots SET visual_prompt=?, updated_at=? WHERE id=?",
                  (prompt, __import__("time").time(), row["id"]))
    try:
        todos.items.event(item_id, None, "shot.prompt_edited", caller,
                          {"shot_index": int(shot_index), "chars": len(prompt)})
    except Exception:
        pass
    out = contract.build(store, item_id, int(shot_index))
    # Sửa lệnh thì keyframe cũ không còn là keyframe của lệnh này. Nói ra ngay
    # thay vì để board xanh bằng một ảnh do câu chữ cũ sinh ra.
    out["keyframe_stale"] = contract.keyframe_is_stale(store, item_id, int(shot_index))
    return out


@app.post("/api/v1/blind-gate/tasks")
async def create_blind_gate_task(request: Request):
    """Owner tạo task chấm mù từ artefact đã upload."""
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    try:
        return blind_gate.create_task(store, body, caller)
    except blind_gate.GateError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/blind-gate/tasks/{task_id}/close")
async def close_blind_gate_task(task_id: str, request: Request):
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    try:
        return blind_gate.close_task(store, task_id, str(body.get("verdict") or "fail"), caller)
    except blind_gate.GateError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.get("/api/v1/blind-gate/judge-stats")
def get_blind_gate_judge_stats(days: int = 7, request: Request = None):
    """Telemetry đo độ lệch (peer_bias) giữa các giám khảo Blind Gate."""
    auth.require(request, "manager")
    return blind_gate.judge_stats(store, days=days)


@app.get("/api/v1/blind-gate/tasks")
def list_blind_gate_tasks(request: Request = None):
    auth.require(request, "manager")
    return {"tasks": blind_gate.list_tasks(store)}


@app.get("/api/v1/blind-gate/overrides")
def get_blind_gate_overrides(days: int = 30, request: Request = None):
    """Tỉ lệ owner phải chốt tay task cổng — thước đo cổng đang đúng hay sai."""
    auth.require(request, "manager")
    return blind_gate.override_stats(store, days=days)


@app.get("/api/v1/gate/anchors/next")
def get_gate_anchors_next(request: Request = None):
    """Bộ mẫu chuẩn mà muse này chưa chấm (calibration)."""
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    items = blind_gate.next_anchors(store, caller)
    return {
        "anchors": [
            {
                "anchor_id": a["anchor_id"],
                "n": a["n"],
                "artifact_url": f"/api/v1/blind-gate/tasks/{a['task_id']}/artifact",
                "reference_urls": [
                    f"/api/v1/blind-gate/tasks/{a['task_id']}/reference/{i}"
                    for i in range(len(blind_gate._loads(
                        (store.query_one(
                            "SELECT reference_ids_json FROM blind_gate_tasks WHERE task_id=?",
                            (a["task_id"],)) or {}).get("reference_ids_json"))))
                ],
                "score_endpoint": f"/api/v1/gate/anchors/{a['anchor_id']}/score",
                "note": a.get("note"),
            }
            for a in items
        ],
        "bias": (lambda b: round(b, 2) if b is not None else None)(
            blind_gate.anchor_bias(store, caller)),
    }


@app.post("/api/v1/gate/anchors/{anchor_id}/score")
async def post_gate_anchor_score(anchor_id: str, request: Request):
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        body = await request.json()
    except Exception:
        raise ApiError(422, "Invalid JSON payload", "validation_error")
    if not isinstance(body, dict):
        raise ApiError(422, "Body phải là JSON object.", "validation_error")
    try:
        return blind_gate.submit_anchor_score(store, caller, anchor_id, body)
    except blind_gate.GateError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.get("/api/v1/gate/anchors/summary")
def get_gate_anchors_summary(request: Request = None):
    """Bảng hiệu chỉnh: mỗi muse chấm được mấy mẫu, lệch bao nhiêu điểm."""
    auth.require(request, "manager")
    return {"judges": blind_gate.anchor_summary(store)}


@app.get("/api/v1/blind-gate/tasks/{task_id}")
def get_blind_gate_task(task_id: str, request: Request = None):
    auth.require(request, "manager")
    try:
        return blind_gate.result(store, task_id)
    except blind_gate.GateError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/shadow-prompts/seed")
async def seed_shadow_prompts(request: Request):
    """Khởi tạo thử nghiệm chấm chéo prompt ngầm cho các shot chỉ định (không đụng `shots`)."""
    auth.require(request, "manager")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    item_id = str(body.get("item_id") or "").strip()
    shot_indexes = body.get("shot_indexes") or []
    if not item_id or not isinstance(shot_indexes, list) or not shot_indexes:
        raise ApiError(422, "Cần item_id và shot_indexes (list số nguyên)", "invalid_payload")
    try:
        return shadow_prompt.seed_item(
            store,
            item_id,
            [int(x) for x in shot_indexes],
            need_reviews=int(body.get("need_reviews") or shadow_prompt.DEFAULT_NEED_REVIEWS),
        )
    except shadow_prompt.ShadowPromptError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.get("/api/v1/shadow-prompts/report")
def get_shadow_prompts_report(item_id: str | None = None, request: Request = None):
    """Báo cáo so sánh mù A/B giữa prompt muse viết và prompt gốc."""
    auth.require(request, "read")
    return shadow_prompt.report(store, item_id)


@app.post("/api/v1/muse/shadow-prompts/{task_id}/draft")
async def post_shadow_prompt_draft(task_id: str, request: Request):
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        body = await request.json()
    except Exception:
        raise ApiError(422, "Body phải là JSON hợp lệ", "invalid_json")
    if not isinstance(body, dict):
        raise ApiError(422, "Body phải là JSON object", "invalid_json")
    try:
        return shadow_prompt.submit_draft(store, task_id, caller, body)
    except shadow_prompt.ShadowPromptError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/muse/shadow-prompts/{task_id}/review")
async def post_shadow_prompt_review(task_id: str, request: Request):
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        body = await request.json()
    except Exception:
        raise ApiError(422, "Body phải là JSON hợp lệ", "invalid_json")
    if not isinstance(body, dict):
        raise ApiError(422, "Body phải là JSON object", "invalid_json")
    try:
        return shadow_prompt.submit_review(store, task_id, caller, body)
    except shadow_prompt.ShadowPromptError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.put("/api/v1/todos/{item_id}/show-bible")
async def put_show_bible(item_id: str, request: Request):
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    try:
        body = await request.json()
    except Exception:
        raise ApiError(422, "Body phải là JSON hợp lệ", "invalid_json")
    if not isinstance(body, dict):
        raise ApiError(422, "Body phải là JSON object", "invalid_json")
    try:
        return show_bible.upsert(store, item_id, body, actor=caller)
    except show_bible.ShowBibleError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/todos/{item_id}/show-bible/lock")
async def post_lock_show_bible(item_id: str, request: Request):
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    allow_short = False
    try:
        body = await request.json()
        if isinstance(body, dict):
            allow_short = bool(body.get("allow_short"))
    except Exception:
        pass
    try:
        return show_bible.lock(store, item_id, actor=caller, allow_short=allow_short)
    except show_bible.ShowBibleError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.get("/api/v1/todos/{item_id}/show-bible")
def get_show_bible(item_id: str, request: Request = None):
    auth.require(request, "read")
    bible = show_bible.get(store, item_id)
    if not bible:
        raise ApiError(404, f"Chưa có Show Bible cho {item_id}.", "show_bible_not_found")
    return bible


@app.post("/api/v1/todos/{item_id}/pipeline-version")
async def set_todo_pipeline_version(item_id: str, request: Request):
    auth.require(request, "manager")
    try:
        body = await request.json()
    except Exception:
        raise ApiError(422, "Body phải là JSON hợp lệ", "invalid_json")
    ver = int((body or {}).get("pipeline_version") or 2)
    try:
        return prompt_authoring.set_item_pipeline_version(store, item_id, ver)
    except prompt_authoring.PromptAuthoringError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/todos/{item_id}/shots/{shot_index}/release-hold")
async def post_release_owner_hold(item_id: str, shot_index: int, request: Request):
    """Gỡ shot khỏi `needs_owner` (Circuit Breaker) để muse làm lại từ prompt.

    Trước endpoint này **không có đường ra**: `submit_prompt_draft` chặn 409
    `shot_needs_owner`, và `set_item_pipeline_version` chỉ chạm dòng NULL/rỗng.
    Owner muốn sửa lệnh gen cho shot bị giữ 3 strike chỉ còn cách UPDATE thẳng
    SQLite — không audit được ai gỡ, khi nào.

    Body (tuỳ chọn): {"reset_strikes": true, "note": "đã viết lại lệnh gen"}
    """
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    try:
        return prompt_authoring.release_owner_hold(store, item_id, shot_index,
                                                  caller, body)
    except prompt_authoring.PromptAuthoringError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/todos/{item_id}/shots/{shot_index}/prompt-draft")
async def post_shot_prompt_draft(item_id: str, shot_index: int, request: Request):
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        body = await request.json()
    except Exception:
        raise ApiError(422, "Body phải là JSON hợp lệ", "invalid_json")
    if not isinstance(body, dict):
        raise ApiError(422, "Body phải là JSON object", "invalid_json")
    try:
        return prompt_authoring.submit_prompt_draft(store, item_id, shot_index, caller, body)
    except prompt_authoring.PromptAuthoringError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/todos/{item_id}/shots/{shot_index}/prompt-review")
async def post_shot_prompt_review(item_id: str, shot_index: int, request: Request):
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        body = await request.json()
    except Exception:
        raise ApiError(422, "Body phải là JSON hợp lệ", "invalid_json")
    if not isinstance(body, dict):
        raise ApiError(422, "Body phải là JSON object", "invalid_json")
    try:
        return prompt_authoring.submit_prompt_review(store, item_id, shot_index, caller, body)
    except prompt_authoring.PromptAuthoringError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.get("/api/v1/todos/{item_id}/shots/{shot_index}/overlay-preview.png")
def get_shot_overlay_preview(item_id: str, shot_index: int, request: Request = None):
    auth.require(request, "read")
    prompt_authoring.ensure(store)
    shot = store.query_one(
        "SELECT callout_spec_json FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (item_id, int(shot_index)),
    )
    if not shot:
        raise ApiError(404, f"Không tìm thấy shot {shot_index}.", "shot_not_found")
    kf_row = store.query_one(
        "SELECT seq_num, filename FROM todo_images WHERE item_id=? AND kind='keyframe' "
        "AND (shot_index=? OR seq_num=?) ORDER BY seq_num DESC LIMIT 1",
        (item_id, int(shot_index), int(shot_index)),
    )
    bg_path = None
    if kf_row:
        cand = data_dir() / "objects" / item_id / "images" / f"keyframe_seq_{int(kf_row['seq_num']):04d}.png"
        if not cand.exists() and kf_row.get("filename"):
            cand = data_dir() / "objects" / item_id / "images" / str(kf_row["filename"])
        if cand.exists():
            bg_path = cand
    png_bytes = overlays.render_preview_png(shot.get("callout_spec_json"), bg_image_path=bg_path)
    return Response(content=png_bytes, media_type="image/png")


@app.post("/api/v1/script-factory/signals/ingest")
async def post_script_factory_ingest_signals(request: Request):
    auth.require(request, "ingest")
    try:
        body = await request.json()
    except Exception:
        raise ApiError(422, "Body phải là JSON hợp lệ", "invalid_json")
    sigs = body.get("signals") if isinstance(body, dict) else body
    if not isinstance(sigs, list):
        raise ApiError(422, "Cần list `signals`.", "invalid_payload")
    return script_factory.ingest_signals(store, sigs)


@app.post("/api/v1/script-factory/signals/scan")
async def post_script_factory_scan_signals(request: Request):
    auth.require(request, "manager")
    return await run_in_threadpool(script_factory.scan_sources, store)


@app.get("/api/v1/script-factory/signals")
def get_script_factory_signals(
    status: str | None = None,
    limit: int = 50,
    tier: str | None = None,
    request: Request = None,
):
    auth.require(request, "read")
    if status and status not in script_factory.SIGNAL_STATUSES:
        raise ApiError(
            422,
            f"status phải là 1 trong {script_factory.SIGNAL_STATUSES}.",
            "invalid_status",
        )
    if tier and tier not in script_factory.service_heat.HEAT_TIERS:
        raise ApiError(
            422,
            f"tier phải là 1 trong {script_factory.service_heat.HEAT_TIERS}.",
            "invalid_tier",
        )
    return {"signals": script_factory.list_signals(
        store, status=status, limit=limit, tier=tier or None
    )}


@app.get("/api/v1/script-factory/jobs")
def get_script_factory_jobs(stage: str | None = None, limit: int = 50, request: Request = None):
    auth.require(request, "read")
    return {"jobs": script_factory.list_jobs(store, stage=stage, limit=limit)}


@app.get("/api/v1/script-factory/jobs/{job_id}")
def get_script_factory_job(job_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        return script_factory.get_job(store, job_id)
    except script_factory.ScriptFactoryError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/script-factory/jobs/{job_id}/research")
async def post_script_factory_research(job_id: str, request: Request):
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        body = await request.json()
    except Exception:
        raise ApiError(422, "Body phải là JSON hợp lệ", "invalid_json")
    if not isinstance(body, dict):
        raise ApiError(422, "Body phải là JSON object", "invalid_json")
    try:
        return script_factory.submit_research(store, job_id, caller, body)
    except script_factory.ScriptFactoryError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/script-factory/jobs/{job_id}/script")
async def post_script_factory_script(job_id: str, request: Request):
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        body = await request.json()
    except Exception:
        raise ApiError(422, "Body phải là JSON hợp lệ", "invalid_json")
    if not isinstance(body, dict):
        raise ApiError(422, "Body phải là JSON object", "invalid_json")
    try:
        return script_factory.submit_script(store, job_id, caller, body)
    except script_factory.ScriptFactoryError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/script-factory/jobs/{job_id}/critique")
async def post_script_factory_critique(job_id: str, request: Request):
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        body = await request.json()
    except Exception:
        raise ApiError(422, "Body phải là JSON hợp lệ", "invalid_json")
    if not isinstance(body, dict):
        raise ApiError(422, "Body phải là JSON object", "invalid_json")
    try:
        return script_factory.submit_critique(store, job_id, caller, body)
    except script_factory.ScriptFactoryError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/script-factory/jobs/{job_id}/promote")
def post_script_factory_promote(job_id: str, request: Request = None):
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    try:
        return script_factory.promote_to_pipeline_v2(store, job_id, actor=caller)
    except script_factory.ScriptFactoryError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/script-factory/sweep")
def post_script_factory_sweep(request: Request = None):
    """Chạy tay janitor job kẹt: needs_owner/needs_revision quá TTL → abandoned."""
    auth.require(request, "manager")
    ttl = script_factory.script_job_ttl_days()
    return {"abandoned": script_factory.abandon_stale_jobs(store, ttl), "ttl_days": ttl}


@app.post("/api/v1/maintenance/purge")
def post_maintenance_purge(dry_run: int = 1, request: Request = None):
    """Dọn file artefact chết. Mặc định dry-run; purge thật phải `dry_run=0`."""
    auth.require(request, "manager")
    return janitor.purge_rejected_artefacts(store, dry_run=bool(int(dry_run)))


@app.get("/api/v1/maintenance/purge")
def get_maintenance_purge(request: Request = None):
    auth.require(request, "manager")
    return janitor.purge_rejected_artefacts(store, dry_run=True)


_WORK_REASONS = {
    "owner_directive", "blind_gate", "shadow_prompt_review", "needs_thumbnail", "final_qc_review",
    "script_critique", "script_revision", "script_write", "script_research",
    "long_proposal_review", "signal_pitch", "daily_scout",
}


def _note_work_presence(caller: str, payload: dict) -> None:
    """Ghi hiện diện từ chính hành động NHẬN VIỆC.

    Chỉ áp cho identity muse (owner/legacy key không có dòng trong
    `muse_identities` — ghi vào là rác). Lỗi ghi presence không bao giờ được làm
    hỏng việc trả job: mất một dòng heartbeat rẻ hơn mất một lượt giao việc.
    """
    if not store.query_one("SELECT 1 FROM muse_identities WHERE name=?", (caller,)):
        return
    shot = payload.get("shot") or {}
    has_work = bool(shot) or payload.get("reason") in _WORK_REASONS
    try:
        if has_work:
            presence.heartbeat(store, caller, {
                "state": "working",
                "item_id": payload.get("item_id") or shot.get("item_id"),
                "shot_index": shot.get("index"),
                "note": f"nhận việc: {payload.get('reason') or 'shot'}",
            })
        else:
            # Hết việc thật: nói thẳng để bảng không giữ một con "đang làm" đã
            # ngồi không từ lâu. Ghi thẳng qua service, KHÔNG qua route heartbeat
            # — route đó nhả claim, mà người đang giữ việc thì không được nhả.
            # KHÔNG gán nhãn "hết việc" khi `no_work` chỉ là hệ quả của clip_gen
            # cooldown / preflight / freeze (đo 2026-12-24: bảng hiện dàn con
            # "hết việc" trong khi thực tế đang cooldown clip_gen, server thừa
            # hàng trăm việc `empty_ready`).
            reason = payload.get("reason") or "no_work"
            cd = payload.get("clip_gen_cooldown") or {}
            if cd:
                note = f"clip_gen cooldown: {cd.get('reason') or 'cooldown'} — không phải hết việc"
            elif reason == "preflight_required":
                note = "preflight_required — chưa ack guide"
            elif reason == "system_frozen":
                note = "system_frozen — hệ thống đang đóng băng"
            else:
                note = "hết việc"
            presence.heartbeat(store, caller, {"state": "idle", "note": note})
    except presence.PresenceError:
        pass  # identity vừa bị thu hồi giữa hai request — không phải lỗi của job
    except Exception:  # noqa: BLE001
        logger.warning("note work presence failed for %s", caller, exc_info=True)


@app.get("/api/v1/work/next")
def get_work_next(request: Request = None):
    """Muse xin việc ở BẤT KỲ job nào — không cần biết item_id.

    Trả shot đã được giữ chỗ (claim_lease_until) như `next_shot`, kèm `item_id`
    để muse biết đang làm ở đâu. Không có việc thì `reason="no_work"`.
    """
    auth.require(request, "ingest")
    caller, scope = auth.identity_for(request)

    def done(payload: dict) -> dict:
        # Nhận việc = đang sống. Không ghi presence ở đây thì muse làm việc thật
        # mà bảng vận hành vẫn trống: đo trên prod 2026-12-13, `work/next` được
        # gọi 9 lần/10 phút từ ngoài (qua Caddy) trong khi `/muse/live` báo 0 con
        # sống. Owner nhìn bảng rồi đi tìm lỗi ở chỗ không có lỗi.
        _note_work_presence(caller, payload)
        return payload

    # Hàng ưu tiên SỐ 1: lệnh trực tiếp từ owner cho ĐÚNG muse này. Muse khác
    # không thấy gì; đặt trước cả preflight/blind_gate/work_priority để lệnh
    # không bị bỏ lỡ. Nhận xong server đánh dấu `claimed` — không phát lại.
    directive = directives.next_for(store, caller)
    if directive:
        return done({
            "shot": None,
            "reason": "owner_directive",
            "item_id": None,
            "claim_lease_until": None,
            "message": directive["message"],
            "directive": directive,
            "ack_endpoint": f"/api/v1/muse/directives/{directive['id']}/done",
        })

    # Server-side gate: khong co ack dung version thi khong tra viec.
    if scope != "admin":
        st = preflight.status(store, caller)
        if not st.get("ok"):
            return {
                "shot": None,
                "reason": "preflight_required",
                "item_id": None,
                "claim_lease_until": None,
                "preflight": st,
            }
    # Việc chấm mù được ưu tiên mặc định, NHƯNG nếu owner bật cờ `work_priority`
    # (trong bảng `system_flags`, POST /api/v1/system/work-priority) thì lane được
    # chọn sẽ được đẩy lên ĐẦU hàng (rơi về thứ tự mặc định nếu lane đó hết việc).
    _backfill_thumbnail_gate(store, prod_queue)
    active_priority = service_flags.get_work_priority(store)
    dispatched: dict = {"shot": None, "reason": "no_work", "item_id": None, "claim_lease_until": None}

    def _try_blind_gate():
        judge = blind_gate.next_task(store, caller)
        if not judge.get("task"):
            return None
        t_kind = judge["task"].get("kind")
        bg_instr = (
            "Tải JSON split_plan tại artifact_url, chấm theo RUBRIC_SPLIT_100@v1 "
            "(4 chiều: pacing 0..30, boundary_integrity 0..25, i2v_visualizability 0..25, "
            "reuse_accuracy 0..20) rồi POST score_endpoint. Hard fail nếu mất/bóp méo nội dung "
            "hoặc shot con >12s."
            if t_kind == "shot_split"
            else (
                "Tải artifact_url, chấm theo RUBRIC_100@v1 (5 chiều / 100 điểm), "
                "rồi POST score_endpoint. Không đọc prompt hay visual_prompt. "
                "Nếu có reference_urls: MỞ HẾT ảnh thật trước khi cho điểm — "
                "sai silhouette so với vật thật là hard_fail, không phải điểm thấp. "
                "Nếu có ảnh chân dung reference: vẽ mặt stylized 3D matte khớp ảnh ref là ĐÚNG LUẬT "
                "(không áp luật cũ faceless/no likeness)."
            )
        )
        return done({
            "shot": None,
            "reason": "blind_gate",
            "item_id": None,
            "claim_lease_until": None,
            "blind_gate": {
                **judge["task"],
                "instruction": bg_instr,
                "docs": "docs/BLIND_GATE_API.md",
            },
        })

    def _try_shadow_prompt():
        sp = shadow_prompt.next_task(store, caller)
        if not sp:
            return None
        return done({
            "shot": None,
            "reason": sp["reason"],
            "item_id": sp["item_id"],
            "claim_lease_until": sp["claim_lease_until"],
            "shadow_prompt": sp["payload"],
        })

    def _try_shot_split():
        from . import service_shot_split as shot_split

        ss = shot_split.next_draft_task(store, caller)
        if not ss:
            return None
        return done({
            "shot": None,
            "reason": ss["reason"],
            "item_id": ss["item_id"],
            "claim_lease_until": ss["claim_lease_until"],
            "shot_split": ss["shot_split"],
        })

    def _try_dispatcher():
        nonlocal dispatched
        dispatched = work_dispatch.next_work(
            store, board, caller, privileged=_is_board_privileged(caller, scope))
        if dispatched.get("shot"):
            return done(dispatched)
        if dispatched.get("reason") == "system_frozen":
            # Freeze là toàn cục: không được rơi xuống thumbnail/factory/final_qc_review.
            return done(dispatched)
        return None

    lane_order: list[str] = ["blind_gate", "shadow_prompt", "shot_split", "dispatcher"]
    if active_priority in service_flags.DISPATCHER_PRIORITIES:
        lane_order = ["dispatcher"] + [x for x in lane_order if x != "dispatcher"]
    elif active_priority in lane_order:
        lane_order = [active_priority] + [x for x in lane_order if x != active_priority]

    lanes = {
        "blind_gate": _try_blind_gate,
        "shadow_prompt": _try_shadow_prompt,
        "shot_split": _try_shot_split,
        "dispatcher": _try_dispatcher,
    }
    for lane_name in lane_order:
        res = lanes[lane_name]()
        if res is not None:
            return res
    # Hết việc gen/chấm mới phát việc thumbnail — điều kiện cứng để assemble/publish.
    # Dispatcher cũ không phát việc này, nên phát ở đây: vẫn work/next, vẫn qua preflight.
    active_item = prod_queue.active_item(store)
    thumb_failed = None
    if active_item:
        thumbs = todos.list_images(active_item, kind="thumbnail")
        if thumbs:
            # Thumbnail ĐÃ CÓ nhưng trượt cổng: phải phát lại việc vẽ kèm lỗi cụ
            # thể. Không có nhánh này thì ảnh đã tồn tại ⇒ không bao giờ hỏi lại
            # ⇒ item kẹt ở cổng ráp vĩnh viễn. Tối đa 3 lần trượt rồi nhường
            # owner (cùng triết lý circuit breaker của shot).
            g = store.query_one(
                "SELECT task_id, status, final_score FROM blind_gate_tasks WHERE item_id=? "
                "AND artifact_kind='thumbnail' AND status != 'void' "
                "ORDER BY created_at DESC LIMIT 1", (active_item,))
            if g and g["status"] == "failed":
                fails = store.query_one(
                    "SELECT COUNT(*) n FROM blind_gate_tasks WHERE item_id=? "
                    "AND artifact_kind='thumbnail' AND status='failed'",
                    (active_item,))["n"]
                if int(fails) < 3:
                    notes = [
                        r["fix_instruction"] for r in store.query(
                            "SELECT fix_instruction FROM blind_gate_scores WHERE task_id=? "
                            "AND total < 90 ORDER BY created_at DESC LIMIT 3",
                            (g["task_id"],)) if (r["fix_instruction"] or "").strip()
                    ]
                    thumb_failed = {
                        "previous_score": g["final_score"],
                        "attempt": int(fails),
                        "fix_instructions": notes,
                    }
    if active_item and (not todos.list_images(active_item, kind="thumbnail") or thumb_failed):
        item_row = store.query_one("SELECT title FROM items WHERE id=?", (active_item,)) or {}
        first_shot = store.query_one(
            "SELECT narration FROM shots WHERE item_id=? ORDER BY index_num LIMIT 1",
            (active_item,)) or {}
        hook = (first_shot.get("narration") or "")[:140]
        return done({
            "shot": None,
            "reason": "needs_thumbnail",
            "item_id": active_item,
            "claim_lease_until": None,
            "thumbnail": {
                "kind": "thumbnail",
                "upload_endpoint": f"/api/v1/todos/{active_item}/images",
                "required": True,
                "blocks": ["assemble", "youtube_publish"],
                "prompt_hint": (
                    f"16:9 YouTube Thumbnail (1280x720): high-contrast focal visual for "
                    f"'{item_row.get('title') or active_item}', hook concept: '{hook}', "
                    "bold minimal 2-3 word text overlay, Crayon Capital editorial contrast."
                ),
                "note": "Upload multipart: file, kind=thumbnail. Không phải keyframe; "
                        "không gắn shot_index. Thiếu ảnh này thì confirm-assemble trả 422.",
                **({"regenerate": True, "gate_feedback": thumb_failed}
                   if thumb_failed else {}),
            },
        })
    # Hết việc sản xuất chính -> kiểm tra Nhà Máy Kịch Bản (buffer-capped <= 2).
    # KHOÁ khi job đang bật còn shot chưa xong: muse không được tiêu lượt vào
    # đề xuất/scout trong lúc pilot còn shot đỏ chờ gỡ (đo 2026-12-17: shot 2
    # kẹt HUMAN_REJECT, muse-04 ngồi long_proposal_review, muse-06 giữ
    # signal_pitch suốt). Cùng luật với `/muse-proposals/next`.
    factory_task = None
    if not _active_item_has_shot_work():
        factory_task = script_factory.next_factory_task(store, caller, proposals_svc=proposals)
    else:
        # Job sản xuất đang bận vẫn không chặn bảo đảm mỗi scout có 1 proposal
        # daily/ngày (suất đầu tiên); các việc factory khác vẫn khoá như cũ.
        factory_task = script_factory.first_daily_scout_task(store, caller)
    if factory_task:
        return done(factory_task)
    # P1-5: việc chấm bản ráp cuối xếp SAU cùng — không được giành suất với
    # shot/thumbnail/factory (đo 2026-12-20: đặt trước work_dispatch làm
    # work/next trả final_qc_review thay vì needs_thumbnail của job đang chạy).
    fr_task = final_qc_review.next_final_review_task(store, caller)
    if fr_task:
        return done({
            "shot": None,
            "reason": "final_qc_review",
            "item_id": fr_task["item_id"],
            "claim_lease_until": None,
            "final_qc_review": fr_task,
        })
    if dispatched.get("shot") is None and "clip_gen_cooldown" not in dispatched:
        cd = presence.active_capability_cooldown(store, caller)
        if cd:
            dispatched = {
                **dispatched,
                "clip_gen_cooldown": cd,
                "retry_after_sec": dispatched.get("retry_after_sec")
                or presence.CLIP_GEN_RETRY_AFTER_SEC,
            }
    return done(dispatched)


@app.get("/api/v1/muse/alerts")
def get_muse_alerts(request: Request = None, limit: int = 50):
    """Lịch sử cảnh báo muse treo (mới nhất trước)."""
    auth.require(request, "manager")
    return {"alerts": muse_alert.recent_alerts(store, limit)}


@app.post("/api/v1/muse/alerts/scan")
async def scan_muse_alerts(request: Request):
    """Quét ngay (nút "Quét ngay" trên dashboard + test tay).

    `threshold_sec` trong body là tuỳ chọn, chỉ để thử nghiệm; bỏ trống thì lấy
    env/mặc định. Không bao giờ ném vì lỗi gửi Telegram.
    """
    auth.require(request, "manager")
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    threshold = payload.get("threshold_sec")
    if threshold is not None:
        try:
            threshold = int(threshold)
        except (TypeError, ValueError):
            raise ApiError(422, "`threshold_sec` phải là số nguyên.", "validation_error")
    return await run_in_threadpool(
        muse_alert.scan_and_alert, store, threshold_sec=threshold)


@app.post("/api/v1/muse/alerts/{alert_id}/ack")
def ack_muse_alert(alert_id: str, request: Request):
    """Đánh dấu đã xử lý. Gọi lại nhiều lần vẫn 200 (dashboard có thể double-click)."""
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    try:
        return {"ok": True, "alert": muse_alert.ack_alert(store, alert_id, caller)}
    except muse_alert.MuseAlertError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.delete("/api/v1/muse/{muse}/cooldowns")
def delete_muse_cooldown(muse: str, capability: str = "clip_gen", request: Request = None):
    """Manager gỡ cooldown capability (vd clip_gen) cho một muse."""
    auth.require(request, "manager")
    cleared = presence.clear_capability_cooldown(store, muse, capability)
    return {"ok": True, "identity": muse, "capability": capability, "cleared": bool(cleared)}


@app.get("/api/v1/muse/live")
def get_muse_live(request: Request = None):
    """Danh sách muse còn sống / đang làm gì / con nào treo."""
    auth.require(request, "manager")
    return presence.live_muses(store)


# -- Phase 1: cổng duyệt SCRIPT (mỗi shot phải 2 approve trước khi gen) -------

def _script_gate_enabled(item_id: str) -> bool:
    """Đọc cờ cổng script của item (1 query, không đoán)."""
    row = store.query_one(
        "SELECT COALESCE(script_gate_enabled,0) AS g FROM items WHERE id=?", (item_id,))
    return bool(row and row["g"])


@app.post("/api/v1/todos/{item_id}/shots/{shot_index}/priority")
async def set_shot_priority(item_id: str, shot_index: int, request: Request):
    """Gắn cờ ưu tiên cho 1 shot (manager).

    `priority` càng lớn càng được trả trước, **trong cùng một nhóm việc**. Nó
    không cho nhảy cóc cổng script hay luật 2 phiếu — shot chưa duyệt script
    vẫn nằm ở `script_pending` dù priority = 100.
    """
    auth.require(request, "manager")
    try:
        payload = await request.json()
    except Exception:
        raise ApiError(422, "Invalid JSON payload", "validation_error")
    if not isinstance(payload, dict) or "priority" not in payload:
        raise ApiError(422, "Body phải có `priority` (số nguyên).", "validation_error")
    try:
        prio = int(payload.get("priority"))
    except (TypeError, ValueError):
        raise ApiError(422, "`priority` phải là số nguyên.", "validation_error")
    if not 0 <= prio <= 100:
        raise ApiError(422, "`priority` phải trong khoảng 0..100.", "validation_error")
    row = store.query_one(
        "SELECT id FROM shots WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (item_id, shot_index),
    )
    if not row:
        raise HTTPException(404, "shot not found")
    store.execute("UPDATE shots SET priority=?, updated_at=? WHERE id=?",
                  (prio, time.time(), row["id"]))
    return {"item_id": item_id, "shot_index": shot_index, "priority": prio}


@app.get("/api/v1/todos/{item_id}/shots/{shot_index}/script")
def get_shot_script_summary(item_id: str, shot_index: int, request: Request = None):
    """Trạng thái duyệt script của 1 shot + phiếu hiện hành."""
    auth.require(request, "read")
    try:
        return gate_script_summary(store, item_id, shot_index, _script_gate_enabled(item_id))
    except ScriptGateError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except KeyError:
        raise HTTPException(404, "todo item not found")


@app.post("/api/v1/todos/{item_id}/shots/{shot_index}/script-reviews")
async def post_script_review(item_id: str, shot_index: int, request: Request):
    """Nộp phiếu duyệt script: approve (2 phiếu khác người là chốt) hoặc reject.

    Reject bắt buộc `defect_code` + `reason` (>=40 ký tự) + `suggestion` (>=40);
    thiếu là 422 và KHÔNG ghi gì.
    """
    auth.require(request, "ingest")
    _require_preflight(request)
    caller, _ = auth.identity_for(request)
    try:
        payload = await request.json()
    except Exception:
        raise ApiError(422, "Invalid JSON payload", "validation_error")
    if not isinstance(payload, dict):
        raise ApiError(422, "Review body must be a JSON object", "validation_error")
    _rate_guard(caller, "review")
    enabled = _script_gate_enabled(item_id)
    try:
        return await run_in_threadpool(
            _idempotent_call,
            request,
            payload,
            lambda: gate_submit_script_review(
                store, item_id, shot_index, caller, payload, enabled),
            201,
            replay_status_200=True,
            add_replay_flag=True,
            reject_cross_caller=True,
        )
    except ScriptGateError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except KeyError:
        raise HTTPException(404, "todo item not found")


@app.post("/api/v1/todos/{item_id}/script-gate")
async def set_script_gate(item_id: str, request: Request):
    """Bật/tắt cổng duyệt script cho MỘT job (mặc định tắt).

    Tắt ⇒ mọi shot coi như đã duyệt (job cũ chạy y như trước). Bật ⇒ shot có
    `script_status` NULL bị coi là chờ duyệt, không được giao để gen.
    """
    auth.require(request, "manager")
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict) or "enabled" not in payload:
        raise ApiError(422, "Body phải có `enabled` (true/false).", "validation_error")
    enabled = 1 if payload.get("enabled") else 0
    if not store.query_one("SELECT 1 FROM items WHERE id=?", (item_id,)):
        raise HTTPException(404, "todo item not found")
    sets = ["script_gate_enabled=?", "updated_at=?"]
    params: list = [enabled, time.time()]
    if payload.get("approvals_required") is not None:
        try:
            req_i = int(payload["approvals_required"])
        except (TypeError, ValueError):
            raise ApiError(422, "approvals_required phải là số nguyên 1..10.", "validation_error")
        if not (1 <= req_i <= 10):
            raise ApiError(422, "approvals_required phải trong khoảng 1..10.", "validation_error")
        sets.append("script_approvals_required=?")
        params.append(req_i)
    if payload.get("feedback_required") is not None:
        sets.append("script_feedback_required=?")
        params.append(1 if payload["feedback_required"] else 0)
    params.append(item_id)
    store.execute(f"UPDATE items SET {', '.join(sets)} WHERE id=?", tuple(params))
    row = store.query_one(
        "SELECT script_gate_enabled, COALESCE(script_approvals_required,2) req, "
        "COALESCE(script_feedback_required,0) fb FROM items WHERE id=?", (item_id,)
    ) or {}
    return {
        "item_id": item_id,
        "script_gate_enabled": bool(row.get("script_gate_enabled")),
        "approvals_required": int(row.get("req") or 2),
        "feedback_required": bool(row.get("fb")),
    }


@app.get("/api/v1/muse/stuck-shorts")
def get_stuck_shorts(request: Request = None):
    """Short đang kẹt (chỉ đọc). Watchdog tự đóng theo TTL, endpoint này để owner
    thấy trước khi nó đóng — và để kiểm chứng watchdog không bắt nhầm short khoẻ."""
    auth.require(request, "manager")
    return {"stuck": short_find_stuck(store)}


@app.get("/api/v1/board/defect-codes")
def get_board_defect_codes(request: Request = None):
    """Bảng trừ điểm §4.2 — UI render checkbox từ đây, không hardcode."""
    auth.require(request, "read")
    return {"codes": defect_codes_public()}


@app.get("/api/v1/todos/{item_id}/shots/{shot_index}/comments")
def get_shot_comments(item_id: str, shot_index: int, request: Request = None):
    auth.require(request, "read")
    caller, scope = auth.identity_for(request)
    try:
        return board.list_comments(
            item_id, shot_index,
            caller=caller, privileged=_is_board_privileged(caller, scope),
        )
    except video_qc.VideoQCError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except BoardError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except KeyError:
        raise HTTPException(404, "todo item not found")


@app.post("/api/v1/todos/{item_id}/shots/{shot_index}/comments")
async def post_shot_comment(item_id: str, shot_index: int, request: Request):
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        payload = await request.json()
    except Exception:
        raise ApiError(422, "Invalid JSON payload", "validation_error")
    if not isinstance(payload, dict) or not isinstance(payload.get("body"), str):
        raise ApiError(422, "Comment body must be a string", "validation_error")
    try:
        return await run_in_threadpool(
            _idempotent_call,
            request,
            payload,
            lambda: board.add_comment(item_id, shot_index, caller, payload["body"]),
            201,
            replay_status_200=True,
            add_replay_flag=True,
            reject_cross_caller=True,
        )
    except video_qc.VideoQCError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except BoardError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except KeyError:
        raise HTTPException(404, "todo item not found")


def _proposal_lock_reason(caller: str, scope: str) -> str | None:
    """Đề xuất có đang bị khoá không (None = mở).

    Job đang bật còn shot chưa xong ⇒ khoá đường ĐẨY/CHẤM đề xuất với mọi
    identity không privileged. Không chỉ khoá đường phát việc (`work/next`,
    `/muse-proposals/next`): đo trên prod 2026-12-17 sau khi khoá phát việc,
    muse-06 vẫn gọi thẳng POST /muse-proposals và POST .../reviews (nó tự
    liệt kê đề xuất under_review rồi chấm), tiếp tục tiêu lượt vào đề xuất
    trong lúc pilot còn shot 2 chưa xanh.
    """
    if _is_board_privileged(caller, scope):
        return None
    return "production_first" if _active_item_has_shot_work() else None


def _require_proposal_not_locked(caller: str, scope: str) -> None:
    if _proposal_lock_reason(caller, scope):
        raise ApiError(
            409,
            "Job đang bật còn shot chưa xong — đề xuất tạm khoá. "
            "Gọi GET /api/v1/work/next để nhận việc sản xuất.",
            "production_first",
        )


@app.post("/api/v1/muse-proposals")
async def post_muse_proposal(request: Request):
    """Muse agent đẩy đề xuất ý tưởng short (tự schedule mỗi giờ). Trùng ý
    trong 72h → gộp vào đề xuất cũ (deduped=true), không tạo mới."""
    auth.require(request, "ingest")
    caller, scope = auth.identity_for(request)
    _require_proposal_not_locked(caller, scope)
    try:
        payload = await request.json()
    except Exception:
        raise ApiError(422, "Invalid JSON payload", "validation_error")
    if not isinstance(payload, dict):
        raise ApiError(422, "Proposal body must be a JSON object", "validation_error")
    try:
        return await run_in_threadpool(
            _idempotent_call, request, payload,
            lambda: proposals.create_proposal(caller, payload),
            201, replay_status_200=True, add_replay_flag=True, reject_cross_caller=True,
        )
    except ProposalError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/owner/request-proposal")
async def post_owner_request_proposal(request: Request):
    """Owner trigger 1 đề tài long_video (>15 phút): vào vòng blind review của muse
    chấm nội dung cực gắt; pass 2/3 → tự duyệt → job kịch bản (needs_research)."""
    auth.require(request, "admin")
    caller, _ = auth.identity_for(request)
    try:
        payload = await request.json()
    except Exception:
        raise ApiError(422, "Invalid JSON payload", "validation_error")
    if not isinstance(payload, dict):
        raise ApiError(422, "Body phải là JSON object", "validation_error")
    try:
        return await run_in_threadpool(proposals.create_owner_request, payload, caller)
    except ProposalError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.get("/api/v1/muse/daily-supply")
def get_muse_daily_supply(request: Request = None):
    """Brief daily supply cho muse: quota, cutoff, nguồn gợi ý, checklist evidence."""
    auth.require(request, "read")
    caller, _ = auth.identity_for(request)
    try:
        return service_daily_supply.muse_brief(store, caller)
    except service_daily_supply.DailySupplyError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.get("/api/v1/owner/daily-proposals")
def get_owner_daily_proposals(date: str = "", request: Request = None):
    """Bảng daily cho owner: funnel + proposal awaiting_owner của ngày (mặc định hôm nay)."""
    auth.require(request, "admin")
    day = date or service_daily_supply.local_day()
    try:
        return service_daily_supply.owner_daily(store, day)
    except service_daily_supply.DailySupplyError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/owner/daily-proposals/{date}/deliver")
def post_owner_daily_deliver(date: str, force: bool = False, request: Request = None):
    """Chốt digest daily: gom proposal awaiting_owner → web + Telegram (nếu cấu hình)."""
    auth.require(request, "admin")
    try:
        return service_daily_supply.deliver_daily_supply(store, date, force=force)
    except service_daily_supply.DailySupplyError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.get("/api/v1/muse/supply-stats")
def get_muse_supply_stats(days: int = 14, request: Request = None):
    """Admin: hiệu suất từng muse scout (nộp / hot / được duyệt) để phân quota."""
    auth.require(request, "admin")
    return service_daily_supply.supply_stats(store, days)


@app.get("/api/v1/muse-proposals/queue/needs-script")
def get_proposal_needs_script_queue(request: Request = None):
    """Hàng chờ ưu tiên gen kịch bản: priority ASC rồi created_at ASC."""
    auth.require(request, "read")
    return proposals.needs_script_queue()


@app.get("/api/v1/muse-proposals/next")
def get_next_proposal_review(mode: str | None = None, request: Request = None):
    """Reviewer xin 1 đề xuất đủ điều kiện chấm (kiểu board mode=review)."""
    auth.require(request, "read")
    caller, scope = auth.identity_for(request)
    if mode and mode != "review":
        raise ApiError(422, f"Unknown dispatch mode: {mode}", "invalid_mode")
    _require_topic_rubric(request)
    # Việc sản xuất đi trước. `/work/next` đã xếp việc gen lên trên, nhưng các
    # muse poll riêng endpoint này nên chúng chấm đề xuất suốt trong khi job
    # đang bật vẫn còn shot chưa xong. Chặn ở đây để một con không bỏ qua
    # job đang chạy.
    if not _is_board_privileged(caller, scope) and _active_item_has_shot_work():
        return {
            "proposal": None,
            "reason": "production_first",
            "retry_after_sec": 30,
            "hint": "Job đang bật còn shot chưa xong — gọi GET /api/v1/work/next.",
        }
    try:
        return proposals.next_review_proposal(caller)
    except ProposalError as e:
        raise ApiError(e.status_code, e.message, e.code)


def _active_item_has_shot_work() -> bool:
    """Job đang bật có shot nào chưa đạt không (chưa có clip, hoặc chưa xanh)."""
    try:
        item_id = prod_queue.active_item(store)
        if not item_id:
            return False
        row = store.query_one(
            "SELECT COUNT(*) c FROM shots WHERE item_id=? AND status != 'superseded' "
            "AND (video_hash IS NULL OR video_hash = '' "
            "OR COALESCE(board_status, '') != 'green')",
            (item_id,),
        )
        return bool(int((row or {}).get("c") or 0))
    except Exception:  # noqa: BLE001 — chặn việc đề xuất không được làm sập endpoint
        return False


@app.get("/api/v1/muse-proposals")
def list_muse_proposals(status: str | None = None, request: Request = None):
    auth.require(request, "read")
    caller, scope = auth.identity_for(request)
    try:
        out = proposals.list_proposals(status)
        out["proposals"] = [
            proposals.get_proposal(p["id"], caller=caller,
                                   privileged=_is_board_privileged(caller, scope))
            for p in out["proposals"]
        ]
        return out
    except ProposalError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.get("/api/v1/muse-proposals/{proposal_id}")
def get_muse_proposal(proposal_id: str, request: Request = None):
    auth.require(request, "read")
    caller, scope = auth.identity_for(request)
    try:
        return proposals.get_proposal(proposal_id, caller=caller,
                                      privileged=_is_board_privileged(caller, scope))
    except ProposalError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/muse-proposals/{proposal_id}/reviews")
async def post_proposal_review(proposal_id: str, request: Request):
    auth.require(request, "ingest")
    caller, scope = auth.identity_for(request)
    _require_proposal_not_locked(caller, scope)
    try:
        payload = await request.json()
    except Exception:
        raise ApiError(422, "Invalid JSON payload", "validation_error")
    if not isinstance(payload, dict):
        raise ApiError(422, "Review body must be a JSON object", "validation_error")
    if "score" in payload:
        # Q3: score do server tính từ tổng 4 trục — client gửi score bị chặn
        # (mirror client_score_rejected của Shot Board).
        raise ApiError(
            422, "Client cannot submit score; server computes score from dimensions.",
            "client_score_rejected",
        )
    if "dimensions" not in payload:
        raise ApiError(
            422, "Review body phải có dimensions (hook/topicality/freshness/feasibility).",
            "validation_error",
        )
    _require_topic_rubric(request)
    try:
        return await run_in_threadpool(
            _idempotent_call, request, payload,
            lambda: proposals.submit_proposal_review(
                caller, proposal_id, payload["dimensions"], payload.get("comment"),
                payload.get("heat_check"),
            ),
            201, replay_status_200=True, add_replay_flag=True, reject_cross_caller=True,
        )
    except ProposalError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/muse-proposals/{proposal_id}/heat-refresh")
def post_proposal_heat_refresh(proposal_id: str, request: Request = None):
    """Admin: tính lại heat (force) cho signal của proposal; parked + hot → duyệt lại."""
    auth.require(request, "admin")
    try:
        return proposals.recheck_heat(proposal_id)
    except ProposalError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/muse-proposals/{proposal_id}/convert-to-brief")
async def post_proposal_convert(proposal_id: str, request: Request):
    """Script-writer tiêu thụ hàng chờ needs_script (Q6): tạo brief qua
    BriefService hiện có, proposal chuyển in_production kèm brief_id."""
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        return await run_in_threadpool(
            _idempotent_call, request, {},
            lambda: proposals.convert_to_brief(proposal_id, caller),
            201, replay_status_200=True, add_replay_flag=True, reject_cross_caller=True,
        )
    except ProposalError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/muse-proposals/{proposal_id}/approve")
async def post_proposal_approve(proposal_id: str, request: Request):
    """Owner duyệt → needs_script (hàng chờ ưu tiên gen kịch bản)."""
    auth.require(request, "admin")
    priority: int | None = None
    try:
        payload = await request.json()
        if isinstance(payload, dict) and payload.get("priority") is not None:
            priority = int(payload["priority"])
    except Exception:
        pass
    try:
        return await run_in_threadpool(proposals.approve_proposal, proposal_id, priority)
    except ProposalError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/muse-proposals/{proposal_id}/reject")
async def post_proposal_reject(proposal_id: str, request: Request):
    auth.require(request, "admin")
    reason = None
    try:
        payload = await request.json()
        if isinstance(payload, dict):
            reason = (payload.get("reason") or "").strip() or None
    except Exception:
        pass
    try:
        return await run_in_threadpool(proposals.reject_proposal, proposal_id, reason)
    except ProposalError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.get("/api/v1/agent/inbox")
def get_agent_inbox(request: Request):
    auth.require(request, "read")
    caller, scope = auth.identity_for(request)
    return board.agent_inbox(caller, privileged=_is_board_privileged(caller, scope))


@app.get("/api/v1/todos/{item_id}/board/summary")
def get_board_summary(item_id: str, request: Request):
    auth.require(request, "read")
    try:
        return board.board_summary(item_id)
    except KeyError:
        raise HTTPException(404, "todo item not found")


@app.post("/api/v1/board/migrate-legacy-videos")
async def post_migrate_legacy_videos(request: Request):
    """B2: map todo_videos chưa gắn board về shots (covered trước, heuristic
    theo thứ tự sau) + grandfathered — idempotent, chạy lại trả mapped=0."""
    auth.require(request, "admin")
    return await run_in_threadpool(board.migrate_legacy_videos)


@app.post("/api/v1/board/migrate-grandfathered")
async def post_migrate_grandfathered(request: Request):
    auth.require(request, "admin")
    board_enabled_at: float | None = None
    try:
        payload = await request.json()
        if isinstance(payload, dict) and payload.get("board_enabled_at") is not None:
            board_enabled_at = float(payload["board_enabled_at"])
    except Exception:
        pass
    return await run_in_threadpool(board.migrate_grandfathered, board_enabled_at)


@app.patch("/api/v1/todos/{item_id}/shots/{shot_index}")
@app.post("/api/v1/todos/{item_id}/shots/{shot_index}/check")
def update_single_todo_shot_check(
    item_id: str,
    shot_index: int,
    body: ShotCheckUpdate,
    request: Request = None,
):
    auth.require(request, "ingest")
    upd = body.model_dump(exclude_none=True)
    upd["shot_index"] = int(shot_index)
    try:
        return todos.update_shot_checklist(item_id, updates=[upd], actor="user")
    except KeyError:
        raise HTTPException(404, "todo item not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.patch("/api/v1/todos/{item_id}/shots/{shot_index}/script")
async def patch_shot_script(item_id: str, shot_index: int, request: Request):
    """Sửa câu chữ / prompt của một shot.

    Mọi muse đều sửa được, nhưng sửa xong shot về `pending_review` và phải qua
    2 phiếu duyệt trước khi audio được dựng lại — sửa mà không ai xem là sửa
    theo cảm tính.
    """
    auth.require(request, "ingest")
    caller, _ = auth.identity_for(request)
    try:
        payload = await request.json()
    except Exception:
        raise ApiError(422, "Invalid JSON payload", "validation_error")
    if not isinstance(payload, dict):
        raise ApiError(422, "Body phải là JSON object.", "validation_error")
    _rate_guard(caller, "review")
    try:
        return await run_in_threadpool(
            script_rev.edit_shot, store, item_id, shot_index, payload, caller)
    except script_rev.RevisionError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.post("/api/v1/todos/{item_id}/audio/rebuild")
async def post_audio_rebuild(item_id: str, request: Request):
    """Dựng lại audio từ câu chữ hiện tại, đúng chuẩn audio_config.yaml."""
    auth.require(request, "manager")
    caller, _ = auth.identity_for(request)
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    try:
        # Trả 202 ngay: dựng lại audio là hàng trăm lời gọi TTS, không thể giữ
        # request suốt 10 phút.
        res = await run_in_threadpool(
            script_rev.start_audio_rebuild, store, item_id, actor=caller,
            voice=payload.get("voice"), bgm_enabled=payload.get("bgm_enabled"),
            force=bool(payload.get("force")))
        return JSONResponse(res, status_code=202)
    except script_rev.RevisionError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.get("/api/v1/todos/{item_id}/audio/rebuild/status")
def get_audio_rebuild_status(item_id: str, request: Request = None):
    """Trạng thái lần dựng lại audio gần nhất của job."""
    auth.require(request, "read")
    return script_rev.rebuild_status(item_id)


@app.post("/api/v1/todos/{item_id}/shots/direction/rebuild")
async def post_rebuild_direction(item_id: str, request: Request):
    """Sinh lại prompt ảnh cho cả job theo CHUẨN (phân bổ cỡ cảnh, palette, quota).

    Mặc định chỉ trả bản nháp để xem trước (`dry_run`); muốn ghi thật thì
    gửi `{"apply": true}`.
    """
    auth.require(request, "ingest")
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    apply = bool(payload.get("apply"))
    chapters = int(payload.get("chapters") or 5)
    # Đổi prompt mà giữ ảnh cũ thì muse tiếp tục gen clip từ ảnh sai. Cho phép
    # reset có chủ đích khi sửa cả batch (body: {"reset_keyframes": true}).
    reset_keyframes = bool(payload.get("reset_keyframes"))

    rows = [dict(r) for r in store.query(
        "SELECT index_num, narration, visual_prompt, shot_type, on_screen_text, "
        "keyframe_status, keyframe_asset_id FROM shots "
        "WHERE item_id=? AND status != 'superseded' ORDER BY index_num",
        (item_id,))]
    if not rows:
        raise ApiError(422, "Job chưa có shot nào.", "no_shots")

    new = shot_direction.rebuild_prompts(rows, chapters=chapters)
    preview = [{"index": n["index"], "visual_prompt": n["visual_prompt"],
                "shot_type": n["shot_type"], "on_screen_text": n["on_screen_text"],
                "before": rows[i].get("visual_prompt")} for i, n in enumerate(new)]

    if apply:
        t = now()
        invalidated = 0
        with store.transaction() as conn:
            for i, n in enumerate(new):
                idx = int(n["index"])
                before = (rows[i].get("visual_prompt") or "").strip()
                changed = before != (n["visual_prompt"] or "").strip()
                had_keyframe = bool(
                    rows[i].get("keyframe_status") or rows[i].get("keyframe_asset_id"))
                conn.execute(
                    "UPDATE shots SET visual_prompt=?, shot_type=?, on_screen_text=?, "
                    "updated_at=? WHERE item_id=? AND index_num=? AND status != 'superseded'",
                    (n["visual_prompt"], n["shot_type"], n["on_screen_text"] or None,
                     t, item_id, idx))
                if had_keyframe and (changed or reset_keyframes):
                    invalidated += 1
                    conn.execute(
                        "DELETE FROM keyframe_reviews WHERE item_id=? AND shot_index=?",
                        (item_id, idx))
                    # keyframe_url trong API đọc từ todo_images, không đọc
                    # shots.keyframe_asset_id — không xóa ở đây thì ảnh cũ vẫn hiện.
                    conn.execute(
                        "DELETE FROM todo_images WHERE item_id=? AND kind='keyframe' "
                        "AND shot_index=?", (item_id, idx))
                    conn.execute(
                        "UPDATE shots SET keyframe_status=NULL, keyframe_round=0, "
                        "keyframe_hash=NULL, keyframe_asset_id=NULL, "
                        "keyframe_reject_count=0, updated_at=? "
                        "WHERE item_id=? AND index_num=?",
                        (t, item_id, idx))
        after = [{"index": n["index"], "narration": rows[i].get("narration"),
                  "visual_prompt": n["visual_prompt"], "shot_type": n["shot_type"],
                  "on_screen_text": n["on_screen_text"]} for i, n in enumerate(new)]
        return {"applied": True, "shots": len(new),
                "keyframes_invalidated": invalidated,
                "score": script_rubric.score_visual(after),
                "sample": preview[:3]}

    after = [{"index": n["index"], "narration": rows[i].get("narration"),
              "visual_prompt": n["visual_prompt"], "shot_type": n["shot_type"],
              "on_screen_text": n["on_screen_text"]} for i, n in enumerate(new)]
    return {"applied": False, "shots": len(new),
            "score": script_rubric.score_visual(after), "sample": preview[:5]}


@app.get("/api/v1/todos/{item_id}/visual/rubric")
def get_visual_rubric(item_id: str, request: Request = None):
    """Chấm PHÂN BỔ prompt ảnh — không chấm từng câu.

    Đo job ISS: từng prompt đọc riêng đều ổn, nhưng 57% là wide, 100% máy quay
    chậm, 2 palette cho 13 phút ⇒ video nhìn đơn điệu. Lỗi nằm ở cả bộ.
    """
    auth.require(request, "read")
    shots = store.query(
        "SELECT index_num, shot_type, narration, visual_prompt FROM shots "
        "WHERE item_id=? AND status != 'superseded' ORDER BY index_num ASC", (item_id,))
    rows = [dict(r) for r in shots]
    return {**script_rubric.lint_visual(rows), "score": script_rubric.score_visual(rows)}


@app.post("/api/v1/script/rubric/check")
async def post_script_rubric_check(request: Request):
    """Chấm một kịch bản NHÁP trước khi tạo job.

    Agent viết kịch bản cần biết mình sai chuẩn ở đâu trước khi nộp — nếu chỉ
    chấm được sau khi đã tạo job thì mỗi lần sửa là một lần tạo job rác.
    """
    auth.require(request, "ingest")
    try:
        payload = await request.json()
    except Exception:
        raise ApiError(422, "Invalid JSON payload", "validation_error")
    shots = (payload or {}).get("shots")
    if not isinstance(shots, list) or not shots:
        raise ApiError(422, "Cần `shots` là list không rỗng.", "validation_error")
    rows = []
    for i, s in enumerate(shots, start=1):
        if not isinstance(s, dict):
            raise ApiError(422, f"shots[{i}] phải là object.", "validation_error")
        rows.append({
            "index": int(s.get("index") or i),
            "narration": s.get("narration") or "",
            "visual_prompt": s.get("visual_prompt") or s.get("visual_prompt_clean") or "",
            "shot_type": s.get("shot_type") or "scene",
            "beat_type": s.get("beat_type"),
            "on_screen_text": s.get("on_screen_text"),
            "audio_start_sec": s.get("audio_start_sec"),
            "audio_end_sec": s.get("audio_end_sec"),
        })
    return script_rubric.lint_item(rows)


@app.get("/api/v1/todos/{item_id}/script/rubric")
def get_script_rubric(item_id: str, request: Request = None):
    """Chấm toàn bộ kịch bản theo rubric máy — chuẩn chung để sửa và chấm."""
    auth.require(request, "read")
    shots = store.query(
        "SELECT index_num, shot_type, beat_type, narration, visual_prompt, "
        "on_screen_text, audio_start_sec, audio_end_sec FROM shots WHERE item_id=? "
        "AND status != 'superseded' ORDER BY index_num ASC", (item_id,))
    rows = [dict(s) for s in shots]
    return script_rubric.lint_item(rows)


@app.post("/api/v1/todos/{item_id}/confirm-assemble")
def confirm_assemble_todo(
    item_id: str,
    body: ConfirmAssembleRequest | None = None,
    request: Request = None,
):
    auth.require(request, "ingest")
    req = body or ConfirmAssembleRequest()
    # 3c.2: `allow_shortfall` = ráp dù tổng clip NGẮN hơn audio ⇒ ra video hụt,
    # không được để scope `ingest` tự bật (muse tự miễn kiểm tra là vô nghĩa).
    # `allow_missing_thumbnail` thì GIỮ cho ingest: thiếu thumbnail là thiếu file
    # phụ, không làm hỏng video, và agent hiện tại không upload thumbnail.
    # Cửa thoát cho job cũ bị kẹt: VIDEO_ALLOW_INGEST_SHORTFALL_BYPASS=1.
    if req.allow_shortfall and os.environ.get(
            "VIDEO_ALLOW_INGEST_SHORTFALL_BYPASS", "0") != "1":
        auth.require(request, "manager")
    try:
        board.check_assemble_gate(item_id)
        result = assembler.confirm_and_assemble(
            item_id,
            burn_subtitles=req.burn_subtitles,
            allow_shortfall=req.allow_shortfall,
            watermark_enabled=req.watermark_enabled,
            watermark_text=req.watermark_text,
            allow_missing_thumbnail=req.allow_missing_thumbnail,
        )
    except video_qc.VideoQCError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except BoardError as e:
        raise ApiError(e.status_code, e.message, e.code)
    except KeyError:
        raise HTTPException(404, "todo item not found")
    except ThumbnailMissingError as e:
        return JSONResponse(
            {
                "error": "thumbnail_missing",
                "message": "Job chưa có ảnh Thumbnail (kind=thumbnail). Vui lòng upload 1 ảnh thumbnail trước khi hoàn thành job.",
                "hint": f"POST /api/v1/todos/{item_id}/images với kind=thumbnail",
                "video_progress": e.progress,
            },
            status_code=409,
        )
    except ShortfallWarningError as e:
        return JSONResponse(
            {
                "error": "video_duration_shortfall",
                "shortfall_warning": e.progress["shortfall_warning"],
                "hint": (
                    "Tổng thời lượng tất cả video gửi vào vẫn ngắn hơn thời lượng Audio EN. "
                    "Hãy gửi thêm video tiếp theo hoặc truyền allow_shortfall=true để xác nhận vẫn ráp."
                ),
                "video_progress": e.progress,
            },
            status_code=409,
        )
    except AssembleBusyError as e:
        return JSONResponse(
            {
                "error": "assemble_busy",
                "message": e.detail,
                "hint": "Đang có một lượt ráp chạy cho item này. Chờ xong rồi ráp lại; "
                        "chạy song song sẽ làm hỏng file tạm của nhau.",
            },
            status_code=409,
        )
    except ClipGateError as e:
        return JSONResponse(
            {
                "error": "clip_gate_unmet",
                "message": e.message,
                "failed_clip": e.as_dict(),
                "hint": (
                    "Mỗi clip phải có task chấm mù `clip` đã PASS cho đúng bytes "
                    "hiện tại trước khi ráp. Chấm clip (hoặc chấm lại nếu clip đã "
                    "bị thay) rồi gọi lại confirm-assemble."
                ),
            },
            status_code=409,
        )
    except AssembleLayerError as e:
        # Trả nguyên stderr của ffmpeg: đây là thứ trước đây bị nuốt, khiến
        # "ráp lỗi" không thể chẩn đoán từ phía client.
        return JSONResponse(
            {
                "error": "assemble_ffmpeg_failed",
                "message": str(e),
                "failed_layer": e.as_dict(),
                "hint": "Các shot đã chuẩn hoá xong được giữ lại; ráp lại sẽ bỏ qua "
                        "phần đó. Xem `failed_layer.stderr` để biết ffmpeg than gì.",
            },
            status_code=409,
        )
    except ValueError as e:
        raise HTTPException(422, str(e))
    except domain.TransitionError as e:
        raise HTTPException(409, str(e))
    return _idempotent(request, result, 200)


@app.get("/api/v1/todos/{item_id}/final-qc")
def get_todo_final_qc(item_id: str, deep: int = 0, request: Request = None):
    """P0-2 — QC bản ráp cuối: A/V duration, loudness, true peak, black/freeze/silence."""
    auth.require(request, "read")
    try:
        p = todos.get_final_video_path(item_id)
    except KeyError:
        raise HTTPException(404, "todo item not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    expected = None
    try:
        item = items.get(item_id) or {}
        audio_path = todos.resolve_audio_path(item_id)
        if audio_path and Path(audio_path).exists():
            from .pipeline_en.audio_generator_en import probe_media_duration
            expected = probe_media_duration(Path(audio_path))
    except Exception:  # noqa: BLE001 — thiếu audio thì bỏ đối chiếu, không chặn QC
        expected = None
    return final_qc.run_final_qc(p, expected_audio_dur=expected, deep=bool(deep))


@app.get("/api/v1/todos/{item_id}/final-qc/contact-sheet")
def get_todo_final_qc_contact_sheet(item_id: str, request: Request = None):
    """Contact sheet 6×5 (1 frame/10s) của bản ráp cuối — chạy tay, trả file JPEG."""
    auth.require(request, "read")
    try:
        p = todos.get_final_video_path(item_id)
    except KeyError:
        raise HTTPException(404, "todo item not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    out = data_dir() / "objects" / item_id / "exports" / "final_contact_sheet.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    if not final_qc.contact_sheet(p, out):
        raise HTTPException(500, "Không tạo được contact sheet (thiếu ffmpeg?)")
    return FileResponse(out, media_type="image/jpeg", filename=f"{item_id}_contact_sheet.jpg")


@app.get("/api/v1/todos/{item_id}/final-qc/review-summary")
def get_todo_final_qc_review_summary(item_id: str, request: Request = None):
    """P1-5 — tổng hợp phiếu chấm bản ráp cuối (2 judge + smart quorum)."""
    auth.require(request, "read")
    if not store.query_one("SELECT 1 FROM items WHERE id=?", (item_id,)):
        raise HTTPException(404, "todo item not found")
    return final_qc_review.summary(store, item_id)


@app.post("/api/v1/todos/{item_id}/final-qc/reviews")
async def post_todo_final_qc_review(item_id: str, request: Request):
    """P1-5 — giám khảo nộp phiếu chấm bản final (5 chiều + evidence)."""
    auth.require(request, "ingest")
    _require_preflight(request)
    caller, _ = auth.identity_for(request)
    try:
        body = await request.json()
    except Exception:
        raise ApiError(422, "Invalid JSON payload", "validation_error")
    if not isinstance(body, dict):
        raise ApiError(422, "Review body must be a JSON object", "validation_error")
    try:
        return await run_in_threadpool(
            final_qc_review.submit_final_review, store, item_id, caller, body
        )
    except final_qc_review.FinalReviewError as e:
        raise ApiError(e.status_code, e.message, e.code)


@app.api_route("/api/v1/todos/{item_id}/final-video", methods=["GET", "HEAD"])
def get_todo_final_video(item_id: str, download: bool = False, request: Request = None):
    auth.require(request, "read")
    try:
        p = todos.get_final_video_path(item_id)
    except KeyError:
        raise HTTPException(404, "todo item not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    return FileResponse(
        p,
        media_type="video/mp4",
        filename=f"{item_id}_final_en.mp4",
        content_disposition_type="attachment" if download else "inline",
    )


# -- Storage & Google Drive Sync ---------------------------------------------

@app.get("/api/v1/storage/status")
def get_storage_status(request: Request = None):
    auth.require(request, "read")
    return check_storage_health()


@app.post("/api/v1/todos/{item_id}/sync-gdrive")
def sync_todo_to_gdrive(
    item_id: str,
    purge_raw_clips: bool = False,
    body: SyncGdriveRequest | None = None,
    request: Request = None,
):
    auth.require(request, "ingest")
    item = items.get(item_id)
    if not item or item["status"] == "deleted":
        raise HTTPException(404, "todo item not found")
    purge = (body.purge_raw_clips if body else False) or purge_raw_clips
    res = sync_item_to_gdrive(item_id, purge_raw_clips_after_sync=purge)
    t = now()
    store.execute(
        "UPDATE items SET gdrive_status=?, gdrive_remote_path=?, "
        "gdrive_synced_at=?, purged_bytes=COALESCE(purged_bytes, 0) + ?, updated_at=? WHERE id=?",
        (
            res.get("status"),
            res.get("remote_path"),
            t if res.get("status") == "synced" else None,
            res.get("freed_bytes", 0),
            t,
            item_id,
        ),
    )
    if res.get("status") == "synced":
        items.event(item_id, None, "todo.gdrive_synced", "api", res)
    return res


# -- External Agent Feedback API ---------------------------------------------

@app.post("/api/v1/todos/{item_id}/feedback")
@app.post("/api/v1/todos/{item_id}/feedbacks")
async def submit_todo_feedback(item_id: str, request: Request):
    auth.require(request, "ingest")
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(422, "Invalid JSON payload")
    try:
        res = await run_in_threadpool(todos.submit_feedback, item_id, payload, actor="external_video_agent")
    except KeyError:
        raise HTTPException(404, "todo item not found")
    except ValueError as e:
        raise HTTPException(422, str(e))
    return await run_in_threadpool(_idempotent, request, res, 201)


@app.get("/api/v1/todos/{item_id}/feedback")
@app.get("/api/v1/todos/{item_id}/feedbacks")
def list_todo_feedbacks(
    item_id: str,
    status: str | None = None,
    category: str | None = None,
    request: Request = None,
):
    auth.require(request, "read")
    item = items.get(item_id)
    if not item or item["status"] == "deleted":
        raise HTTPException(404, "todo item not found")
    fbks = todos.list_feedbacks(item_id, status=status, category=category)
    summary = todos.get_feedback_summary(item_id)
    return {
        "item_id": item_id,
        "feedbacks": fbks,
        "summary": summary,
        "count": len(fbks),
    }


@app.patch("/api/v1/todos/{item_id}/feedback/{feedback_id}")
@app.post("/api/v1/todos/{item_id}/feedback/{feedback_id}/resolve")
def resolve_todo_feedback(
    item_id: str,
    feedback_id: str,
    body: FeedbackResolveRequest | None = None,
    request: Request = None,
):
    auth.require(request, "ingest")
    req = body or FeedbackResolveRequest()
    try:
        res = todos.resolve_feedback(
            item_id,
            feedback_id,
            status=req.status,
            resolution_note=req.resolution_note,
            actor="user",
        )
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    return res


@app.delete("/api/v1/todos/{item_id}/feedback/{feedback_id}")
def delete_todo_feedback(
    item_id: str,
    feedback_id: str,
    request: Request = None,
):
    auth.require(request, "ingest")
    try:
        res = todos.delete_feedback(item_id, feedback_id, actor="api")
    except KeyError as e:
        raise HTTPException(404, str(e))
    return res


# -- Audio Regeneration (Slower speech + Longer pauses + Warmer BGM) ---------

@app.post("/api/v1/todos/{item_id}/regenerate-audio")
def regenerate_todo_audio(
    item_id: str,
    body: AudioRegenerateRequest | None = None,
    request: Request = None,
):
    auth.require(request, "ingest")
    req = body or AudioRegenerateRequest()
    try:
        res = todos.regenerate_item_audio(
            item_id,
            slow_factor=req.slow_factor,
            extra_pause_sec=req.extra_pause_sec,
            bgm_enabled=req.bgm_enabled,
            bgm_duck_db=req.bgm_duck_db,
        )
    except KeyError:
        raise HTTPException(404, "todo item not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    return res


# -- External Agent Communication Guide --------------------------------------

@app.get("/api/v1/agent-guide")
def get_agent_guide(format: str | None = None, request: Request = None):
    auth.require(request, "read")
    guide_path = Path(__file__).resolve().parents[2] / "AGENT_API_GUIDE.md"
    if not guide_path.exists():
        # Fail loud: serving a placeholder silently let external agents run on
        # a stale standard. Missing guide is an ops error, not an empty doc.
        raise HTTPException(status_code=404, detail="Agent guide file missing on server")
    content = guide_path.read_text(encoding="utf-8")

    accept = request.headers.get("accept", "") if request else ""
    fmt_lower = (format or "").strip().lower()
    if fmt_lower in {"raw", "markdown", "md", "text"} or "text/markdown" in accept or "text/plain" in accept:
        from fastapi.responses import PlainTextResponse
        return PlainTextResponse(content, media_type="text/markdown")

    return {
        "title": "External Video Agent API Guide",
        "production_base_url": "https://vidfac.gacdero.vn",
        "raw_guide_url": "/api/v1/agent-guide?format=raw",
        "endpoints": [
            {"method": "GET", "path": "/api/v1/todos?status=todo", "description": "Step 1: Poll pending jobs"},
            {"method": "GET", "path": "/api/v1/todos/{item_id}", "description": "Step 2: Fetch full job package"},
            {"method": "GET", "path": "/api/v1/todos/{item_id}/shot-checklist", "description": "Step 2b: Poll shot generation checklist & remaining seconds per shot"},
            {"method": "PATCH", "path": "/api/v1/todos/{item_id}/shots/{shot_index}", "description": "Step 6b: Tick/update generated status & duration for a specific shot"},
            {"method": "PATCH", "path": "/api/v1/todos/{item_id}/shot-checklist", "description": "Step 6c: Batch tick/update shot checklist for video gen agent"},
            {"method": "GET", "path": "/api/v1/todos/{item_id}/audio", "description": "Step 3a: Download audio_en.wav"},
            {"method": "GET", "path": "/api/v1/todos/{item_id}/script", "description": "Step 3b: Download script_en.json"},
            {"method": "GET", "path": "/api/v1/todos/{item_id}/references", "description": "Step 3c: Harvest reference images"},
            {"method": "POST", "path": "/api/v1/todos/{item_id}/feedback", "description": "Step 4: Audit audio & submit feedback"},
            {"method": "POST", "path": "/api/v1/todos/{item_id}/images", "description": "Step 5: Upload generated keyframes/sheets AND mandatory 1 thumbnail (kind=thumbnail)"},
            {"method": "POST", "path": "/api/v1/todos/{item_id}/videos", "description": "Step 6: Upload sequential video clips"},
            {"method": "POST", "path": "/api/v1/todos/{item_id}/confirm-assemble", "description": "Step 7: Confirm & assemble"},
            {"method": "POST", "path": "/api/v1/todos/{item_id}/sync-gdrive", "description": "Manual trigger GDrive sync"},
            {"method": "GET", "path": "/api/v1/storage/status", "description": "Check storage health & GDrive status"},
        ],
        "markdown": content,
    }


# -- Short Studio (Phụ lục G) ---------------------------------------------------

@app.post("/api/v1/shorts")
def create_short(body: ShortCreate, request: Request = None):
    auth.require(request, "ingest")
    try:
        short = shorts.create(
            mode=body.mode, source_text=body.source_text,
            source_note=body.source_note or "",
            source_link=body.source_link or "",
            target_seconds=body.target_seconds, title=body.title,
            lang=body.lang,
        )
    except AdapterNotConfigured as e:
        raise HTTPException(503, f"Chưa cấu hình adapter LLM: {e}")
    except ValueError as e:
        raise HTTPException(422, str(e))
    return _idempotent(request, short, 201)


@app.get("/api/v1/shorts")
def list_shorts(status: str | None = None, q: str | None = None,
                request: Request = None):
    auth.require(request, "read")
    return {"shorts": shorts.list(status=status, q=q)}


@app.get("/api/v1/shorts/{short_id}")
def get_short(short_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        return shorts.get(short_id)
    except KeyError:
        raise HTTPException(404, "short not found")


@app.patch("/api/v1/shorts/{short_id}/script")
def update_short_script(short_id: str, body: ShortScriptUpdate, request: Request = None):
    auth.require(request, "ingest")
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    if not patch:
        raise HTTPException(422, "Không có trường nào để cập nhật.")
    try:
        return shorts.update_script(short_id, patch)
    except KeyError:
        raise HTTPException(404, "short not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/v1/shorts/{short_id}/produce")
def produce_short(short_id: str, request: Request = None):
    auth.require(request, "ingest")
    try:
        return shorts.produce(short_id)  # sync def → FastAPI chạy threadpool sẵn
    except KeyError:
        raise HTTPException(404, "short not found")
    except AdapterNotConfigured as e:
        raise HTTPException(503, f"Chưa cấu hình adapter cần thiết: {e}")
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception as e:  # noqa: BLE001 — provider/ffmpeg lỗi: trả lý do tiếng người
        raise HTTPException(502, f"Tổng hợp Short thất bại: {e}")


@app.delete("/api/v1/shorts/{short_id}")
def delete_short(short_id: str, request: Request = None):
    auth.require(request, "admin")
    try:
        return shorts.cancel(short_id)
    except KeyError:
        raise HTTPException(404, "short not found")
    except domain.TransitionError as e:
        raise HTTPException(409, str(e))


@app.api_route("/api/v1/shorts/{short_id}/audio", methods=["GET", "HEAD"])
def get_short_audio(short_id: str, download: bool = False, request: Request = None):
    auth.require(request, "read")
    try:
        p = shorts.audio_path(short_id)
    except KeyError:
        raise HTTPException(404, "short not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    return FileResponse(p, media_type=_AUDIO_MEDIA_TYPES.get(p.suffix.lower(), "audio/wav"),
                        filename=f"{short_id}_voice_vi{p.suffix.lower() or '.wav'}",
                        content_disposition_type="attachment" if download else "inline")


_AUDIO_MEDIA_TYPES = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
}


@app.post("/api/v1/shorts/{short_id}/audio")
async def ingest_short_audio(short_id: str, request: Request):
    """Owner nạp audio + danh sách shot (multipart: `file` + `shots` JSON).

    Audio owner thay cho TTS: scenes + timing do owner khai báo, `publish_job`
    sau đó chỉ chuyển queued mà không gọi TTS.
    """
    auth.require(request, "ingest")
    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise HTTPException(422, "multipart form must include 'file'")
    raw_shots = form.get("shots")
    if raw_shots is None or not str(raw_shots).strip():
        raise HTTPException(422, "multipart form must include 'shots' (JSON list)")
    try:
        decoded = json.loads(str(raw_shots))
        if isinstance(decoded, list):
            decoded = {"shots": decoded}
        parsed = ShortAudioIngest.model_validate(decoded)
    except (json.JSONDecodeError, ValueError) as e:
        raise HTTPException(422, f"shots không hợp lệ: {e}")
    raw_bytes = await upload.read()
    filename = getattr(upload, "filename", None) or "audio.mp3"
    try:
        res = await run_in_threadpool(
            shorts.ingest_audio,
            short_id,
            raw_bytes=raw_bytes,
            filename=filename,
            shots=[s.model_dump() for s in parsed.shots],
        )
    except KeyError:
        raise HTTPException(404, "short not found")
    except ValueError as e:
        raise HTTPException(422, str(e))
    return res


@app.delete("/api/v1/shorts/{short_id}/audio")
def clear_short_audio(short_id: str, request: Request = None):
    """Bỏ audio owner, quay lại luồng TTS (sửa kịch bản hoặc nạp audio khác)."""
    auth.require(request, "ingest")
    try:
        return shorts.clear_audio(short_id)
    except KeyError:
        raise HTTPException(404, "short not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.put("/api/v1/shorts/{short_id}/scene-prompts")
def set_short_scene_prompts(short_id: str, body: ShortScenePrompts,
                            request: Request = None):
    """Ghi prompt visual viết tay cho từng shot (đè prompt tự sinh).

    Dùng khi cần gen đúng một hướng hình ảnh cụ thể (reference video, style riêng).
    Agent fetch lại `/job` là thấy prompt mới; timing audio không đổi.
    """
    auth.require(request, "ingest")
    try:
        return shorts.set_scene_prompts(
            short_id, {p.seq: p.prompt for p in body.prompts})
    except KeyError:
        raise HTTPException(404, "short not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/v1/shorts/from-script")
def create_short_from_script(body: ShortFromScript, request: Request = None):
    """Tạo short từ kịch bản owner đã viết sẵn (không gọi LLM).

    Dùng khi đã có script (markdown/txt): hệ thống chỉ TTS + dựng timeline.
    Sau đó gọi `POST /shorts/{id}/publish-job` để agent nhận job.
    """
    auth.require(request, "ingest")
    try:
        res = shorts.create_from_script(
            hook=body.hook, beats=body.beats, closing=body.closing,
            title=body.title, mode=body.mode, lang=body.lang,
            description=body.description, source_note=body.source_note,
            search_keywords_en=body.search_keywords_en,
        )
    except ValueError as e:
        raise HTTPException(422, str(e))
    return JSONResponse(res, status_code=201)


@app.post("/api/v1/shorts/audio")
async def create_short_from_audio(request: Request):
    """Tạo short mới từ audio + shot list của owner (không gọi LLM).

    multipart: `file` (audio), `shots` (JSON list {text,start_sec,end_sec}),
    `title`, `mode`, `lang`. Trả 201 kèm short đã hydrate (status `scripted`,
    `audio_source='owner'`) — gọi `publish-job` để agent nhận ngay.
    """
    auth.require(request, "ingest")
    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise HTTPException(422, "multipart form must include 'file'")
    raw_shots = form.get("shots")
    if raw_shots is None or not str(raw_shots).strip():
        raise HTTPException(422, "multipart form must include 'shots' (JSON list)")
    try:
        decoded = json.loads(str(raw_shots))
        if isinstance(decoded, list):
            decoded = {"shots": decoded}
        parsed = ShortAudioIngest.model_validate(decoded)
    except (json.JSONDecodeError, ValueError) as e:
        raise HTTPException(422, f"shots không hợp lệ: {e}")
    raw_bytes = await upload.read()
    try:
        res = await run_in_threadpool(
            shorts.create_from_audio,
            raw_bytes=raw_bytes,
            filename=getattr(upload, "filename", None) or "audio.mp3",
            shots=[s.model_dump() for s in parsed.shots],
            title=str(form.get("title") or "").strip(),
            mode=str(form.get("mode") or "cinematic").strip() or "cinematic",
            lang=str(form.get("lang") or "vi").strip() or "vi",
        )
    except ValueError as e:
        raise HTTPException(422, str(e))
    return JSONResponse(res, status_code=201)


@app.post("/api/v1/shorts/upload")
async def upload_new_short_video(request: Request):
    """Tạo Short mới trực tiếp từ file MP4 thành phẩm (không cần AI tạo kịch bản)."""
    auth.require(request, "ingest")
    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise HTTPException(422, "multipart form must include 'file'")
    raw_bytes = await upload.read()
    title = str(form.get("title") or "").strip()
    mode = str(form.get("mode") or "news").strip() or "news"
    lang = str(form.get("lang") or "vi").strip() or "vi"
    source_note = str(form.get("source_note") or "").strip()
    description = str(form.get("description") or "").strip()
    filename = getattr(upload, "filename", None) or "short.mp4"
    try:
        res = await run_in_threadpool(
            shorts.create_from_upload,
            title=title,
            mode=mode,
            lang=lang,
            raw_bytes=raw_bytes,
            filename=filename,
            source_note=source_note,
            description=description,
        )
    except ValueError as e:
        raise HTTPException(422, str(e))
    return JSONResponse(res, status_code=201)


@app.post("/api/v1/shorts/{short_id}/video")
async def upload_short_video(short_id: str, request: Request):
    """Upload hoặc thay thế file MP4 thành phẩm cho một Short đã tồn tại."""
    auth.require(request, "ingest")
    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise HTTPException(422, "multipart form must include 'file'")
    raw_bytes = await upload.read()
    filename = getattr(upload, "filename", None) or "short.mp4"
    try:
        res = await run_in_threadpool(
            shorts.upload_final_video,
            short_id,
            raw_bytes=raw_bytes,
            filename=filename,
        )
    except KeyError:
        raise HTTPException(404, "short not found")
    except ValueError as e:
        raise HTTPException(422, str(e))
    return res


@app.api_route("/api/v1/shorts/{short_id}/video", methods=["GET", "HEAD"])
def get_short_video(short_id: str, download: bool = False, request: Request = None):
    auth.require(request, "read")
    try:
        p = shorts.video_path(short_id)
    except KeyError:
        raise HTTPException(404, "short not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    return FileResponse(p, media_type="video/mp4",
                        filename=f"{short_id}_short_9x16.mp4",
                        content_disposition_type="attachment" if download else "inline")


@app.get("/api/v1/shorts/{short_id}/script")
def get_short_script(short_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        return shorts.get(short_id)
    except KeyError:
        raise HTTPException(404, "short not found")


@app.api_route("/api/v1/shorts/{short_id}/images/{seq}/file", methods=["GET", "HEAD"])
def get_short_scene_image(short_id: str, seq: int, request: Request = None):
    auth.require(request, "read")
    try:
        p = shorts.scene_image_path(short_id, int(seq))
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    media = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
    return FileResponse(p, media_type=media)


@app.api_route("/api/v1/shorts/{short_id}/subtitles.ass", methods=["GET", "HEAD"])
def get_short_ass(short_id: str, download: bool = False, request: Request = None):
    auth.require(request, "read")
    try:
        p = shorts.ass_path(short_id)
    except KeyError:
        raise HTTPException(404, "short not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    return FileResponse(p, media_type="text/plain; charset=utf-8",
                        filename=f"{short_id}_karaoke.ass",
                        content_disposition_type="attachment" if download else "inline")


@app.api_route("/api/v1/shorts/{short_id}/subtitles.srt", methods=["GET", "HEAD"])
def get_short_srt(short_id: str, download: bool = False, request: Request = None):
    auth.require(request, "read")
    try:
        p = shorts.srt_path(short_id)
    except KeyError:
        raise HTTPException(404, "short not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    return FileResponse(p, media_type="text/plain; charset=utf-8",
                        filename=f"{short_id}_subs.srt",
                        content_disposition_type="attachment" if download else "inline")


@app.api_route("/api/v1/shorts/{short_id}/publish.md", methods=["GET", "HEAD"])
def get_short_publish(short_id: str, download: bool = False, request: Request = None):
    auth.require(request, "read")
    try:
        p = shorts.publish_path(short_id)
    except KeyError:
        raise HTTPException(404, "short not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    return FileResponse(p, media_type="text/markdown; charset=utf-8",
                        filename=f"{short_id}_publish.md",
                        content_disposition_type="attachment" if download else "inline")


# -- G.13: Job queue cho agent video ngoài (short EN) ---------------------------

@app.get("/api/v1/short-jobs")
def list_short_jobs(status: str | None = None, limit: int = 50, request: Request = None):
    """Agent poll job: chỉ trả short EN ở queued/rendering (hoặc status chỉ định)."""
    auth.require(request, "read")
    if status and status not in {"queued", "rendering"}:
        raise HTTPException(422, "status chỉ nhận: queued | rendering")
    rows = shorts.list(status=status, q=None)
    jobs = [r for r in rows if (r.get("lang") or "vi") == "en"
            and r["status"] in {"queued", "rendering"}]
    return {"jobs": jobs[:max(1, min(int(limit), 200))]}


@app.post("/api/v1/shorts/{short_id}/publish-job")
def publish_short_job(short_id: str, request: Request = None):
    auth.require(request, "ingest")
    try:
        return shorts.publish_job(short_id)
    except KeyError:
        raise HTTPException(404, "short not found")
    except ValueError as e:
        raise HTTPException(422, str(e))
    except domain.TransitionError as e:
        raise HTTPException(409, str(e))


@app.get("/api/v1/shorts/{short_id}/job")
def get_short_job(short_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        return shorts.get_job(short_id)
    except KeyError:
        raise HTTPException(404, "short not found")


@app.api_route("/api/v1/shorts/{short_id}/job/audio", methods=["GET", "HEAD"])
def get_short_job_audio(short_id: str, download: bool = False, request: Request = None):
    auth.require(request, "read")
    try:
        p = shorts.audio_path(short_id)
    except KeyError:
        raise HTTPException(404, "short not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    return FileResponse(p, media_type="audio/wav",
                        filename=f"{short_id}_voice_en.wav",
                        content_disposition_type="attachment" if download else "inline")


@app.post("/api/v1/shorts/{short_id}/clips")
async def submit_short_clip(short_id: str, request: Request):
    """Agent submit clip: multipart `file` hoặc JSON `file_path`/`file_url`.

    `covered_scene_indexes` (tùy chọn): 1 clip gộp nhiều scene.
    """
    auth.require(request, "ingest")
    ctype = (request.headers.get("content-type") or "").lower()
    try:
        if "multipart/form-data" in ctype:
            form = await request.form()
            upload = form.get("file")
            if upload is None or not hasattr(upload, "read"):
                raise HTTPException(422, "multipart form must include 'file'")
            raw_bytes = await upload.read()
            seq_raw = form.get("seq_num")
            seq_num = int(seq_raw) if seq_raw not in (None, "") else None
            cov_raw = form.get("covered_scene_indexes")
            covered: list[int] | None = None
            if cov_raw:
                cov_str = str(cov_raw).strip()
                if cov_str.startswith("["):
                    covered = [int(x) for x in json.loads(cov_str)]
                else:
                    covered = [int(x.strip()) for x in cov_str.split(",") if x.strip()]
            note = str(form.get("note") or "") or None
            res = await run_in_threadpool(
                shorts.submit_clip, short_id, seq_num=seq_num,
                raw_bytes=raw_bytes,
                filename=getattr(upload, "filename", "clip.mp4"),
                covered_scene_indexes=covered, note=note)
        else:
            payload = await request.json()
            body = ShortClipSubmitJson(**payload)
            res = await run_in_threadpool(
                shorts.submit_clip, short_id, seq_num=body.seq_num,
                file_path=Path(body.file_path) if body.file_path else None,
                file_url=body.file_url,
                covered_scene_indexes=body.covered_scene_indexes, note=body.note)
    except KeyError:
        raise HTTPException(404, "short not found")
    except ValueError as e:
        raise HTTPException(422, str(e))
    return await run_in_threadpool(_idempotent, request, res, 201)


@app.api_route("/api/v1/shorts/{short_id}/clips/{seq_num}/file", methods=["GET", "HEAD"])
def get_short_clip_file(short_id: str, seq_num: int, download: bool = False,
                        request: Request = None):
    auth.require(request, "read")
    try:
        p = shorts.clip_file_path(short_id, int(seq_num))
    except KeyError:
        raise HTTPException(404, f"clip #{seq_num} not found")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    return FileResponse(p, media_type="video/mp4",
                        filename=f"seq_{seq_num:04d}.mp4",
                        content_disposition_type="attachment" if download else "inline")


@app.delete("/api/v1/shorts/{short_id}/clips/{seq_num}")
def delete_short_clip(short_id: str, seq_num: int, request: Request = None):
    auth.require(request, "ingest")
    try:
        shorts.delete_clip(short_id, int(seq_num))
    except KeyError:
        raise HTTPException(404, f"clip #{seq_num} not found")
    return {"deleted": True, "seq_num": seq_num}


@app.post("/api/v1/shorts/{short_id}/assemble")
def assemble_short_job(short_id: str, request: Request = None):
    auth.require(request, "ingest")
    try:
        return shorts.assemble_job(short_id)
    except KeyError:
        raise HTTPException(404, "short not found")
    except ShortfallError as e:
        raise HTTPException(409, {"detail": str(e), "progress": e.progress,
                                  "code": "video_duration_shortfall"})
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception as e:  # noqa: BLE001 — ffmpeg/provider lỗi tiếng người
        raise HTTPException(502, f"Assemble Short job thất bại: {e}")


@app.api_route("/api/v1/short-agent-guide", methods=["GET", "HEAD"])
def short_agent_guide(request: Request = None):
    auth.require(request, "read")
    guide = REPO_ROOT / "AGENT_SHORT_GUIDE.md"
    if not guide.exists():
        raise HTTPException(404, "AGENT_SHORT_GUIDE.md chưa có trong repo")
    return FileResponse(guide, media_type="text/markdown; charset=utf-8")


# -- Hộp tin nóng (Phụ lục G.10) ------------------------------------------------

@app.post("/api/v1/news/sync")
def news_sync(request: Request = None):
    """Trigger 1 kỳ sync ngay (fetch RSS → lưu → push Telegram)."""
    auth.require(request, "ingest")
    return news_run_once(store)  # sync def → FastAPI chạy threadpool sẵn


@app.get("/api/v1/news")
def news_list(status: str | None = None, lang: str | None = None, limit: int = 50,
              request: Request = None):
    auth.require(request, "read")
    if status and status not in {"new", "used", "dismissed"}:
        raise HTTPException(422, "status chỉ nhận: new | used | dismissed")
    if lang and lang not in {"vi", "en"}:
        raise HTTPException(422, "lang chỉ nhận: vi | en")
    return {"news": list_news(store, status=status, limit=limit, lang=lang)}


@app.post("/api/v1/news/{news_id}/dismiss")
def news_dismiss(news_id: str, request: Request = None):
    auth.require(request, "ingest")
    row = dismiss_news(store, news_id)
    if not row:
        raise HTTPException(404, "news item not found")
    return row


@app.post("/api/v1/news/{news_id}/push")
def news_push_selected(news_id: str, request: Request = None):
    """Gửi ĐÚNG tin user chọn qua Telegram (G.11 — không tự push hàng loạt)."""
    auth.require(request, "ingest")
    try:
        return push_selected_news(store, news_id)
    except KeyError:
        raise HTTPException(404, "news item not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/v1/shorts/daily-digest/status")
def daily_digest_status(request: Request = None):
    """Trạng thái lịch chạy Daily Digest EN (@StickSto · 06:30 America/New_York)."""
    auth.require(request, "read")
    return get_digest_status(store)


@app.post("/api/v1/shorts/daily-digest/run")
def daily_digest_run(send_telegram: bool = True, sync_first: bool = True,
                     request: Request = None):
    """Chạy ngay 1 bản Daily World Brief EN (12-15 tin → Render MP4 → gửi Telegram)."""
    auth.require(request, "ingest")
    try:
        return run_daily_digest(
            store, shorts,
            sync_first=sync_first,
            send_telegram=send_telegram,
            force=True,
            actor="api",
            youtube_svc=youtube,
        )
    except AdapterNotConfigured as e:
        raise HTTPException(503, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


# -- Daily Brief submission flow (16:00 VN đòi nội dung → submit → chốt → đăng) --


@app.post("/api/v1/digest/submit")
def digest_submit(body: DigestSubmitBody, request: Request = None):
    """Owner nộp list tin đã chốt (kèm link bài/ảnh/thumbnail) → thu thập media → render → Telegram chờ /approve."""
    auth.require(request, "ingest")
    try:
        return submit_digest_stories(
            store, shorts,
            [s.model_dump() for s in body.stories],
            date_key=body.date,
            force=body.force,
            actor="api",
            build_async=True,
            youtube_svc=youtube,
        )
    except PermissionError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/v1/digest/submissions")
def digest_submissions_list(date: str = "", request: Request = None):
    auth.require(request, "read")
    if date:
        sub = get_digest_submission(store, date)
        return {"submission": sub}
    rows = store.query("SELECT * FROM digest_submissions ORDER BY date DESC LIMIT 30")
    return {"submissions": [dict(r) for r in rows]}


@app.get("/api/v1/digest/today")
def digest_today(request: Request = None):
    auth.require(request, "read")
    return get_digest_status_today(store)


@app.post("/api/v1/digest/{submission_id}/approve")
def digest_approve(submission_id: str, request: Request = None):
    """Chốt đăng YouTube (privacy theo news_config submission_flow.approve). Idempotent."""
    auth.require(request, "admin")
    sub = store.query_one("SELECT * FROM digest_submissions WHERE id=?", (submission_id,))
    if not sub:
        raise HTTPException(404, f"Submission không tồn tại: {submission_id}")
    try:
        return approve_digest(store, youtube, str(sub["short_id"] or ""), actor="api")
    except PermissionError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/v1/digest/{submission_id}/reject")
def digest_reject(submission_id: str, request: Request = None, reason: str = ""):
    auth.require(request, "admin")
    sub = store.query_one("SELECT * FROM digest_submissions WHERE id=?", (submission_id,))
    if not sub:
        raise HTTPException(404, f"Submission không tồn tại: {submission_id}")
    try:
        return reject_digest(store, str(sub["short_id"] or ""), reason, actor="api")
    except PermissionError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


# -- Bảng chat chung cho agent (thread 1-1, tối đa 2 participants) --------------


def _chat_identity(request: Request) -> tuple[str, bool]:
    """(sender, is_owner) — sender = key-name; is_owner CHỈ khi key tên 'owner'
    (bearer 'owner' từ entry 'owner:admin') hoặc session PIN — đúng mô hình
    'key của tôi là key owner riêng' của owner. Key admin khác = participant thường."""
    identity, scope = auth.identity_for(request)
    return identity, identity == "owner"


@app.post("/api/v1/chat/threads")
def chat_create_thread(body: dict, request: Request = None):
    """Agent/owner tạo thread 1-1 (slot cho agent thứ 2 để trống, tự claim)."""
    scope = auth.require(request, "ingest")
    sender, _ = _chat_identity(request)
    try:
        return chat.create_thread(sender, str(body.get("title") or ""),
                                  item_id=body.get("item_id") or None,
                                  actor_scope=scope)
    except ChatError as e:
        raise HTTPException(e.status_code, e.message)


@app.get("/api/v1/chat/threads")
def chat_list_threads(limit: int = 50, request: Request = None):
    """Metadata threads — public cho mọi key (agent mới tìm được agent cũ để claim)."""
    auth.require(request, "read")
    return {"threads": chat.list_threads(limit)}


@app.get("/api/v1/chat/threads/{thread_id}")
def chat_get_thread(thread_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        return chat.get_thread(thread_id)
    except ChatError as e:
        raise HTTPException(e.status_code, e.message)


@app.post("/api/v1/chat/threads/{thread_id}/messages")
def chat_post_message(thread_id: str, body: dict, request: Request = None):
    """Gửi tin — sender phải là participant (slot trống thì tự claim bằng CAS)."""
    auth.require(request, "ingest")
    sender, is_owner = _chat_identity(request)
    try:
        return chat.post_message(thread_id, sender, str(body.get("body") or ""),
                                 is_owner=is_owner)
    except ChatError as e:
        raise HTTPException(e.status_code, e.message)


@app.get("/api/v1/chat/threads/{thread_id}/messages")
def chat_get_messages(thread_id: str, request: Request = None, since_id: int = 0,
                      limit: int = 100):
    """Đọc tin mới theo cursor `since_id` — participants + owner + admin (moderator read)."""
    identity, scope = auth.identity_for(request)
    is_owner = identity == "owner" or scope == "admin"
    try:
        return chat.get_messages(thread_id, identity, since_id=since_id, limit=limit,
                                 is_owner=is_owner)
    except ChatError as e:
        raise HTTPException(e.status_code, e.message)


@app.delete("/api/v1/chat/threads/{thread_id}")
def chat_close_thread(thread_id: str, request: Request = None):
    auth.require(request, "admin")
    try:
        return chat.close_thread(thread_id)
    except ChatError as e:
        raise HTTPException(e.status_code, e.message)


# -- Authoring flow: brief -> script duel (2026-11-23) -------------------------

class ApiError(HTTPException):
    """HTTPException có `code` máy đọc được.

    Agent cần phân biệt 409 `duplicate_content` (đừng thử lại) với 409
    `version_conflict` (thử lại với parent mới). Body vẫn giữ `detail` là string
    để client cũ không vỡ; `code` là field thêm.
    """

    def __init__(self, status_code: int, message: str, code: str) -> None:
        super().__init__(status_code, message)
        self.code = code


@app.exception_handler(ApiError)
async def _api_error_handler(request: Request, exc: ApiError):
    return JSONResponse({"detail": exc.detail, "code": exc.code},
                        status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def _validation_error_handler(request: Request, exc: RequestValidationError):
    """422 phải có `code` — contract hứa mọi lỗi đều branch được bằng code."""
    return JSONResponse({
        "detail": "Request không hợp lệ (schema).",
        "code": "validation_error",
        "errors": jsonable_encoder(exc.errors()),
    }, status_code=422)


@app.exception_handler(sqlite3.OperationalError)
async def _sqlite_error_handler(request: Request, exc: sqlite3.OperationalError):
    """Lock timeout không được thành 500 — agent cần biết là 'thử lại sau'."""
    msg = str(exc).lower()
    busy = "locked" in msg or "busy" in msg
    return JSONResponse(
        {"detail": "Database đang bận — thử lại sau vài giây." if busy
                   else "Lỗi truy cập database.",
         "code": "database_busy" if busy else "database_error"},
        status_code=503 if busy else 500)


def _fail(exc: Exception) -> None:
    """Bọc BriefError/ScriptDuelError thành response có `code`."""
    raise ApiError(getattr(exc, "status_code", 400), str(getattr(exc, "message", exc)),
                   getattr(exc, "code", "error"))


def _require_owner(request: Request) -> str:
    auth.require(request, "admin")
    identity, _ = auth.identity_for(request)
    if identity != "owner":
        raise ApiError(403, "Chỉ owner được thực hiện thao tác này.", "owner_only")
    return identity


def _sync_agreement(brief_id: str, reason: str) -> None:
    """Side-effect webhook sau mutation: không bao giờ được làm hỏng response.

    `AgreementNotifier.sync` đã tự bọc try/except; bọc thêm ở đây vì `duel.agreement`
    cũng có thể ném (brief vừa bị xoá/huỷ giữa 2 bước).
    """
    try:
        agreement_notifier.sync(brief_id, duel.agreement(brief_id), reason)
    except Exception as exc:  # noqa: BLE001
        logger.warning("agreement sync thất bại (%s, %s): %s", brief_id, reason, exc)


@app.post("/api/v1/briefs")
def create_brief(body: BriefCreate, request: Request = None):
    """Tạo brief (Phase 0). Brief phải approved trước khi nộp script proposal."""
    auth.require(request, "ingest")
    identity, _ = auth.identity_for(request)
    if body.approval_mode == "calendar" and not body.sensitive and identity != "owner":
        raise ApiError(403, "Chỉ owner được tạo brief calendar (tự duyệt).",
                       "calendar_owner_only")
    if (body.critic or "").strip() and identity != "owner":
        raise ApiError(
            403, "Chỉ owner được chỉ định critic — bỏ qua field này, owner sẽ gọi "
                 "POST /briefs/{id}/critic sau khi brief được tạo.",
            "critic_owner_only")
    payload = body.model_dump()

    def run() -> dict:
        try:
            brief = briefs.create(
                title=body.title, created_by=identity, angle=body.angle,
                target_duration_sec=body.target_duration_sec, language=body.language,
                style_lock_version=body.style_lock_version,
                source_links=body.source_links, deadline_at=body.deadline_at,
                budget=body.budget, approval_mode=body.approval_mode,
                sensitive=body.sensitive, objection_window_sec=body.objection_window_sec,
                critic=body.critic)
        except BriefError as e:
            _fail(e)
        _sync_agreement(brief["id"], "brief.created")
        return brief

    return _idempotent_call(request, payload, run, 201)


@app.get("/api/v1/briefs")
def list_briefs(status: str | None = None, limit: int = 50, request: Request = None):
    auth.require(request, "read")
    return {"briefs": briefs.list(status=status, limit=limit)}


@app.get("/api/v1/briefs/{brief_id}")
def get_brief(brief_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        return briefs.get(brief_id)
    except BriefError as e:
        _fail(e)


@app.post("/api/v1/briefs/{brief_id}/approve")
def approve_brief(brief_id: str, request: Request = None):
    actor = _require_owner(request)
    try:
        brief = briefs.approve(brief_id, approved_by=actor)
    except BriefError as e:
        _fail(e)
    _sync_agreement(brief_id, "brief.approved")
    return brief


@app.post("/api/v1/briefs/{brief_id}/cancel")
def cancel_brief(brief_id: str, request: Request = None):
    actor = _require_owner(request)
    try:
        brief = briefs.cancel(brief_id, actor=actor)
    except BriefError as e:
        _fail(e)
    _sync_agreement(brief_id, "brief.cancelled")
    return brief


@app.post("/api/v1/briefs/{brief_id}/critic")
def set_brief_critic(brief_id: str, body: BriefCriticSet, request: Request = None):
    """Owner chỉ định critic trước chữ ký đầu tiên (chưa có registry)."""
    actor = _require_owner(request)
    try:
        brief = briefs.set_critic(brief_id, critic=body.critic, actor=actor)
    except BriefError as e:
        _fail(e)
    _sync_agreement(brief_id, "brief.critic_assigned")
    return brief


@app.post("/api/v1/briefs/{brief_id}/decisions")
def decide_brief_script(brief_id: str, body: BriefDecisionCreate,
                        request: Request = None):
    """Owner phá bế tắc: force_agree đúng hash hiện tại, hoặc reject kèm lý do."""
    actor = _require_owner(request)
    try:
        proposal = duel.decide(brief_id, decided_by=actor, decision=body.decision,
                               proposal_id=body.proposal_id, reason=body.reason)
    except (ScriptDuelError, BriefError) as e:
        _fail(e)
    _sync_agreement(brief_id, "brief.decision")
    return proposal


@app.post("/api/v1/script-proposals")
def create_script_proposal(body: ScriptProposalCreate, request: Request = None):
    """Author nộp một version kịch bản; validator máy chạy ngay trong request."""
    auth.require(request, "ingest")
    identity, _ = auth.identity_for(request)
    payload = body.model_dump()

    def run() -> dict:
        try:
            proposal = duel.create_proposal(
                brief_id=body.brief_id, author=identity,
                shots=[s.model_dump() for s in body.shots],
                script_text=body.script_text, parent_id=body.parent_id)
        except (ScriptDuelError, BriefError) as e:
            _fail(e)
        _sync_agreement(body.brief_id, "proposal.created")
        return proposal

    return _idempotent_call(request, payload, run, 201)


@app.get("/api/v1/briefs/{brief_id}/proposals")
def list_script_proposals(brief_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        return {"proposals": duel.list_proposals(brief_id)}
    except BriefError as e:
        _fail(e)


@app.get("/api/v1/script-proposals/{proposal_id}")
def get_script_proposal(proposal_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        p = duel.get_proposal(proposal_id)
        p["findings"] = duel.list_findings(proposal_id)
        return p
    except ScriptDuelError as e:
        _fail(e)


@app.post("/api/v1/script-proposals/{proposal_id}/findings")
def add_script_finding(proposal_id: str, body: ScriptFindingCreate, request: Request = None):
    """Critic ghi finding có cấu trúc; blocking=1 chặn ký pass cho tới khi có version mới."""
    auth.require(request, "ingest")
    identity, _ = auth.identity_for(request)
    try:
        finding = duel.add_finding(
            proposal_id, reviewer=identity, category=body.category,
            severity=body.severity, evidence=body.evidence, blocking=body.blocking,
            is_owner=identity == "owner")
    except ScriptDuelError as e:
        _fail(e)
    # Response của finding không mang brief_id (giữ nguyên shape) — tra 1 lần.
    try:
        brief_id = duel.get_proposal(proposal_id)["brief_id"]
    except Exception as exc:  # noqa: BLE001
        logger.warning("finding: không tra được brief của %s: %s", proposal_id, exc)
        brief_id = None
    if brief_id:
        _sync_agreement(brief_id, "finding.created")
    return finding


@app.get("/api/v1/script-proposals/{proposal_id}/findings")
def list_script_findings(proposal_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        return {"findings": duel.list_findings(proposal_id)}
    except ScriptDuelError as e:
        _fail(e)


@app.post("/api/v1/script-proposals/{proposal_id}/sign")
def sign_script_proposal(proposal_id: str, body: ScriptSignatureCreate,
                         request: Request = None):
    """Author + critic ký cùng content_hash; đủ 2 chữ ký (có author) ⇒ agreed."""
    auth.require(request, "ingest")
    identity, _ = auth.identity_for(request)
    try:
        proposal = duel.sign(proposal_id, signer=identity, verdict=body.verdict,
                             note=body.note, is_owner=identity == "owner")
    except ScriptDuelError as e:
        _fail(e)
    _sync_agreement(proposal["brief_id"], "proposal.signed")
    return proposal


@app.get("/api/v1/briefs/{brief_id}/agreement")
def get_script_agreement(brief_id: str, request: Request = None):
    """Trạng thái chốt kịch bản + next_action cho agent (build_job khi agreed)."""
    auth.require(request, "read")
    try:
        return duel.agreement(brief_id)
    except BriefError as e:
        _fail(e)


# -- YouTube Channel OAuth & Publishing ----------------------------------------

def _yt_error_response(exc: YouTubeError) -> JSONResponse:
    payload: dict = {"error": exc.code, "message": exc.message, "detail": exc.message}
    if isinstance(exc, YouTubeConflictError) and exc.upload_id:
        payload["upload_id"] = exc.upload_id
    return JSONResponse(payload, status_code=exc.status_code)


@app.get("/api/v1/youtube/status")
def youtube_status(request: Request = None):
    auth.require(request, "read")
    return youtube.get_status()


@app.get("/api/v1/youtube/auth/start")
def youtube_auth_start(request: Request = None):
    auth.require(request, "read")
    try:
        return {"auth_url": youtube.make_auth_url()}
    except YouTubeError as exc:
        return _yt_error_response(exc)


@app.get("/api/v1/youtube/auth/callback")
def youtube_auth_callback(code: str = "", state: str = "", error: str = ""):
    import urllib.parse as _up
    if error:
        return RedirectResponse(f"/youtube#/youtube?yt=error&reason={_up.quote(error)}", status_code=302)
    if not code or not state:
        return RedirectResponse("/youtube#/youtube?yt=error&reason=missing_code_or_state", status_code=302)
    try:
        youtube.handle_callback(code, state)
        return RedirectResponse("/youtube#/youtube?yt=connected", status_code=302)
    except YouTubeError as exc:
        return RedirectResponse(f"/youtube#/youtube?yt=error&reason={_up.quote(exc.message)}", status_code=302)


@app.get("/api/v1/youtube/channel")
def youtube_get_channel(request: Request = None):
    auth.require(request, "read")
    try:
        return youtube.get_channel()
    except YouTubeError as exc:
        return _yt_error_response(exc)


@app.delete("/api/v1/youtube/channel")
def youtube_disconnect_channel(request: Request = None):
    auth.require(request, "admin")
    try:
        return youtube.disconnect_channel()
    except YouTubeError as exc:
        return _yt_error_response(exc)


@app.get("/api/v1/youtube/videos")
def youtube_list_videos(limit: int = 25, request: Request = None):
    auth.require(request, "read")
    try:
        return youtube.list_videos(limit=limit)
    except YouTubeError as exc:
        return _yt_error_response(exc)


@app.patch("/api/v1/youtube/videos/{video_id}")
def youtube_patch_video(video_id: str, body: YouTubeVideoPatchRequest, request: Request = None):
    auth.require(request, "admin")
    try:
        return youtube.patch_video(
            video_id,
            title=body.title,
            description=body.description,
            tags=body.tags,
            privacy_status=body.privacy_status,
        )
    except YouTubeError as exc:
        return _yt_error_response(exc)


@app.post("/api/v1/youtube/videos/{video_id}/thumbnail")
async def youtube_set_video_thumbnail(video_id: str, request: Request):
    """Upload or replace custom thumbnail (JPEG/PNG <= 2MB) for an existing YouTube video or Short."""
    auth.require(request, "admin")
    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise HTTPException(422, "multipart form must include 'file'")
    raw_bytes = await upload.read()
    ctype = getattr(upload, "content_type", None)
    filename = getattr(upload, "filename", None)
    try:
        return await run_in_threadpool(
            youtube.set_video_thumbnail,
            video_id,
            raw_bytes,
            content_type=ctype,
            filename=filename,
        )
    except YouTubeError as exc:
        return _yt_error_response(exc)


def _run_yt_publish(publish_fn, target_id: str, body: YouTubePublishRequest) -> JSONResponse:
    try:
        res = publish_fn(
            target_id,
            title=body.title,
            description=body.description,
            tags=body.tags,
            privacy_status=body.privacy_status,
            publish_at=body.publish_at,
            upload_captions=body.upload_captions,
            category_id=body.category_id,
        )
        status = 200 if res.get("already_published") else 202
        return JSONResponse(res, status_code=status)
    except YouTubeError as exc:
        return _yt_error_response(exc)


@app.post("/api/v1/todos/{item_id}/youtube/publish")
def youtube_publish_todo(item_id: str, body: YouTubePublishRequest, request: Request = None):
    auth.require(request, "admin")
    return _run_yt_publish(youtube.publish_todo, item_id, body)


@app.post("/api/v1/shorts/{short_id}/youtube/publish")
def youtube_publish_short(short_id: str, body: YouTubePublishRequest, request: Request = None):
    auth.require(request, "admin")
    return _run_yt_publish(youtube.publish_short, short_id, body)


@app.get("/api/v1/youtube/uploads/{upload_id}")
def youtube_get_upload(upload_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        return youtube.get_upload(upload_id)
    except YouTubeError as exc:
        return _yt_error_response(exc)


@app.post("/api/v1/youtube/uploads/{upload_id}/retry")
def youtube_retry_upload(upload_id: str, request: Request = None):
    auth.require(request, "admin")
    try:
        return youtube.retry_upload(upload_id)
    except YouTubeError as exc:
        return _yt_error_response(exc)


@app.post("/api/v1/youtube/uploads/{upload_id}/cancel")
def youtube_cancel_upload(upload_id: str, request: Request = None):
    auth.require(request, "admin")
    try:
        return youtube.cancel_upload(upload_id)
    except YouTubeError as exc:
        return _yt_error_response(exc)


# -- Instagram Reels publishing (Instagram API with Instagram Login) -----------

def _ig_error_response(exc: InstagramError) -> JSONResponse:
    payload: dict = {"error": exc.code, "message": exc.message, "detail": exc.message}
    if isinstance(exc, InstagramConflictError) and exc.publish_id:
        payload["publish_id"] = exc.publish_id
    return JSONResponse(payload, status_code=exc.status_code)


@app.get("/api/v1/instagram/status")
def instagram_status(request: Request = None):
    auth.require(request, "read")
    return instagram.get_status()


@app.get("/api/v1/instagram/auth/start")
def instagram_auth_start(request: Request = None):
    auth.require(request, "read")
    try:
        return {"auth_url": instagram.make_auth_url()}
    except InstagramError as exc:
        return _ig_error_response(exc)


@app.get("/api/v1/instagram/auth/callback")
def instagram_auth_callback(code: str = "", state: str = "", error: str = ""):
    import urllib.parse as _up
    if error:
        return RedirectResponse(f"/publish#/publish?ig=error&reason={_up.quote(error)}", status_code=302)
    if not code or not state:
        return RedirectResponse("/publish#/publish?ig=error&reason=missing_code_or_state", status_code=302)
    try:
        instagram.handle_callback(code, state)
        return RedirectResponse("/publish#/publish?ig=connected", status_code=302)
    except InstagramError as exc:
        return RedirectResponse(f"/publish#/publish?ig=error&reason={_up.quote(exc.message)}", status_code=302)


@app.delete("/api/v1/instagram/account")
def instagram_disconnect_account(request: Request = None):
    auth.require(request, "admin")
    try:
        return instagram.disconnect_account()
    except InstagramError as exc:
        return _ig_error_response(exc)


@app.get("/api/v1/instagram/media/{item_id}")
def instagram_media_file(item_id: str, token: str = "", target_type: str = "todo"):
    """Signed URL công khai cho Instagram pull video (HMAC + expiry 24h)."""
    if not instagram.verify_signed_media_token(item_id, target_type, token):
        raise HTTPException(403, "Signed URL không hợp lệ hoặc đã hết hạn.")
    exists, video_path = instagram._resolve_video_path(target_type, item_id)  # noqa: SLF001 — endpoint nội bộ
    if not exists:
        raise HTTPException(404, "Không tìm thấy job/short.")
    if not video_path or not video_path.exists():
        raise HTTPException(404, "File video không tồn tại.")
    return FileResponse(video_path, media_type="video/mp4")


def _run_ig_publish(target_type: str, target_id: str, body: InstagramPublishRequest) -> JSONResponse:
    try:
        res = instagram.publish(
            target_type,
            target_id,
            caption=body.caption,
            affiliate_product_id=body.affiliate_product_id,
            publish_at=body.publish_at,
            share_to_feed=body.share_to_feed,
            is_ai_generated=body.is_ai_generated,
        )
        status = 200 if res.get("already_published") else 202
        return JSONResponse(res, status_code=status)
    except InstagramError as exc:
        return _ig_error_response(exc)


@app.post("/api/v1/todos/{item_id}/instagram/publish")
def instagram_publish_todo(item_id: str, body: InstagramPublishRequest, request: Request = None):
    auth.require(request, "admin")
    return _run_ig_publish("todo", item_id, body)


@app.post("/api/v1/shorts/{short_id}/instagram/publish")
def instagram_publish_short(short_id: str, body: InstagramPublishRequest, request: Request = None):
    auth.require(request, "admin")
    return _run_ig_publish("short", short_id, body)


@app.get("/api/v1/instagram/publishes")
def instagram_list_publishes(limit: int = 50, request: Request = None):
    auth.require(request, "read")
    return instagram.list_publishes(limit=limit)


@app.get("/api/v1/instagram/publishes/{publish_id}")
def instagram_get_publish(publish_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        return instagram.get_publish(publish_id)
    except InstagramError as exc:
        return _ig_error_response(exc)


@app.post("/api/v1/instagram/publishes/{publish_id}/retry")
def instagram_retry_publish(publish_id: str, request: Request = None):
    auth.require(request, "admin")
    try:
        return instagram.retry_publish(publish_id)
    except InstagramError as exc:
        return _ig_error_response(exc)


@app.post("/api/v1/instagram/publishes/{publish_id}/cancel")
def instagram_cancel_publish(publish_id: str, request: Request = None):
    auth.require(request, "admin")
    try:
        return instagram.cancel_publish(publish_id)
    except InstagramError as exc:
        return _ig_error_response(exc)


# -- Affiliate (deeplink + bio page + sync doanh thu) ---------------------------

def _aff_error_response(exc: AffiliateError) -> JSONResponse:
    return JSONResponse(
        {"error": exc.code, "message": exc.message, "detail": exc.message},
        status_code=exc.status_code,
    )


@app.get("/api/v1/affiliate/products")
def affiliate_list_products(request: Request = None):
    auth.require(request, "read")
    return {"products": affiliate.list_products()}


@app.post("/api/v1/affiliate/products")
def affiliate_create_product(body: AffiliateProductCreate, request: Request = None):
    auth.require(request, "admin")
    try:
        return affiliate.create_product(
            network=body.network,
            label=body.label,
            cb_promoter=body.cb_promoter,
            ebay_item_url=body.ebay_item_url,
            is_active=body.is_active,
        )
    except AffiliateError as exc:
        return _aff_error_response(exc)


@app.patch("/api/v1/affiliate/products/{product_id}")
def affiliate_patch_product(product_id: str, body: AffiliateProductPatch, request: Request = None):
    auth.require(request, "admin")
    try:
        return affiliate.update_product(
            product_id,
            label=body.label,
            cb_promoter=body.cb_promoter,
            ebay_item_url=body.ebay_item_url,
            is_active=body.is_active,
        )
    except AffiliateError as exc:
        return _aff_error_response(exc)


@app.delete("/api/v1/affiliate/products/{product_id}")
def affiliate_delete_product(product_id: str, request: Request = None):
    auth.require(request, "admin")
    try:
        return affiliate.delete_product(product_id)
    except AffiliateError as exc:
        return _aff_error_response(exc)


@app.get("/api/v1/affiliate/links")
def affiliate_list_links(item_id: str = "", limit: int = 100, request: Request = None):
    auth.require(request, "read")
    return {"links": affiliate.list_links(item_id=item_id or None, limit=limit)}


@app.post("/api/v1/affiliate/links")
def affiliate_attach_link(body: dict, request: Request = None):
    """Body: {item_id, product_id} — sinh deeplink + slug /b/{slug} cho job."""
    auth.require(request, "admin")
    item_id = (body or {}).get("item_id") or ""
    product_id = (body or {}).get("product_id") or ""
    if not item_id or not product_id:
        raise HTTPException(422, "Cần item_id và product_id")
    try:
        return affiliate.attach_product(item_id, product_id)
    except AffiliateError as exc:
        return _aff_error_response(exc)


@app.get("/api/v1/affiliate/conversions")
def affiliate_list_conversions(limit: int = 100, request: Request = None):
    auth.require(request, "read")
    return {"conversions": affiliate.list_conversions(limit=limit)}


@app.post("/api/v1/affiliate/sync")
def affiliate_sync_now(request: Request = None):
    """Bấm sync thủ công ngoài cron 6h."""
    auth.require(request, "admin")
    return {"results": affiliate.sync_all()}


@app.get("/api/v1/bio/pages/{handle}")
def bio_get_page(handle: str, request: Request = None):
    auth.require(request, "read")
    return affiliate.get_bio_page(handle)


@app.put("/api/v1/bio/pages/{handle}")
def bio_put_page(handle: str, body: BioPageUpdate, request: Request = None):
    auth.require(request, "admin")
    return affiliate.set_bio_page(handle, title=body.title, items=body.items)


# -- Public: bio page + slug redirect (cho bio TikTok/IG/YT) --------------------

@app.get("/b/{slug}")
def affiliate_redirect(slug: str, request: Request = None):
    try:
        info = affiliate.record_click(slug, referer=request.headers.get("referer", "") or "",
                                      user_agent=request.headers.get("user-agent", "") or "")
    except AffiliateError as exc:
        return HTMLResponse(
            f"<html><body style='font-family:sans-serif;text-align:center;padding:60px'>"
            f"<h2>Link không tồn tại</h2></body></html>",
            status_code=exc.status_code,
        )
    # 302, không 301: redirect vĩnh viễn bị browser cache thì click lặp lại
    # không hit server (undercount) và đổi deeplink trên slug cũ không có hiệu lực.
    # no-store vì một số proxy vẫn cache cả 302.
    return RedirectResponse(info["deeplink"], status_code=302,
                            headers={"Cache-Control": "no-store"})


@app.get("/bio/{handle}")
def bio_page(handle: str, request: Request = None):
    # Public page: mọi label/title/url do admin nhập nhưng render cho stranger —
    # escape toàn bộ để stored XSS không chạm tới người xem bio TikTok/IG.
    page = affiliate.get_bio_page(handle)
    items = affiliate.render_bio_items(handle)
    rows = "".join(
        f"<a href='{html.escape(it['url'], quote=True)}' "
        f"style='display:block;margin:10px auto;padding:14px 18px;max-width:420px;"
        f"border:1px solid #e5e5e5;border-radius:12px;text-decoration:none;color:#111;font-weight:600'>"
        f"{html.escape(it['label'])}</a>"
        for it in items
    ) or "<p style='color:#888'>Chưa có link nào.</p>"
    title = html.escape(page.get("title") or f"@{handle}")
    # FTC disclosure cố định — trang công khai cho TikTok/IG bio (bắt buộc, xem
    # plans/README.md quyết định owner 2026-11-21).
    disclosure = ("<p style='font-size:11px;color:#999;margin-top:18px'>"
                  "We may earn a commission from links on this page.</p>")
    return HTMLResponse(
        f"<html><head><meta charset='utf-8'><title>{title}</title>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'></head>"
        f"<body style='font-family:-apple-system,sans-serif;background:#fafafa;padding:24px;text-align:center'>"
        f"<h2 style='margin:18px 0'>{title}</h2>{rows}{disclosure}</body></html>"
    )


# -- BGM / Background Music Collection -----------------------------------------

def _parse_bool_flag(val: object, default: bool = False) -> bool:
    if val is None or val == "":
        return default
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in {"1", "true", "yes", "on"}


@app.post("/api/v1/bgm")
async def submit_bgm_track(request: Request):
    """Add a track into the BGM library (supports multipart/form-data & application/json)."""
    auth.require(request, "ingest")
    ctype = (request.headers.get("content-type") or "").lower()
    try:
        if "multipart/form-data" in ctype:
            form = await request.form()
            upload = form.get("file")
            if upload is None or not hasattr(upload, "read"):
                raise HTTPException(422, "multipart form must include 'file'")
            raw_bytes = await upload.read()
            title = str(form.get("title") or Path(getattr(upload, "filename", "track.mp3")).stem).strip()
            mood = str(form.get("mood") or "").strip()
            if not mood:
                raise HTTPException(422, "multipart form must include 'mood'")
            tags_raw = form.get("tags")
            tags: list[str] = []
            if tags_raw:
                ts = str(tags_raw).strip()
                tags = json.loads(ts) if ts.startswith("[") else [x.strip() for x in ts.split(",") if x.strip()]
            bpm_raw = form.get("bpm")
            lufs_raw = form.get("lufs")
            tp_raw = form.get("true_peak_dbtp")
            res = await run_in_threadpool(
                bgm_service.add_track,
                title=title,
                mood=mood,
                track_type=str(form.get("track_type") or "bgm"),
                beat_role=str(form.get("beat_role") or "") or None,
                genre=str(form.get("genre") or "") or None,
                bpm=int(bpm_raw) if bpm_raw not in (None, "") else None,
                energy=str(form.get("energy") or "") or None,
                tags=tags,
                artist=str(form.get("artist") or "") or None,
                license=str(form.get("license") or "") or None,
                source_url=str(form.get("source_url") or "") or None,
                note=str(form.get("note") or "") or None,
                lufs=float(lufs_raw) if lufs_raw not in (None, "") else None,
                true_peak_dbtp=float(tp_raw) if tp_raw not in (None, "") else None,
                overwrite=_parse_bool_flag(form.get("overwrite"), False),
                allow_custom_mood=_parse_bool_flag(form.get("allow_custom_mood"), False),
                file_bytes=raw_bytes,
                filename=getattr(upload, "filename", "track.mp3"),
            )
        else:
            payload = await request.json()
            body = BgmTrackSubmitJson(**payload)
            res = await run_in_threadpool(
                bgm_service.add_track,
                title=body.title,
                mood=body.mood,
                track_type=body.track_type,
                beat_role=body.beat_role,
                genre=body.genre,
                bpm=body.bpm,
                energy=body.energy,
                tags=body.tags,
                artist=body.artist,
                license=body.license,
                source_url=body.source_url,
                note=body.note,
                lufs=body.lufs,
                true_peak_dbtp=body.true_peak_dbtp,
                overwrite=body.overwrite,
                allow_custom_mood=body.allow_custom_mood,
                filename=body.filename,
                base64_data=body.base64_data,
                file_path=Path(body.file_path) if body.file_path else None,
                file_url=body.file_url,
            )
        return JSONResponse(res, status_code=201)
    except FileExistsError as exc:
        raise HTTPException(409, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.get("/api/v1/bgm")
def list_bgm_tracks(
    mood: str | None = None,
    track_type: str | None = None,
    beat_role: str | None = None,
    genre: str | None = None,
    q: str | None = None,
    request: Request = None,
):
    auth.require(request, "read")
    return bgm_service.list_tracks(mood=mood, track_type=track_type, beat_role=beat_role, genre=genre, q=q)


@app.get("/api/v1/bgm/{track_id}/file")
def get_bgm_track_file(track_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        p = bgm_service.get_track_file(track_id)
    except (KeyError, FileNotFoundError):
        raise HTTPException(404, "bgm track not found")
    return FileResponse(p, media_type="audio/mpeg", filename=p.name)


@app.delete("/api/v1/bgm/disk/{filename}")
def delete_disk_bgm_track(filename: str, request: Request = None):
    auth.require(request, "admin")
    try:
        return bgm_service.delete_disk_track(filename)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except FileNotFoundError:
        raise HTTPException(404, "bgm disk file not found")


@app.delete("/api/v1/bgm/{track_id}")
def delete_bgm_track(track_id: str, request: Request = None):
    auth.require(request, "admin")
    try:
        return bgm_service.delete_track(track_id)
    except KeyError:
        raise HTTPException(404, "bgm track not found")


# -- read_me Knowledge Base & Logs CRUD ----------------------------------------

@app.get("/api/v1/read-me")
def list_read_me_docs(prefix: str | None = None, q: str | None = None, request: Request = None):
    auth.require(request, "read")
    return readme_service.list_docs(prefix=prefix, q=q)


@app.get("/api/v1/read-me/{doc_path:path}")
def get_read_me_doc(doc_path: str, request: Request = None):
    auth.require(request, "read")
    try:
        return readme_service.get_doc(doc_path)
    except FileNotFoundError:
        raise HTTPException(404, "read_me doc not found")
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.post("/api/v1/read-me")
def create_read_me_doc(body: ReadMeCreateRequest, request: Request = None):
    auth.require(request, "ingest")
    try:
        res = readme_service.create_doc(body.path, body.content, overwrite=body.overwrite)
        return JSONResponse(res, status_code=201)
    except FileExistsError as exc:
        raise HTTPException(409, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.put("/api/v1/read-me/{doc_path:path}")
def put_read_me_doc(doc_path: str, body: ReadMePutRequest, request: Request = None):
    auth.require(request, "ingest")
    try:
        return readme_service.put_doc(doc_path, body.content)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.patch("/api/v1/read-me/{doc_path:path}")
def patch_read_me_doc(doc_path: str, body: ReadMePatchRequest, request: Request = None):
    auth.require(request, "ingest")
    try:
        return readme_service.patch_doc(
            doc_path,
            mode=body.mode,
            content=body.content,
            target_text=body.target_text,
            replacement=body.replacement,
        )
    except FileNotFoundError:
        raise HTTPException(404, "read_me doc not found")
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.delete("/api/v1/read-me/{doc_path:path}")
def delete_read_me_doc(doc_path: str, request: Request = None):
    auth.require(request, "admin")
    try:
        return readme_service.delete_doc(doc_path)
    except FileNotFoundError:
        raise HTTPException(404, "read_me doc not found")
    except ValueError as exc:
        raise HTTPException(422, str(exc))


# -- Knowledge Library API ----------------------------------------------------
# FS là source of truth; API này index repo docs read-only và cho ghi trong
# data/knowledge/ + read_me/ legacy. `/api/v1/read-me` phía trên vẫn giữ nguyên.

@app.get("/api/v1/knowledge/contract")
def knowledge_contract(format: str | None = None, request: Request = None):
    """Hợp đồng agent-facing — cùng mô hình với `/api/v1/agent-guide`.

    Agent chỉ cần một URL để có toàn bộ contract thay vì phải biết đọc 2 file
    read_me. File thiếu là lỗi vận hành: fail loud, không trả placeholder để
    agent chạy tiếp trên một bản cũ.
    """
    auth.require(request, "read")
    contract_path = Path(__file__).resolve().parents[2] / "KNOWLEDGE_AGENT_CONTRACT.md"
    if not contract_path.exists():
        raise HTTPException(status_code=404, detail="Knowledge contract file missing on server")
    content = contract_path.read_text(encoding="utf-8")

    accept = request.headers.get("accept", "") if request else ""
    fmt = (format or "").strip().lower()
    if (fmt in {"raw", "markdown", "md", "text"}
            or "text/markdown" in accept or "text/plain" in accept):
        from fastapi.responses import PlainTextResponse
        return PlainTextResponse(content, media_type="text/markdown")

    return {
        "title": "Knowledge Agent Contract",
        "version": "1.1",
        "raw_contract_url": "/api/v1/knowledge/contract?format=raw",
        "web_url": "/library",
        "production_base_url": "https://vidfac.gacdero.vn",
        "auth": {"header": "Authorization: Bearer <KEY>", "minimum_scope": "read"},
        "must_read_first": {
            "applies_to": "mọi agent nhận việc sản xuất (muse/agent video)",
            "rule": (
                "Đọc SOP vận hành + CONTRACT Muse trước khi nhận bất kỳ việc nào. "
                "Báo cáo đầu phiên phải khai dòng read_sop/read_contract kèm version đã đọc. "
                "Thiếu dòng đó = chưa đủ điều kiện nhận việc."
            ),
            "docs": [
                {"id": "knd_e3f339c0c410fb2f", "path": "ops/muse-sop.md", "role": "SOP vận hành"},
                {"id": "knd_bfc9a33b23606c28", "path": "read_me/08_muse_contract.md", "role": "CONTRACT Muse ↔ vidfac"},
                {"id": "knd_3dd4844803855d31", "path": "notes/00-start-here-lam-video-theo-chuan.md", "role": "mục lục sản xuất"},
            ],
            "report_line": "read_sop: ops/muse-sop.md@v2 · read_contract: 08_muse_contract.md@v4",
        },
        "workflow": [
            "GET /api/v1/knowledge/docs?q=... trước khi hỏi người",
            "read_only=true -> POST /docs/{id}/fork roi sua ban fork",
            "them log -> PATCH mode=append (khong can If-Match)",
            "doi noi dung -> GET lay ETag -> PUT/PATCH + If-Match",
            "412 -> doc lai, hop nhat, ghi lai (khong retry nguyen)",
            "xoa/publish/restore -> nho owner (API key khong du quyen)",
        ],
        "endpoints": [
            {"method": "GET", "path": "/api/v1/knowledge/contract", "scope": "read"},
            {"method": "GET", "path": "/api/v1/knowledge/sources", "scope": "read"},
            {"method": "GET", "path": "/api/v1/knowledge/docs", "scope": "read"},
            {"method": "GET", "path": "/api/v1/knowledge/stats", "scope": "read"},
            {"method": "GET", "path": "/api/v1/knowledge/docs/{id}", "scope": "read"},
            {"method": "GET", "path": "/api/v1/knowledge/docs/{id}/raw", "scope": "read"},
            {"method": "GET", "path": "/api/v1/knowledge/docs/{id}/versions", "scope": "read"},
            {"method": "POST", "path": "/api/v1/knowledge/docs", "scope": "ingest"},
            {"method": "POST", "path": "/api/v1/knowledge/docs/{id}/fork", "scope": "ingest"},
            {"method": "PUT", "path": "/api/v1/knowledge/docs/{id}", "scope": "ingest"},
            {"method": "PATCH", "path": "/api/v1/knowledge/docs/{id}", "scope": "ingest"},
            {"method": "DELETE", "path": "/api/v1/knowledge/docs/{id}", "scope": "owner"},
            {"method": "POST", "path": "/api/v1/knowledge/docs/{id}/restore", "scope": "owner"},
            {"method": "POST", "path": "/api/v1/knowledge/docs/{id}/versions/{n}/restore", "scope": "owner"},
            {"method": "POST", "path": "/api/v1/knowledge/docs/{id}/publish", "scope": "owner"},
            {"method": "POST", "path": "/api/v1/knowledge/sync", "scope": "admin"},
        ],
        "error_reflex": {
            "403 read_only": "POST /docs/{id}/fork",
            "403 owner_only": "stop and ask owner",
            "410 doc_trashed": "POST /docs/{id}/restore (owner only)",
            "412 hash_mismatch": "re-read, merge, write again — never blind retry",
            "422 secret_detected": "replace token with placeholder",
            "428 missing_if_match": "GET doc, copy ETag, retry with If-Match",
        },
        "full_guide": "read_me/09_knowledge_library.md",
        "endpoint_table": "read_me/02_api_contracts.md section 4b",
    }


@app.get("/api/v1/knowledge/sources")
def knowledge_sources(request: Request = None):
    auth.require(request, "read")
    try:
        return knowledge.sources()
    except KnowledgeError as exc:
        _fail(exc)


@app.get("/api/v1/knowledge/docs")
def knowledge_list_docs(q: str | None = None, source: str | None = None,
                        category: str | None = None, status: str | None = None,
                        tag: str | None = None, limit: int = 50,
                        offset: int = 0, request: Request = None):
    auth.require(request, "read")
    try:
        return knowledge.list_docs(q=q, source=source, category=category,
                                  status=status, tag=tag, limit=limit, offset=offset)
    except KnowledgeError as exc:
        _fail(exc)


@app.get("/api/v1/knowledge/stats")
def knowledge_stats(request: Request = None):
    auth.require(request, "read")
    try:
        return knowledge.stats()
    except KnowledgeError as exc:
        _fail(exc)


@app.get("/api/v1/knowledge/docs/{doc_id}/raw")
def knowledge_raw_doc(doc_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        content, title = knowledge.raw_doc(doc_id)
    except KnowledgeError as exc:
        _fail(exc)
    # Content-Disposition chỉ chứa ASCII. Title do ingest nhập có thể là tiếng Việt
    # (→ UnicodeEncodeError 500) hoặc chứa `"`/CRLF (→ inject filename/header).
    # sanitize cho phần ascii + RFC 5987 filename* cho tên thật.
    import re as _re
    from urllib.parse import quote as _quote
    raw_title = str(title or doc_id)
    # filename* giữ nguyên Unicode (RFC 5987); filename= là bản ASCII dự phòng.
    utf8_name = _re.sub(r"[\x00-\x1f/\\]+", "-", raw_title).strip("- ") or doc_id
    if not utf8_name.lower().endswith(".md"):
        utf8_name += ".md"
    utf8_name = utf8_name[-120:]
    ascii_name = _re.sub(r"[^A-Za-z0-9._-]+", "-", utf8_name).strip("-")
    ascii_name = (ascii_name or "document.md")[-120:]
    disposition = (
        f'attachment; filename="{ascii_name}"; '
        f"filename*=UTF-8''{_quote(utf8_name, safe='')}")
    return Response(content=content, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": disposition})


@app.get("/api/v1/knowledge/docs/{doc_id}/versions")
def knowledge_versions(doc_id: str, request: Request = None):
    auth.require(request, "read")
    try:
        return knowledge.versions(doc_id)
    except KnowledgeError as exc:
        _fail(exc)


@app.get("/api/v1/knowledge/docs/{doc_id}")
def knowledge_get_doc(doc_id: str, response: Response, request: Request = None):
    auth.require(request, "read")
    try:
        doc = knowledge.get_doc(doc_id)
    except KnowledgeError as exc:
        _fail(exc)
    response.headers["ETag"] = doc["etag"]
    return doc


@app.post("/api/v1/knowledge/docs")
def knowledge_create_doc(body: KnowledgeCreateRequest, request: Request = None):
    auth.require(request, "ingest")
    identity, _ = auth.identity_for(request)
    payload = body.model_dump()

    def run() -> dict:
        try:
            return knowledge.create_doc(
                source=body.source, path=body.path, content=body.content,
                actor=identity, title=body.title, category=body.category,
                tags=body.tags, source_refs=body.source_refs,
                overwrite=body.overwrite)
        except KnowledgeError as exc:
            _fail(exc)

    return _idempotent_call(request, payload, run, 201)


@app.post("/api/v1/knowledge/docs/{doc_id}/fork")
def knowledge_fork_doc(doc_id: str, body: KnowledgeForkRequest, request: Request = None):
    auth.require(request, "ingest")
    identity, _ = auth.identity_for(request)
    payload = {"doc_id": doc_id, **body.model_dump()}

    def run() -> dict:
        try:
            return knowledge.fork_doc(
                doc_id, identity, path=body.path, title=body.title,
                category=body.category, tags=body.tags)
        except KnowledgeError as exc:
            _fail(exc)

    return _idempotent_call(request, payload, run, 201)


@app.put("/api/v1/knowledge/docs/{doc_id}")
def knowledge_put_doc(doc_id: str, body: KnowledgeUpdateRequest,
                      response: Response, request: Request = None):
    auth.require(request, "ingest")
    identity, _ = auth.identity_for(request)
    try:
        doc = knowledge.update_doc(
            doc_id, body.content, identity, request.headers.get("If-Match"),
            title=body.title, category=body.category, tags=body.tags,
            note=body.note or "put")
    except KnowledgeError as exc:
        _fail(exc)
    response.headers["ETag"] = doc["etag"]
    return doc


@app.patch("/api/v1/knowledge/docs/{doc_id}")
def knowledge_patch_doc(doc_id: str, body: KnowledgePatchRequest,
                        response: Response, request: Request = None):
    auth.require(request, "ingest")
    identity, _ = auth.identity_for(request)
    try:
        doc = knowledge.patch_doc(
            doc_id, mode=body.mode, content=body.content, actor=identity,
            if_match=request.headers.get("If-Match"), target_text=body.target_text,
            replacement=body.replacement, note=body.note or "patch")
    except KnowledgeError as exc:
        _fail(exc)
    response.headers["ETag"] = doc["etag"]
    return doc


@app.delete("/api/v1/knowledge/docs/{doc_id}")
def knowledge_delete_doc(doc_id: str, request: Request = None):
    identity = _require_owner(request)
    try:
        return knowledge.delete_doc(doc_id, identity)
    except KnowledgeError as exc:
        _fail(exc)


@app.post("/api/v1/knowledge/docs/{doc_id}/restore")
def knowledge_restore_doc(doc_id: str, request: Request = None):
    identity = _require_owner(request)
    try:
        return knowledge.restore_doc(doc_id, identity)
    except KnowledgeError as exc:
        _fail(exc)


@app.post("/api/v1/knowledge/docs/{doc_id}/versions/{version_no}/restore")
def knowledge_restore_version(doc_id: str, version_no: int, request: Request = None):
    identity = _require_owner(request)
    try:
        return knowledge.restore_version(doc_id, version_no, identity)
    except KnowledgeError as exc:
        _fail(exc)


@app.post("/api/v1/knowledge/docs/{doc_id}/publish")
def knowledge_publish_doc(doc_id: str, body: KnowledgePublishRequest,
                          request: Request = None):
    identity = _require_owner(request)
    try:
        return knowledge.publish_doc(doc_id, identity, body.status)
    except KnowledgeError as exc:
        _fail(exc)


@app.post("/api/v1/knowledge/sync")
def knowledge_sync(body: KnowledgeSyncRequest | None = None, request: Request = None):
    auth.require(request, "admin")
    identity, _ = auth.identity_for(request)
    try:
        return knowledge.sync(prune_missing=body.prune_missing if body else True,
                              actor=identity, trigger="api")
    except KnowledgeError as exc:
        _fail(exc)

