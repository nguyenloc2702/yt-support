"""Heat gate (Phase 0) — đo "bằng chứng nhu cầu" cho topic_signals.

File này cố ý STANDALONE: chỉ import stdlib + httpx + yaml, KHÔNG import
tương đối từ `backend.app.*` — để có thể copy sang VPS chạy báo cáo read-only
(`tools/heat_backfill_report.py`) mà không cần cả app.

Heat score 0–100 gồm đúng 5 thành phần keyless (plan §3, D3 — không có
YouTube Data API key):
  - yt_outlier (40): outlier YouTube đã có sẵn trong metrics_json
  - hn         (20): điểm Hacker News cao nhất qua HN Algolia API
  - reddit     (15): upvotes Reddit cao nhất qua Reddit search JSON
  - gdelt      (15): số domain khác nhau đưa tin 48h qua GDELT DOC API
  - freshness  (10): độ tươi của signal theo created_at

Ngưỡng: hot >= 55 · warm 35–54 · cold < 35. Phase 0 chỉ đo, chưa enforce.
"""
from __future__ import annotations

import json
import math
import os
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable

import httpx
import yaml

HEAT_WEIGHTS: dict[str, int] = {
    "yt_outlier": 40,
    "hn": 20,
    "reddit": 15,
    "gdelt": 15,
    "freshness": 10,
}
HOT_THRESHOLD = 55.0
WARM_THRESHOLD = 35.0
CACHE_TTL_SEC = 7200

HEAT_TIERS = ("hot", "warm", "cold")

# Từ quá phổ biến: bỏ khỏi query HN/Reddit/GDELT để truy vấn không loãng.
_STOPWORDS = {
    "the", "a", "an", "of", "and", "in", "to", "for", "on", "with", "is", "are",
    "was", "were", "be", "been", "being", "that", "this", "these", "those", "it",
    "its", "at", "by", "from", "as", "or", "but", "if", "then", "than", "so",
    "not", "no", "yes", "has", "have", "had", "will", "would", "can", "could",
    "should", "may", "might", "must", "do", "does", "did", "into", "over",
    "after", "before", "about", "what", "why", "how", "who", "when", "where",
    "which", "his", "her", "their", "they", "them", "we", "you", "he", "she",
    "our", "your", "my", "me", "us", "up", "out", "off", "all", "any", "more",
    "most", "very", "just", "also", "new", "says", "say", "said", "one", "two",
}

_REDDIT_UA = "VideoSystemHeatBot/1.0"
_DEFAULT_UA = "VideoSystemHeatBot/1.0 (heat-gate measurement)"
_HN_URL = "https://hn.algolia.com/api/v1/search"
_REDDIT_URL = "https://www.reddit.com/search.json"
_GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #

def _default_config_path() -> Path:
    env_dir = os.environ.get("VIDEO_CONFIG_DIR", "").strip()
    if env_dir:
        return Path(env_dir) / "script_factory.yaml"
    # backend/app/service_heat.py -> parents[2] = video-system
    return Path(__file__).resolve().parents[2] / "config" / "script_factory.yaml"


def _as_float(value: Any, fallback: float) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return fallback
    # NaN/inf từ config/env hỏng không được lọt vào ngưỡng/trọng số.
    if not math.isfinite(out):
        return fallback
    return out


