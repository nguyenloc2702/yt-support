"""Config loader — YAML files are the SINGLE source of every number.

domain.py / qc.py must read from here; no number is repeated in code.
If a config key is missing the app refuses to start (fail-closed).
"""
from __future__ import annotations

import os
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = Path(os.environ.get("VIDEO_CONFIG_DIR", REPO_ROOT / "config"))


def _load_dotenv_env() -> None:
    """Đọc .env từ REPO_ROOT (KEY=VALUE) — KHÔNG đè env đã set ngoài.
    Không có .env → bỏ qua (không bắt buộc)."""
    p = REPO_ROOT / ".env"
    if not p.exists():
        return
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


_load_dotenv_env()


def _load(name: str) -> dict:
    path = CONFIG_DIR / name
    if not path.exists():
        raise RuntimeError(f"missing required config: {path}")
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise RuntimeError(f"invalid config: {path}")
    return data


RENDER_SPEC = _load("render_spec.yaml")
AUDIO_CONFIG = _load("audio_config.yaml")
STYLE_LOCK = _load("style_lock_v3.yaml")


def resolve_style_profile(style_lock_version: str | None = None) -> dict:
    """Resolve style profile (`3d_exploded` vs `stick_hero`) from item's `style_lock_version`."""
    lock = STYLE_LOCK or {}
    profiles = lock.get("profiles") or {}
    default_id = str(lock.get("default_profile") or "3d_exploded").strip()
    raw = str(style_lock_version or "").strip().lower()

    matched_id = None
    if raw:
        for pid, cfg in profiles.items():
            aliases = [str(a).strip().lower() for a in (cfg or {}).get("aliases") or []]
            if raw == str(pid).strip().lower() or raw in aliases:
                matched_id = str(pid)
                break
    if matched_id is None:
        matched_id = default_id if default_id in profiles else (next(iter(profiles), "3d_exploded"))

    cfg = profiles.get(matched_id) or {}
    block = str(cfg.get("style_block") or lock.get("style_block") or "").strip()
    banned = list(cfg.get("banned_terms") or lock.get("banned_terms") or [])
    return {
        "id": matched_id,
        "label": str(cfg.get("label") or matched_id),
        "style_block": block,
        "banned_terms": banned,
    }
# Phụ lục G — Short Studio (9:16). File mới, không đụng render_spec.yaml.
RENDER_SPEC_SHORT = _load("render_spec_short.yaml")
SHORT_CONFIG = _load("short_config.yaml")
# Phụ lục G.10 — hộp tin nóng RSS + Telegram.
NEWS_CONFIG = _load("news_config.yaml")


def data_dir() -> Path:
    d = Path(os.environ.get("VIDEO_DATA_DIR", REPO_ROOT / "data"))
    d.mkdir(parents=True, exist_ok=True)
    (d / "objects").mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    return data_dir() / "video_system.sqlite3"


def api_keys() -> dict[str, str]:
    """Parse VIDEO_API_KEYS 'key:scope,key:scope'. Empty dict = unconfigured."""
    raw = os.environ.get("VIDEO_API_KEYS", "").strip()
    keys: dict[str, str] = {}
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if ":" not in part:
            raise RuntimeError(f"invalid VIDEO_API_KEYS entry (want key:scope): {part}")
        k, scope = part.rsplit(":", 1)
        if scope not in {"read", "ingest", "manager", "admin"}:
            raise RuntimeError(f"invalid scope in VIDEO_API_KEYS: {scope}")
        keys[k] = scope
    return keys


def agent_codes() -> dict[str, tuple[str, str]]:
    """Parse VIDEO_AGENT_CODES 'code:name:scope,...' -> {code: (name, scope)}.

    Mã 6 số là **thông tin đăng nhập**, không phải API key: nó chỉ đổi được lấy
    một token dài (xem auth.login_with_code). Không gian 6 số chỉ có 10^6 tổ
    hợp, đủ để dò sạch nếu cho dùng trực tiếp làm Bearer trên endpoint public.
    """
    raw = os.environ.get("VIDEO_AGENT_CODES", "").strip()
    out: dict[str, tuple[str, str]] = {}
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        bits = part.split(":")
        if len(bits) != 3:
            raise RuntimeError(
                f"invalid VIDEO_AGENT_CODES entry (want code:name:scope): {part}")
        code, name, scope = (b.strip() for b in bits)
        if scope not in {"read", "ingest", "manager", "admin"}:
            raise RuntimeError(f"invalid scope in VIDEO_AGENT_CODES: {scope}")
        if not code.isdigit() or len(code) != 6:
            raise RuntimeError(f"agent code must be 6 digits: {part}")
        if code in out:
            raise RuntimeError(f"duplicate agent code: {code}")
        out[code] = (name, scope)
    return out


