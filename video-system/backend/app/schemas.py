"""Pydantic schemas for API boundary (Appendix D/E shapes live here too)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ItemCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    source: dict = Field(description="{type: youtube_url|upload|drive_url, url|file_ref}")
    target: dict = Field(description="{language, style_lock_version}")
    options: dict = Field(default_factory=dict)


class ShotImport(BaseModel):
    script_version: int = Field(ge=1)
    language: str | None = None
    text: str | None = None
    audio: dict = Field(description="{file_url|file_path, duration_sec (untrusted)}")
    shots: list[dict] = Field(min_length=1)


class BatchCreate(BaseModel):
    size: int = Field(default=4, ge=1, le=4)


class GateDecision(BaseModel):
    gate: str
    decision: str
    reason: str = ""
    version: int | None = None


class HoldRequest(BaseModel):
    reason: str
    detail: str | None = None


class WebhookRegister(BaseModel):
    url: str
    events: list[str] | None = None
    item_id: str | None = None
    secret: str | None = Field(default=None,
                               description="HMAC secret; omit to use VIDEO_WEBHOOK_SECRET")


class CharacterSheetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    role: str = Field(default="protagonist")
    reference_path: str = Field(description="path under VIDEO_DATA_DIR of the ref image")


class GenerateRequest(BaseModel):
    actor: str = "api"


class TodoFromScriptCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    script_text: str | None = Field(
        default=None,
        description="Full English script text to automatically segment into timed shots",
    )
    shots: list[dict] | None = Field(
        default=None,
        description="Optional structured list of shots [{index, narration, visual_prompt, shot_type, ...}]",
    )
    bgm_enabled: bool = Field(default=True, description="Mix a loudness-normalised background music bed under the voice (static level, no sidechain compression)")
    voice: str | None = Field(default=None, description="Edge-TTS English voice name")
    collect_references: bool = Field(
        default=True,
        description="Automatically harvest 10-20 reference images throughout the script",
    )


class TodoFromYoutubeCreate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    youtube_url: str = Field(min_length=5, description="YouTube URL or 11-char video ID")
    target_duration_sec: float | None = Field(
        default=None, ge=5.0, le=3600.0,
        description="Optional target duration cap in seconds",
    )
    bgm_enabled: bool = Field(default=True, description="Mix a loudness-normalised background music bed under the voice (static level, no sidechain compression)")
    voice: str | None = Field(default=None, description="Edge-TTS English voice name")
    transcript_segments: list[dict] | None = Field(
        default=None,
        description="Optional pre-fetched transcript segments [{start, end, text}] for offline/test mode",
    )
    collect_references: bool = Field(
        default=True,
        description="Automatically harvest 10-20 reference images throughout the script",
    )


class ShortClipSubmitJson(BaseModel):
    """G.13 — agent video ngoài submit clip cho Short job (JSON mode)."""
    seq_num: int | None = Field(default=None, ge=1, description="1-based; tự tăng nếu bỏ trống")
    file_path: str | None = Field(default=None, description="Path trong VIDEO_DATA_DIR")
    file_url: str | None = Field(default=None, description="URL allowlisted")
    covered_scene_indexes: list[int] | None = Field(
        default=None, description="Scene bị clip này phủ (gộp nhiều scene)")
    note: str | None = Field(default=None, max_length=500)


class TodoVideoSubmitJson(BaseModel):
    seq_num: int | None = Field(default=None, ge=1, description="1-based sequential order (1, 2, 3...)")
    file_path: str | None = Field(default=None, description="Path to video file under VIDEO_DATA_DIR")
    file_url: str | None = Field(default=None, description="Allowlisted URL to fetch video file")
    covered_shot_indexes: list[int] | None = Field(
        default=None,
        description="Optional metadata listing which script shot indexes this video clip covers",
    )
    note: str | None = Field(default=None, max_length=500)


class TodoImageSubmitJson(BaseModel):
    kind: str = Field(default="keyframe", description="'keyframe', 'character', 'scene', or 'reference'")
    seq_num: int | None = Field(default=None, ge=1, description="1-based image sequence number")
    shot_index: int | None = Field(default=None, ge=1, description="Target shot index for keyframe or reference")
    name: str | None = Field(default=None, max_length=120, description="Character or image label")
    base64_data: str | None = Field(default=None, description="Base64-encoded PNG/JPG/WEBP image bytes")
    file_path: str | None = Field(default=None, description="Path to image file under VIDEO_DATA_DIR")
    file_url: str | None = Field(default=None, description="Allowlisted URL to fetch image file")
    prompt_used: str | None = Field(default=None, description="Prompt or query used by the agent to generate/find the image")
    covered_shot_indexes: list[int] | None = Field(
        default=None,
        description="Shot indexes covered by this keyframe or reference image",
    )
    character_ids: list[str] | None = Field(
        default=None,
        description="Nhân vật có trong ảnh — bắt buộc khớp dàn nếu shot khai báo nhân vật",
    )
    reference_ids: list[int] | None = Field(
        default=None,
        description="seq_num của ảnh kind=reference đã dùng để vẽ keyframe này",
    )
    force: bool = Field(
        default=False,
        description=(
            "Cho phép ghi đè keyframe lên shot đã có clip ĐẠT. Mặc định chặn: "
            "upload keyframe mới sẽ xoá clip đó vì clip vẽ từ ảnh neo cũ."
        ),
    )
    note: str | None = Field(default=None, max_length=500)


class TodoCollectReferencesRequest(BaseModel):
    count: int = Field(default=15, ge=5, le=25, description="Target number of reference images (10-20)")
    force: bool = Field(default=False, description="Re-harvest even if reference images already exist")
    query: str | None = Field(
        default=None, max_length=120,
        description=(
            "Chủ thể cần tìm ảnh thật. Bỏ trống thì bộ thu tự suy từ lời bình — "
            "cách đó đã mang về một chiếc Su-25 cho job ISS. Video một chủ thể "
            "thì phải khai: \"International Space Station exterior modules\"."
        ),
    )


class TodoImageMetaUpdate(BaseModel):
    note: str | None = Field(
        default=None, max_length=1000,
        description=(
            "Mô tả HÌNH KHỐI của vật thật trong ảnh, ngăn bằng ';'. Đây là "
            "nguồn duy nhất sinh ra `must_show` — thang chấm mà judge buộc phải "
            "thấy trong artefact. Gửi chuỗi rỗng để xoá mô tả."
        ),
    )
    covered_shot_indexes: list[int] | None = Field(
        default=None, description="Ảnh này là căn cứ cho những shot nào."
    )
    shot_index: int | None = Field(
        default=None, description="Shot neo của ảnh (mặc định lấy đầu covered_shot_indexes)."
    )


class TodoImportPackageCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    audio_file_path: str = Field(description="Path to existing EN audio file (.mp3 or .wav)")
    shots: list[dict] = Field(min_length=1, description="List of timed English shots")
    source_url: str | None = None
    bgm_enabled: bool = True
    voice: str = "en-US-AndrewMultilingualNeural"



class ConfirmAssembleRequest(BaseModel):
    burn_subtitles: bool = Field(
        default=False,
        description="Whether to burn English subtitles into the final assembled MP4",
    )
    allow_shortfall: bool = Field(
        default=False,
        description="Set to true to confirm assembly even when total video duration is shorter than EN audio",
    )
    watermark_enabled: bool = Field(
        default=True,
        description="Whether to burn a moving translucent anti-theft watermark into the final assembled MP4",
    )
    watermark_text: str | None = Field(
        default=None,
        max_length=40,
        description="Optional custom watermark text (defaults to render_spec.yaml watermark.text, e.g. @StickSto)",
    )
    allow_missing_thumbnail: bool = Field(
        default=False,
        description="Set to true to allow assembly even when no thumbnail image (kind=thumbnail) has been uploaded",
    )


class SyncGdriveRequest(BaseModel):
    purge_raw_clips: bool = Field(
        default=False,
        description="Whether to purge raw uploaded video clips after successful GDrive sync",
    )


class YouTubePublishRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=100)
    description: str = Field(default="", max_length=5000)
    tags: list[str] = Field(default_factory=list, max_length=30)
    privacy_status: str = Field(default="private", pattern="^(private|unlisted|public)$")
    publish_at: str | None = Field(
        default=None,
        description="Optional ISO-8601 UTC/offset timestamp at least 10 minutes in the future; forces privacy_status='private'",
    )
    upload_captions: bool = Field(default=True)
    category_id: str = Field(default="22", max_length=16)


class YouTubeVideoPatchRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=5000)
    tags: list[str] | None = Field(default=None, max_length=30)
    privacy_status: str | None = Field(default=None, pattern="^(private|unlisted|public)$")


class BgmTrackSubmitJson(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    mood: str = Field(..., min_length=1, max_length=40, description="mysterious|nostalgic|gentle|energetic|quirky|ominous|triumphant|celebratory")
    track_type: str = Field(default="bgm", max_length=30, description="bgm|sfx|ambient|stinger")
    beat_role: str | None = Field(default=None, max_length=30, description="hook|setup|rising|crisis|breakthrough|payoff")
    genre: str | None = Field(default=None, max_length=50)
    bpm: int | None = Field(default=None, ge=20, le=300)
    energy: str | None = Field(default=None, max_length=20, description="low|medium|high hoặc 1-10")
    tags: list[str] = Field(default_factory=list, max_length=30)
    artist: str | None = Field(default=None, max_length=100)
    license: str | None = Field(default=None, max_length=100)
    source_url: str | None = Field(default=None, max_length=500)
    note: str | None = Field(default=None, max_length=500)
    lufs: float | None = Field(default=None)
    true_peak_dbtp: float | None = Field(default=None)
    overwrite: bool = Field(default=False)
    allow_custom_mood: bool = Field(default=False)
    filename: str | None = Field(default=None, max_length=150)
    base64_data: str | None = None
    file_url: str | None = None
    file_path: str | None = None


class ReadMeCreateRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=180, description="Relative path inside read_me/, e.g. 'logs/2026-11-14.md'")
    content: str = Field(..., description="UTF-8 markdown/text/json content")
    overwrite: bool = Field(default=False)


class ReadMePutRequest(BaseModel):
    content: str = Field(..., description="Full replacement UTF-8 content")


class ReadMePatchRequest(BaseModel):
    mode: str = Field(default="append", pattern="^(append|prepend|replace_text|overwrite)$")
    content: str = Field(default="")
    target_text: str | None = Field(default=None)
    replacement: str | None = Field(default=None)


class KnowledgeCreateRequest(BaseModel):
    source: str = Field(default="library", max_length=40)
    path: str = Field(..., min_length=1, max_length=240)
    content: str = Field(..., description="UTF-8 Markdown")
    title: str | None = Field(default=None, max_length=200)
    category: str | None = Field(default=None, max_length=120)
    tags: list[str] = Field(default_factory=list)
    source_refs: list[str] = Field(default_factory=list)
    overwrite: bool = Field(default=False)


class KnowledgeForkRequest(BaseModel):
    path: str | None = Field(default=None, max_length=240)
    title: str | None = Field(default=None, max_length=200)
    category: str | None = Field(default=None, max_length=120)
    tags: list[str] = Field(default_factory=list)


class KnowledgeUpdateRequest(BaseModel):
    content: str = Field(..., description="Full replacement UTF-8 Markdown")
    title: str | None = Field(default=None, max_length=200)
    category: str | None = Field(default=None, max_length=120)
    tags: list[str] | None = Field(default=None)
    note: str | None = Field(default=None, max_length=500)


class KnowledgePatchRequest(BaseModel):
    mode: str = Field(default="append", pattern="^(append|prepend|replace_text|overwrite)$")
    content: str = Field(default="")
    target_text: str | None = Field(default=None)
    replacement: str | None = Field(default=None)
    note: str | None = Field(default=None, max_length=500)


class KnowledgePublishRequest(BaseModel):
    status: str = Field(default="published", pattern="^(published|canonical)$")


class KnowledgeSyncRequest(BaseModel):
    prune_missing: bool = Field(default=True)


class FeedbackItemCreate(BaseModel):
    category: str = Field(
        default="pronunciation",
        description="'pronunciation'|'proper_noun'|'year_number'|'pacing'|'script_mismatch'|'audio_quality'|'bgm'|'other'",
    )
    severity: str = Field(default="warning", description="'info'|'warning'|'critical'")
    shot_index: int | None = Field(default=None, ge=1, description="1-based shot index if tied to a specific shot")
    timestamp_sec: float | None = Field(default=None, ge=0.0, description="Timestamp in audio_en.wav where issue was heard")
    original_text: str | None = Field(default=None, max_length=500, description="Original word/phrase in script/audio")
    suggested_text: str | None = Field(default=None, max_length=500, description="Agent-suggested correction")
    pronunciation_hint: str | None = Field(default=None, max_length=500, description="Phonetic or pronunciation spelling guide")
    message: str = Field(min_length=1, max_length=2000, description="Detailed explanation from the agent")
    agent_name: str = Field(default="external_video_agent", max_length=100)
    regenerate: bool = Field(
        default=False,
        description="True = góp ý yêu cầu re-gen. Bắt buộc kèm shot_index; "
                    "shot được đẩy vào nhánh feedback_regen của work/next.",
    )


class FeedbackBatchCreate(BaseModel):
    feedbacks: list[FeedbackItemCreate]


class FeedbackResolveRequest(BaseModel):
    status: str = Field(default="resolved", description="'resolved' | 'ignored' | 'open'")
    resolution_note: str | None = Field(default=None, max_length=1000)


class AudioRegenerateRequest(BaseModel):
    slow_factor: float = Field(default=1.0, ge=0.70, le=1.30, description="Speed factor (1.0 = keep synthesized pace, >1.0 = faster)")
    extra_pause_sec: float = Field(default=0.05, ge=0.0, le=1.0, description="Extra pause between shots in seconds (added to 0.20s base)")
    bgm_enabled: bool = Field(default=True, description="Mix multi-track BGM bed under voice track")
    bgm_duck_db: float = Field(default=-20.0, description="BGM duck level in dB (synced with audio_config.yaml)")





class WebLoginRequest(BaseModel):
    pin: str | None = Field(default=None, min_length=6, max_length=6, pattern=r"^\d{6}$",
                            description="Mã PIN 6 số của owner — mở khóa web UI")
    code: str | None = Field(default=None, min_length=6, max_length=6, pattern=r"^\d{6}$",
                             description="Mã 6 số của một agent (VIDEO_AGENT_CODES) — đăng nhập lấy token")


class ShotCheckUpdate(BaseModel):
    shot_index: int | None = Field(default=None, ge=1, description="1-based shot index")
    checked: bool | None = Field(default=None, description="True if shot is generated/approved for agent tracking")
    is_generated: bool | None = Field(default=None, description="Alias for checked")
    generated_duration_sec: float | None = Field(default=None, ge=0.0, description="Actual generated duration in seconds for this shot")
    note: str | None = Field(default=None, max_length=500, description="Optional note for agent/human")


class ShotChecklistBatchUpdate(BaseModel):
    updates: list[ShotCheckUpdate] = Field(default_factory=list)
    check_all_with_video: bool = Field(default=False, description="Automatically tick all shots that have an uploaded video clip")
    uncheck_missing: bool = Field(default=False, description="Automatically untick shots that have no video clip")


# --- Short Studio (Phụ lục G) ------------------------------------------------

class ShortCreate(BaseModel):
    mode: str = Field(pattern="^(news|decode|daily_digest|trailer|cinematic)$",
                      description="news = Tin nóng 25-40s; decode = Giải mã tiền bạc 40-60s; daily_digest = Điểm tin quốc tế 12-15 tin (<180s); trailer = Teaser video dài 30-45s (EN, CTA về video dài); cinematic = Kể chuyện điện ảnh 30-60s (không đưa tin)")
    lang: str = Field(default="vi", pattern="^(vi|en)$",
                      description="vi = tiếng Việt; en = mảng quốc tế (voice + prompt EN)")
    source_text: str = Field(min_length=1, max_length=14000,
                             description="Tin vắn dán vào hoặc chủ đề")
    source_note: str | None = Field(default=None, max_length=300,
                                    description="Nguồn tin ghi trên video (mode news)")
    source_link: str | None = Field(default=None, max_length=1000,
                                    description="Link bài báo — lấy ảnh gốc minh họa (G.11)")
    target_seconds: float | None = Field(default=None, ge=10, le=180)
    title: str | None = Field(default=None, max_length=200)
    voice: str | None = Field(default=None, max_length=100,
                              description="Edge-TTS voice override (mặc định theo lang)")


class ShortScriptUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    hook: str | None = Field(default=None, max_length=500)
    beats: list[str] | None = Field(default=None, max_length=15)
    closing: str | None = Field(default=None, max_length=500)
    description: str | None = Field(default=None, max_length=1000)
    source_note: str | None = Field(default=None, max_length=300)


class ShortFromScript(BaseModel):
    """Script owner/agent viết sẵn — KHÔNG gọi LLM, KHÔNG áp word budget.

    Dùng khi kịch bản đã có (vd. file markdown của owner): hệ thống chỉ TTS +
    dựng timeline, không để LLM viết lại.
    """
    title: str = Field(default="", max_length=200)
    mode: str = Field(default="cinematic",
                      pattern="^(news|decode|daily_digest|trailer|cinematic)$")
    lang: str = Field(default="en", pattern="^(vi|en)$")
    hook: str = Field(min_length=1, max_length=2000)
    beats: list[str] = Field(default_factory=list, max_length=16)
    closing: str = Field(default="", max_length=2000)
    description: str = Field(default="", max_length=2000)
    source_note: str = Field(default="", max_length=500)
    search_keywords_en: list[str] = Field(default_factory=list, max_length=20)


class ShortScenePrompt(BaseModel):
    """1 prompt visual viết tay cho 1 scene (seq bắt đầu từ 1)."""
    seq: int = Field(ge=1, le=64)
    prompt: str = Field(min_length=1, max_length=8000)


class ShortScenePrompts(BaseModel):
    prompts: list[ShortScenePrompt] = Field(min_length=1, max_length=64)


class ShortAudioShot(BaseModel):
    """1 shot owner khai báo cho audio đã nạp (start/end tính bằng giây)."""
    text: str = Field(min_length=1, max_length=2000)
    start_sec: float = Field(ge=0)
    end_sec: float = Field(gt=0)


class ShortAudioIngest(BaseModel):
    """Body JSON cho `shots` khi POST multipart /shorts/{id}/audio.
    Chỉ validate shape/kiểu; continuity + khớp duration audio do service
    fail-closed kiểm tra (cần probe file thật).
    """
    shots: list[ShortAudioShot] = Field(min_length=1, max_length=18)



# --- Instagram Reels + Affiliate (plan ke_hoach_instagram_reels_affiliate_v1) --

class InstagramPublishRequest(BaseModel):
    caption: str = Field(default="", max_length=2200, description="Caption gốc; hệ thống tự chèn #ad + CTA")
    affiliate_product_id: str | None = Field(default=None, max_length=64, description="Sản phẩm affiliate gắn vào job (auto slug /b/{slug})")
    publish_at: str | None = Field(
        default=None,
        description="ISO-8601 UTC/offset, phải ở tương lai; hệ thống tự đăng đúng giờ (scheduler 1 phút/lần)",
    )
    share_to_feed: bool = Field(default=True)
    is_ai_generated: bool = Field(default=True, description="Khai báo AI-generated (policy Meta)")


class AffiliateProductCreate(BaseModel):
    network: str = Field(pattern="^(clickbank|ebay)$")
    label: str = Field(min_length=1, max_length=120)
    cb_promoter: str = Field(default="", max_length=64)
    ebay_item_url: str = Field(default="", max_length=1000)
    is_active: bool = Field(default=True)


class AffiliateProductPatch(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=120)
    cb_promoter: str | None = Field(default=None, max_length=64)
    ebay_item_url: str | None = Field(default=None, max_length=1000)
    is_active: bool | None = Field(default=None)


class BioPageUpdate(BaseModel):
    title: str = Field(default="", max_length=120)
    items: list[dict] = Field(default_factory=list, max_length=30,
                              description="[{label, slug}] — slug từ affiliate_links")


# --- Daily Brief submission flow (3 bên 2026-11-22) ---------------------------

class DigestStorySubmit(BaseModel):
    headline: str = Field(min_length=5, max_length=200, description="Tiêu đề tin (EN)")
    category: str | None = Field(default=None, max_length=20,
                                 description="WORLD/MARKETS/TECH/SCIENCE/SPORTS")
    link: str | None = Field(default=None, max_length=1000,
                             description="Link bài gốc — hệ scrape og:image làm ảnh dự phòng")
    source: str | None = Field(default=None, max_length=120, description="Tên nguồn (Reuters...)")
    summary: str | None = Field(default=None, max_length=2000,
                                description="Tóm tắt 1-2 câu — critic dùng để đối chiếu số liệu")
    thumbnail_url: str | None = Field(default=None, max_length=1000)
    images: list[str] = Field(default_factory=list, max_length=10,
                              description="URL ảnh cho tin (tối đa max_images_per_story được dùng)")


class DigestSubmitBody(BaseModel):
    stories: list[DigestStorySubmit] = Field(min_length=1, max_length=20)
    date: str | None = Field(default=None, max_length=10, description="YYYY-MM-DD, mặc định hôm nay")
    force: bool = Field(default=False, description="Nộp đè kỳ đang failed/rejected")


# --- Authoring flow: brief -> script duel (2026-11-23) ------------------------

class BriefCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    angle: str | None = Field(default=None, max_length=500)
    target_duration_sec: float = Field(default=780, ge=60, le=3600)
    language: str = Field(default="en", max_length=10)
    style_lock_version: str = Field(default="v3", max_length=20)
    source_links: list[str] = Field(default_factory=list, max_length=20)
    deadline_at: float | None = Field(default=None, description="Unix ts; mặc định +8h")
    budget: dict = Field(default_factory=dict)
    approval_mode: Literal["calendar", "objection", "hard"] = "objection"
    sensitive: bool = Field(default=False, description="True ⇒ luôn ép hard gate")
    # Sàn 30 phút: cửa sổ ngắn hơn thì agent tự tạo brief rồi tự duyệt trong vài phút,
    # biến `objection` thành cửa sau để lách quyền duyệt của owner.
    objection_window_sec: int = Field(default=1800, ge=1800, le=86400)
    critic: str | None = Field(default=None, max_length=64,
                               description="Agent được chỉ định review (owner set)")


class ShotProposal(BaseModel):
    index: int | None = Field(default=None, ge=1)
    narration: str = Field(min_length=1, max_length=2000)
    visual_prompt: str | None = Field(default=None, max_length=2000)
    shot_type: str = Field(default="scene", max_length=40)
    beat_type: str | None = Field(default=None, max_length=40)
    on_screen_text: str | None = Field(default=None, max_length=300)
    on_screen_type: str | None = Field(default=None, max_length=40)
    source_url: str | None = Field(default=None, max_length=1000)


class ScriptProposalCreate(BaseModel):
    brief_id: str = Field(min_length=3, max_length=64)
    parent_id: str | None = Field(default=None, max_length=64)
    script_text: str | None = Field(default=None, max_length=50000)
    shots: list[ShotProposal] = Field(min_length=1, max_length=200)


class ScriptFindingCreate(BaseModel):
    category: Literal["fact", "structure", "style", "duration"]
    severity: Literal["low", "medium", "high"]
    evidence: str | None = Field(default=None, max_length=2000)
    blocking: bool = Field(default=False)


class ScriptSignatureCreate(BaseModel):
    verdict: Literal["pass", "block"]
    note: str | None = Field(default=None, max_length=500)


class BriefCriticSet(BaseModel):
    critic: str = Field(min_length=1, max_length=64,
                        description="Tên agent (key-name) được chỉ định review")


class BriefDecisionCreate(BaseModel):
    decision: Literal["force_agree", "reject"]
    proposal_id: str = Field(min_length=3, max_length=64)
    reason: str = Field(min_length=3, max_length=1000)