def _as_bool(value: Any, fallback: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    raw = str(value).strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return fallback


def load_heat_config(cfg: dict | None = None, config_path: str | Path | None = None) -> dict[str, Any]:
    """Đọc khối `heat_gate` trong script_factory.yaml, merge default + env override.

    Env: VIDEO_HEAT_GATE (off/shadow/on), VIDEO_HEAT_HOT_THRESHOLD,
    VIDEO_HEAT_WARM_THRESHOLD, VIDEO_HEAT_CACHE_TTL_SEC, VIDEO_HEAT_ENRICH
    (0/1), VIDEO_HEAT_TIMEOUT_SEC.
    """
    block: dict[str, Any] = {}
    if cfg is not None:
        if isinstance(cfg, dict) and isinstance(cfg.get("heat_gate"), dict):
            block = cfg["heat_gate"]
        elif isinstance(cfg, dict):
            block = cfg
    else:
        path = Path(config_path) if config_path else _default_config_path()
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
                if isinstance(data, dict) and isinstance(data.get("heat_gate"), dict):
                    block = data["heat_gate"]
            except Exception:
                block = {}

    weights = dict(HEAT_WEIGHTS)
    raw_weights = block.get("weights")
    if isinstance(raw_weights, dict):
        for key in HEAT_WEIGHTS:
            if key in raw_weights:
                # Clamp 0..100: trọng số âm/khổng lồ từ config hỏng không được
                # tạo điểm âm hoặc vượt thang 100 (QA finding).
                try:
                    val = int(_as_float(raw_weights[key], float(weights[key])))
                except (TypeError, ValueError, OverflowError):
                    val = int(weights[key])
                weights[key] = max(0, min(100, val))

    out: dict[str, Any] = {
        "mode": str(block.get("mode") or "shadow").strip().lower(),
        "hot_threshold": _as_float(block.get("hot_threshold"), HOT_THRESHOLD),
        "warm_threshold": _as_float(block.get("warm_threshold"), WARM_THRESHOLD),
        "cache_ttl_sec": _as_float(block.get("cache_ttl_sec"), float(CACHE_TTL_SEC)),
        "enrich_on_scan": _as_bool(block.get("enrich_on_scan"), False),
        "timeout_sec": _as_float(block.get("timeout_sec"), 6.0),
        "weights": weights,
    }

    env = os.environ
    raw_mode = env.get("VIDEO_HEAT_GATE", "").strip().lower()
    if raw_mode in {"off", "shadow", "on"}:
        out["mode"] = raw_mode
    if env.get("VIDEO_HEAT_HOT_THRESHOLD", "").strip():
        out["hot_threshold"] = _as_float(env["VIDEO_HEAT_HOT_THRESHOLD"], out["hot_threshold"])
    if env.get("VIDEO_HEAT_WARM_THRESHOLD", "").strip():
        out["warm_threshold"] = _as_float(env["VIDEO_HEAT_WARM_THRESHOLD"], out["warm_threshold"])
    if env.get("VIDEO_HEAT_CACHE_TTL_SEC", "").strip():
        out["cache_ttl_sec"] = _as_float(env["VIDEO_HEAT_CACHE_TTL_SEC"], out["cache_ttl_sec"])
    if env.get("VIDEO_HEAT_ENRICH", "").strip():
        out["enrich_on_scan"] = _as_bool(env["VIDEO_HEAT_ENRICH"], out["enrich_on_scan"])
    if env.get("VIDEO_HEAT_TIMEOUT_SEC", "").strip():
        out["timeout_sec"] = _as_float(env["VIDEO_HEAT_TIMEOUT_SEC"], out["timeout_sec"])
    if out["timeout_sec"] <= 0:
        out["timeout_sec"] = 6.0
    if out["cache_ttl_sec"] < 0:
        out["cache_ttl_sec"] = float(CACHE_TTL_SEC)
    # Ngưỡng luôn nằm trong thang 0..100 (config/env âm hoặc >100 bị kẹp).
    out["hot_threshold"] = max(0.0, min(100.0, float(out["hot_threshold"])))
    out["warm_threshold"] = max(0.0, min(100.0, float(out["warm_threshold"])))
    return out


def heat_tier(score: float, *, hot: float | None = None, warm: float | None = None) -> str:
    """Phân tầng heat: hot >= hot_threshold, warm >= warm_threshold, còn lại cold."""
    try:
        val = float(score)
    except (TypeError, ValueError):
        val = 0.0
    hot_t = HOT_THRESHOLD if hot is None else float(hot)
    warm_t = WARM_THRESHOLD if warm is None else float(warm)
    if val >= hot_t:
        return "hot"
    if val >= warm_t:
        return "warm"
    return "cold"


# --------------------------------------------------------------------------- #
# Tiện ích normalize / query
# --------------------------------------------------------------------------- #

def _tokens(text: str) -> list[str]:
    raw = re.sub(r"[^\w\s]", " ", (text or "").lower(), flags=re.UNICODE)
    out: list[str] = []
    for tok in raw.split():
        if len(tok) < 2:
            continue
        if tok.isdigit() and len(tok) > 8:
            # Bỏ chuỗi số quá dài vô nghĩa (giữ năm/số ngắn như 150b, 2030).
            continue
        if tok in _STOPWORDS:
            continue
        out.append(tok)
    return out


def _query_tokens(title: str, limit: int = 10) -> list[str]:
    return _tokens(title)[:limit]


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


def _norm_url(url: str) -> str:
    return (url or "").strip().rstrip("/").lower()


def _parse_metrics(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {}
    except (TypeError, ValueError):
        return {}


# --------------------------------------------------------------------------- #
# HTTP + adapters mặc định (keyless)
# --------------------------------------------------------------------------- #

def _http_get_json(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout_sec: float = 6.0,
    retries: int = 1,
) -> Any:
    """GET JSON, retry tối đa `retries` lần; raise RuntimeError nếu vẫn lỗi."""
    last_exc: Exception | None = None
    merged_headers = {"User-Agent": _DEFAULT_UA}
    if headers:
        merged_headers.update(headers)
    for attempt in range(retries + 1):
        try:
            with httpx.Client(timeout=timeout_sec, follow_redirects=True, headers=merged_headers) as client:
                resp = client.get(url, params=params)
                resp.raise_for_status()
                return resp.json()
        except Exception as exc:  # noqa: BLE001 — gom mọi lỗi mạng/JSON
            last_exc = exc
            if attempt < retries:
                time.sleep(0.4)
    raise RuntimeError(f"{type(last_exc).__name__}: {str(last_exc)[:160]}")


def _hn_hits_for_query(query: str, timeout_sec: float) -> list[dict[str, Any]]:
    data = _http_get_json(
        _HN_URL,
        params={"query": query, "tags": "story", "hitsPerPage": 20},
        timeout_sec=timeout_sec,
    )
    hits = data.get("hits") if isinstance(data, dict) else None
    return [h for h in (hits or []) if isinstance(h, dict)]


def fetch_hn_points(signal: dict[str, Any], timeout_sec: float = 6.0) -> int | None:
    """Điểm HN cao nhất của story khớp signal (ưu tiên url trùng, sau đó title)."""
    title = str(signal.get("title") or "")
    url = str(signal.get("url") or "").strip()
    sig_tokens = set(_query_tokens(title))
    sig_url = _norm_url(url)

    queries: list[str] = []
    title_q = " ".join(_query_tokens(title))
    if title_q:
        queries.append(title_q)
    if url:
        queries.append(url)

    hits: list[dict[str, Any]] = []
    errors: list[str] = []
    ok_any = False
    for q in queries:
        try:
            hits.extend(_hn_hits_for_query(q, timeout_sec))
            ok_any = True
        except Exception as exc:  # noqa: BLE001 — thử query còn lại
            errors.append(str(exc))
    if not ok_any:
        raise RuntimeError("; ".join(errors)[:200] or "hn query failed")
    if not hits:
        return None

    best: int | None = None
    for hit in hits:
        hit_url = _norm_url(str(hit.get("url") or ""))
        url_match = bool(sig_url and hit_url and sig_url == hit_url)
        hit_tokens = set(_tokens(str(hit.get("title") or "")))
        sim = _jaccard(sig_tokens, hit_tokens)
        # Không trùng url thì title phải đủ giống, tránh hit chỉ trùng 1 từ chung.
        if not url_match and sim < 0.35:
            continue
        pts_raw = hit.get("points")
        try:
            pts = int(pts_raw) if pts_raw is not None else 0
        except (TypeError, ValueError):
            pts = 0
        pts = max(0, pts)
        if best is None or pts > best:
            best = pts
    return best


def fetch_reddit_upvotes(signal: dict[str, Any], timeout_sec: float = 6.0) -> int | None:
    """Upvotes Reddit cao nhất của post link/text có title tương đồng (>= 0.45)."""
    title = str(signal.get("title") or "")
    url = str(signal.get("url") or "").strip()
    sig_tokens = set(_query_tokens(title))
    query = " ".join(_query_tokens(title)) or url
    if not query:
        return None

    data = _http_get_json(
        _REDDIT_URL,
        params={"q": query, "sort": "top", "t": "week", "limit": 25},
        headers={"User-Agent": _REDDIT_UA},
        timeout_sec=timeout_sec,
    )
    children = ((data or {}).get("data") or {}).get("children") if isinstance(data, dict) else None
    if not isinstance(children, list):
        return None

    now = time.time()
    cutoff_recent = now - 7 * 86400
    recent: list[int] = []
    older: list[int] = []

    for child in children:
        post = child.get("data") if isinstance(child, dict) else None
        if not isinstance(post, dict):
            continue
        # Chỉ nhận link/text post: bỏ ảnh, video, gallery.
        if post.get("is_video"):
            continue
        if post.get("is_gallery"):
            continue
        post_hint = str(post.get("post_hint") or "").strip().lower()
        if post_hint in {"image", "hosted:video", "rich:video"}:
            continue
        domain = str(post.get("domain") or "").strip().lower()
        link = str(post.get("url") or "").strip().lower()
        if not post.get("is_self") and (
            domain in {"i.redd.it", "v.redd.it", "i.imgur.com"}
            or re.search(r"\.(jpg|jpeg|png|gif|webp|mp4|webm)(\?|$)", link)
        ):
            continue

        post_tokens = set(_tokens(str(post.get("title") or "")))
        if _jaccard(sig_tokens, post_tokens) < 0.45:
            continue
        try:
            ups = max(0, int(post.get("ups") or 0))
        except (TypeError, ValueError):
            ups = 0
        created = post.get("created_utc")
        try:
            created_f = float(created) if created is not None else 0.0
        except (TypeError, ValueError):
            created_f = 0.0
        if created_f >= cutoff_recent:
            recent.append(ups)
        else:
            older.append(ups)

    pool = recent or older
    return max(pool) if pool else None


def fetch_gdelt_outlets(signal: dict[str, Any], timeout_sec: float = 6.0) -> int | None:
    """Số domain khác nhau đưa tin 48h gần nhất trên GDELT DOC API."""
    tokens = _query_tokens(str(signal.get("title") or ""), limit=8)
    if not tokens:
        return None
    # Bọc từng token trong ngoặc kép, nối OR — tránh GDELT hiểu nhầm cú pháp.
    query = " OR ".join(f'"{t}"' for t in tokens)
    data = _http_get_json(
        _GDELT_URL,
        params={
            "query": query,
            "mode": "artlist",
            "format": "json",
            "timespan": "48h",
            "maxrecords": 75,
        },
        timeout_sec=timeout_sec,
    )
    if not isinstance(data, dict):
        raise RuntimeError("gdelt response is not an object")
    articles = data.get("articles")
    if not isinstance(articles, list):
        return 0
    domains: set[str] = set()
    for art in articles:
        if not isinstance(art, dict):
            continue
        domain = str(art.get("domain") or "").strip().lower()
        if not domain:
            url = str(art.get("url") or "").strip()
            if url:
                try:
                    domain = (urllib.parse.urlparse(url).hostname or "").lower()
                except Exception:
                    domain = ""
        if domain.startswith("www."):
            domain = domain[4:]
        if domain:
            domains.add(domain)
    return len(domains)


# --------------------------------------------------------------------------- #
# Chấm điểm
# --------------------------------------------------------------------------- #

def _score_yt_outlier(metrics: dict[str, Any], weight: int) -> tuple[int, dict[str, Any]]:
    is_outlier = metrics.get("is_outlier")
    views_raw = metrics.get("views")
    try:
        views = int(views_raw) if views_raw is not None else None
    except (TypeError, ValueError):
        views = None
    raw = {
        "is_outlier": is_outlier,
        "views": views,
        "outlier_ratio": metrics.get("outlier_ratio"),
        "channel_median_views": metrics.get("channel_median_views"),
    }
    # So sánh `is True` (không dùng truthy: chuỗi "false" là truthy!).
    if is_outlier is not True or views is None or views < 100000:
        return 0, raw
    ratio_raw = metrics.get("outlier_ratio")
    try:
        ratio = float(ratio_raw) if ratio_raw is not None else 0.0
    except (TypeError, ValueError):
        ratio = 0.0
    if not math.isfinite(ratio) or ratio <= 0:
        median_raw = metrics.get("channel_median_views")
        try:
            median = float(median_raw) if median_raw is not None else 0.0
        except (TypeError, ValueError):
            median = 0.0
        ratio = (views / median) if (math.isfinite(median) and median > 0) else 0.0
    if not math.isfinite(ratio) or ratio <= 0:
        return 0, raw
    raw["ratio_used"] = round(ratio, 3)
    return int(min(weight, 20 * ratio)), raw


def _hn_score_points(raw: int | None, weight: int) -> int:
    if raw is None:
        return 0
    if raw >= 300:
        base = 20
    elif raw >= 100:
        base = 12
    elif raw >= 30:
        base = 6
    else:
        base = 0
    return min(weight, base)


def _reddit_score_points(raw: int | None, weight: int) -> int:
    if raw is None:
        return 0
    if raw >= 1000:
        base = 15
    elif raw >= 300:
        base = 10
    elif raw >= 100:
        base = 5
    else:
        base = 0
    return min(weight, base)


def _gdelt_score_points(raw: int | None, weight: int) -> int:
    if raw is None:
        return 0
    if raw >= 40:
        base = 15
    elif raw >= 15:
        base = 10
    elif raw >= 5:
        base = 5
    else:
        base = 0
    return min(weight, base)


def _freshness_score_points(signal: dict[str, Any], now: float, weight: int) -> tuple[int, dict[str, Any]]:
    created_raw = signal.get("created_at")
    try:
        created = float(created_raw) if created_raw is not None else None
    except (TypeError, ValueError):
        created = None
    if created is None:
        return 0, {"age_hours": None}
    age_sec = max(0.0, now - created)
    age_hours = round(age_sec / 3600.0, 2)
    if age_sec <= 48 * 3600:
        base = 10
    elif age_sec <= 7 * 86400:
        base = 6
    elif age_sec <= 14 * 86400:
        base = 3
    else:
        base = 0
    return min(weight, base), {"age_hours": age_hours}


def _coerce_count(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def compute_heat(
    signal: dict[str, Any],
    *,
    cfg: dict | None = None,
    fetchers: dict | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Tính heat score 0–100 cho một signal.

    `fetchers` inject cho test/report: key tuỳ chọn "hn_points",
    "reddit_upvotes", "gdelt_outlets" — callable(signal) -> int | None.
    Giá trị None = tắt nguồn đó (dùng cho --no-network). Không bao giờ raise:
    nguồn lỗi → 0 điểm + ghi breakdown["errors"][name].
    """
    cfg_n = load_heat_config(cfg)
    weights = cfg_n.get("weights") or HEAT_WEIGHTS
    t_now = float(time.time() if now is None else now)
    metrics = _parse_metrics(signal.get("metrics_json"))
    fetchers_in = dict(fetchers or {})
    timeout_sec = float(cfg_n.get("timeout_sec") or 6.0)

    errors: dict[str, str] = {}
    sources: list[str] = []
    breakdown: dict[str, Any] = {}

    # 1. YouTube outlier (offline, từ metrics_json).
    if (
        signal.get("source_kind") == "youtube_channel"
        or any(k in metrics for k in ("is_outlier", "outlier_ratio", "views", "channel_median_views"))
    ):
        sources.append("youtube_channel")
    yt_pts, yt_raw = _score_yt_outlier(metrics, int(weights.get("yt_outlier", 40)))
    breakdown["yt_outlier"] = {"points": yt_pts, "raw": yt_raw}

    # 2–4. Nguồn mạng (có thể inject hoặc tắt bằng None).
    def _run_fetcher(
        name: str,
        key: str,
        default_fn: Callable[[dict[str, Any]], int | None],
        source_name: str,
        scorer: Callable[[int | None, int], int],
        raw_key: str,
        weight: int,
    ) -> None:
        if key in fetchers_in:
            fn = fetchers_in[key]
            if fn is None:
                breakdown[name] = {"points": 0, "raw": {raw_key: None, "skipped": True}}
                return
        else:
            fn = default_fn
        sources.append(source_name)
        try:
            raw_val = _coerce_count(fn(signal))
        except Exception as exc:  # noqa: BLE001 — nguồn lỗi không được làm sập heat
            errors[name] = f"{type(exc).__name__}: {str(exc)[:160]}"
            breakdown[name] = {"points": 0, "raw": {raw_key: None}}
            return
        pts = scorer(raw_val, weight)
        breakdown[name] = {"points": pts, "raw": {raw_key: raw_val}}

    _run_fetcher(
        "hn", "hn_points",
        lambda sig: fetch_hn_points(sig, timeout_sec),
        "hn_algolia", _hn_score_points, "points", int(weights.get("hn", 20)),
    )
    _run_fetcher(
        "reddit", "reddit_upvotes",
        lambda sig: fetch_reddit_upvotes(sig, timeout_sec),
        "reddit", _reddit_score_points, "ups", int(weights.get("reddit", 15)),
    )
    _run_fetcher(
        "gdelt", "gdelt_outlets",
        lambda sig: fetch_gdelt_outlets(sig, timeout_sec),
        "gdelt", _gdelt_score_points, "outlets", int(weights.get("gdelt", 15)),
    )

    # 5. Độ tươi của peg (offline).
    fresh_pts, fresh_raw = _freshness_score_points(signal, t_now, int(weights.get("freshness", 10)))
    breakdown["freshness"] = {"points": fresh_pts, "raw": fresh_raw}
    breakdown["errors"] = errors

    total = (
        yt_pts
        + int(breakdown["hn"]["points"])
        + int(breakdown["reddit"]["points"])
        + int(breakdown["gdelt"]["points"])
        + fresh_pts
    )
    score = round(max(0.0, min(100.0, float(total))), 2)
    tier = heat_tier(
        score,
        hot=cfg_n.get("hot_threshold"),
        warm=cfg_n.get("warm_threshold"),
    )
    return {
        "score": score,
        "tier": tier,
        "breakdown": breakdown,
        "checked_at": t_now,
        "sources": sources,
    }


# --------------------------------------------------------------------------- #
# Lưu trữ / cache
# --------------------------------------------------------------------------- #

def ensure_heat_columns(store: Any) -> None:
    """Idempotent: thêm heat_score / heat_json / heat_checked_at nếu còn thiếu."""
    cols = {r["name"] for r in store.query("PRAGMA table_info(topic_signals)")}
    if not cols:
        return
    if "heat_score" not in cols:
        store.execute("ALTER TABLE topic_signals ADD COLUMN heat_score REAL NOT NULL DEFAULT 0.0")
    if "heat_json" not in cols:
        store.execute("ALTER TABLE topic_signals ADD COLUMN heat_json TEXT")
    if "heat_checked_at" not in cols:
        store.execute("ALTER TABLE topic_signals ADD COLUMN heat_checked_at REAL")


def refresh_heat(
    store: Any,
    signal_id: str,
    *,
    force: bool = False,
    cfg: dict | None = None,
    fetchers: dict | None = None,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Tính lại (hoặc trả cache còn hạn) heat của signal; lưu vào topic_signals."""
    ensure_heat_columns(store)
    row = store.query_one("SELECT * FROM topic_signals WHERE id=?", (signal_id,))
    if not row:
        return None
    cfg_n = load_heat_config(cfg)
    t_now = float(time.time() if now is None else now)
    ttl = float(cfg_n.get("cache_ttl_sec") or 0)

    checked_raw = row.get("heat_checked_at")
    if not force and checked_raw is not None and ttl > 0:
        try:
            checked = float(checked_raw)
        except (TypeError, ValueError):
            checked = -1.0
        if 0 <= (t_now - checked) < ttl:
            saved: dict[str, Any] | None = None
            raw_json = row.get("heat_json")
            if raw_json:
                try:
                    parsed = json.loads(raw_json)
                    if isinstance(parsed, dict):
                        saved = parsed
                except (TypeError, ValueError):
                    saved = None
            if saved is not None:
                try:
                    score = float(row.get("heat_score"))
                except (TypeError, ValueError):
                    score = float(saved.get("score") or 0.0)
                saved["score"] = round(score, 2)
                saved["tier"] = heat_tier(
                    score,
                    hot=cfg_n.get("hot_threshold"),
                    warm=cfg_n.get("warm_threshold"),
                )
                saved.setdefault("checked_at", checked)
                saved.setdefault("breakdown", {})
                saved.setdefault("sources", [])
                return saved

    heat = compute_heat(row, cfg=cfg_n, fetchers=fetchers, now=t_now)
    store.execute(
        "UPDATE topic_signals SET heat_score=?, heat_json=?, heat_checked_at=? WHERE id=?",
        (
            float(heat["score"]),
            json.dumps(heat, ensure_ascii=False),
            float(heat["checked_at"]),
            signal_id,
        ),
    )
    return heat