def allowed_hosts() -> list[str]:
    raw = os.environ.get("VIDEO_ALLOWED_HOSTS", "vidfac.gacdero.vn,talk.gacdero.vn,localhost,127.0.0.1")
    return [h.strip() for h in raw.split(",") if h.strip()]


def public_base_url() -> str:
    return os.environ.get("VIDEO_PUBLIC_BASE_URL", "https://vidfac.gacdero.vn").rstrip("/")


def webhook_secret() -> str:
    return os.environ.get("VIDEO_WEBHOOK_SECRET", "")


def web_pin() -> str:
    """Mã PIN 6 số mở khóa web UI (đăng nhập session cookie)."""
    pin = os.environ.get("VIDEO_WEB_PIN", "997220").strip()
    if len(pin) != 6 or not pin.isdigit():
        raise RuntimeError("VIDEO_WEB_PIN must be exactly 6 digits")
    return pin


def session_secret() -> str:
    """Khóa HMAC ký token session. Ưu tiên VIDEO_SESSION_SECRET;
    nếu unset thì sinh ngẫu nhiên và lưu vào data dir (giữ session qua restart)."""
    env = os.environ.get("VIDEO_SESSION_SECRET", "").strip()
    if env:
        return env
    key_file = data_dir() / "session_secret.key"
    if not key_file.exists():
        import secrets
        key_file.write_text(secrets.token_hex(32), encoding="utf-8")
    return key_file.read_text(encoding="utf-8").strip()


def youtube_client_id() -> str:
    return os.environ.get("YOUTUBE_CLIENT_ID", "").strip()


def youtube_client_secret() -> str:
    return os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()


def youtube_token_encryption_key() -> str:
    return os.environ.get("YOUTUBE_TOKEN_ENCRYPTION_KEY", "").strip()


def youtube_upload_chunk_bytes() -> int:
    raw = os.environ.get("YOUTUBE_UPLOAD_CHUNK_MB", "4").strip()
    try:
        mb = int(raw)
    except ValueError:
        mb = 4
    mb = max(1, min(16, mb))
    return mb * 1024 * 1024


# -- Instagram Reels (Instagram API with Instagram Login) ---------------------

def instagram_app_id() -> str:
    return os.environ.get("INSTAGRAM_APP_ID", "").strip()


def instagram_app_secret() -> str:
    return os.environ.get("INSTAGRAM_APP_SECRET", "").strip()


def ig_token_encryption_key() -> str:
    return os.environ.get("IG_TOKEN_ENCRYPTION_KEY", "").strip()


def ig_publish_wait_minutes() -> int:
    """Số phút tối đa poll container trước khi mark failed."""
    raw = os.environ.get("IG_PUBLISH_WAIT_MIN", "8").strip()
    try:
        v = int(raw)
    except ValueError:
        v = 8
    return max(2, min(60, v))


# -- Affiliate networks --------------------------------------------------------

def clickbank_nickname() -> str:
    return os.environ.get("CLICKBANK_NICKNAME", "").strip()


def clickbank_api_key() -> str:
    return os.environ.get("CLICKBANK_API_KEY", "").strip()


def clickbank_api_base() -> str:
    """Endpoint Reporting API — env-override nếu spec đổi."""
    return os.environ.get("CLICKBANK_API_BASE", "https://api.clickbank.com/rest/1.3").rstrip("/")


def ebay_campaign_id() -> str:
    return os.environ.get("EBAY_CAMPAIGN_ID", "").strip()


def ebay_dev_key() -> str:
    return os.environ.get("EBAY_DEV_KEY", "").strip()


def epn_tdr_url() -> str:
    """EPN Transaction Detail Report endpoint — env-override (xác minh khi có account thật)."""
    return os.environ.get("EPN_TDR_URL", "https://api.epn.ebay.com/tdr/v1/transactions").rstrip("/")


