"""Reference Image Collector for the English video production pipeline.

For every group of consecutive shots we build one visual query, then search four
free / openly licensed image archives (NASA Images, Wikimedia Commons,
Smithsonian Open Access, Openverse), download the best real photograph and attach
it to every shot in that group.

Design rules (see the module constants):

* Only *real* photographs with a recognisable licence are ever stored.  There is
  deliberately **no synthetic / generated fallback** — a fake reference is worse
  than no reference because downstream keyframe agents trust whatever we hand
  them.
* Every stored image carries full provenance (``source_url``, ``source_engine``,
  ``license``, ``license_url``, ``author``, ``retrieved_at``).
* Duplicates are rejected by a 64-bit difference hash (dHash).
* Requests are rate limited to one per second per host and each source is
  circuit-broken after repeated failures.
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

try:  # Pillow is a soft dependency: without it we simply cannot verify images.
    from PIL import Image  # type: ignore

    HAS_PIL = True
except ImportError:  # pragma: no cover - exercised only on stripped installs
    Image = None  # type: ignore
    HAS_PIL = False

logger = logging.getLogger("reference_image_collector")

USER_AGENT = "VideoSystemBot/1.0 (+https://talk.gacdero.vn; contact@gacdero.vn)"

# --------------------------------------------------------------------------- #
# Tunables (also part of the public contract with the supervisor)
# --------------------------------------------------------------------------- #
SHOTS_PER_GROUP = 5
REFS_PER_GROUP = 4
MIN_WIDTH = 1024
MIN_HEIGHT = 576
MIN_PHASH_DISTANCE = 8

REQUEST_TIMEOUT = 12.0
RATE_LIMIT_SECONDS = 1.0
CIRCUIT_BREAKER_THRESHOLD = 5

DEFAULT_ENGINES = ("nasa", "wikimedia_commons", "smithsonian", "openverse")

# Hosts we talk to, used purely for per-host rate limiting.
_RATE_LAST: dict[str, float] = {}


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def _rate_wait(url: str) -> None:
    """Block until at least ``RATE_LIMIT_SECONDS`` passed for this host."""
    host = urllib.parse.urlsplit(url).netloc or url
    now = time.monotonic()
    last = _RATE_LAST.get(host, 0.0)
    delta = now - last
    if delta < RATE_LIMIT_SECONDS:
        time.sleep(RATE_LIMIT_SECONDS - delta)
    _RATE_LAST[host] = time.monotonic()


def _http_json(url: str, timeout: float = REQUEST_TIMEOUT) -> Any:
    _rate_wait(url)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_bytes(url: str, timeout: float = REQUEST_TIMEOUT) -> bytes:
    """Download raw bytes for an image URL (rate limited, UA-tagged)."""
    _rate_wait(url)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _strip_html(value: Any) -> str:
    text = re.sub(r"<[^>]+>", "", str(value or ""))
    return re.sub(r"\s+", " ", text).strip()


def _detect_image_ext(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ".jpg"


# --------------------------------------------------------------------------- #
# Licence handling
# --------------------------------------------------------------------------- #
def _is_allowed_license(license_text: Any) -> bool:
    """Return True only for licences we are willing to redistribute."""
    if not license_text:
        return False
    s = str(license_text).strip().lower()
    if not s or s in {"unknown", "n/a", "na", "none", "null"}:
        return False
    if "cc0" in s:
        return True
    if "public domain" in s:
        return True
    if s in {"pd", "pdm", "public domain mark"}:
        return True
    if "by-sa" in s or "by sa" in s:
        return True
    if "nc" in s or "nd" in s:
        return False
    if re.search(r"\bcc[\s-]?by\b", s):
        return True
    if s in {"by", "by-sa"}:
        return True
    return False


def _canonical_license_url(license_text: str) -> str:
    s = str(license_text or "").strip().lower()
    if "cc0" in s:
        return "https://creativecommons.org/publicdomain/zero/1.0/"
    if "by-sa" in s or "by sa" in s:
        return "https://creativecommons.org/licenses/by-sa/4.0/"
    if "public domain" in s or s in {"pd", "pdm"}:
        return "https://creativecommons.org/publicdomain/mark/1.0/"
    if "by" in s:
        return "https://creativecommons.org/licenses/by/4.0/"
    return "https://creativecommons.org/"


# --------------------------------------------------------------------------- #
# Perceptual hash (64-bit dHash)
# --------------------------------------------------------------------------- #
def compute_dhash(image: "Image.Image") -> str:
    """64-bit difference hash as a 16-char hex string."""
    small = image.convert("L").resize((9, 8), Image.LANCZOS)
    pixels = small.tobytes()  # row-major 9x8 grayscale bytes
    bits = 0
    for row in range(8):
        base = row * 9
        for col in range(8):
            bits = (bits << 1) | (1 if pixels[base + col] > pixels[base + col + 1] else 0)
    return f"{bits:016x}"


def _hamming(a: str, b: str) -> int:
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except (TypeError, ValueError):
        return 64


# --------------------------------------------------------------------------- #
# Source search engines
# --------------------------------------------------------------------------- #
def _search_nasa(query: str, limit: int, timeout: float) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode(
        {"q": query, "media_type": "image", "page_size": max(1, min(limit, 20))}
    )
    data = _http_json(f"https://images-api.nasa.gov/search?{params}", timeout)
    items = (data.get("collection") or {}).get("items") or []
    out: list[dict[str, Any]] = []
    for item in items[:limit]:
        meta = (item.get("data") or [{}])[0]
        links = item.get("links") or []
        url = ""
        if links:
            url = links[0].get("href") or ""
        href = item.get("href")
        if href:
            try:
                collection = _http_json(href, timeout)
                candidates = [u for u in collection if str(u).lower().endswith((".jpg", ".jpeg", ".png"))]
                if candidates:
                    url = candidates[-1]
            except Exception:
                pass
        if not url:
            continue
        out.append(
            {
                "source_url": url,
                "thumb_url": (links[0].get("href") if links else url),
                "license": "Public Domain (NASA)",
                "license_url": "https://www.nasa.gov/nasa-brand-center/images-and-media/",
                "author": meta.get("center") or "NASA",
                "source_engine": "nasa",
                "title": meta.get("title") or query,
            }
        )
    return out


def _search_wikimedia(query: str, limit: int, timeout: float) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode(
        {
            "action": "query",
            "generator": "search",
            "gsrsearch": query,
            "gsrnamespace": "6",
            "gsrlimit": max(1, min(limit, 20)),
            "prop": "imageinfo",
            "iiprop": "url|size|extmetadata",
            "iiurlwidth": "1600",
            "format": "json",
        }
    )
    data = _http_json(f"https://commons.wikimedia.org/w/api.php?{params}", timeout)
    pages = ((data.get("query") or {}).get("pages") or {}).values()
    out: list[dict[str, Any]] = []
    for page in pages:
        for info in page.get("imageinfo") or []:
            meta = info.get("extmetadata") or {}
            lic = _strip_html((meta.get("LicenseShortName") or {}).get("value"))
            if not _is_allowed_license(lic):
                continue
            url = info.get("url") or ""
            if not url:
                continue
            out.append(
                {
                    "source_url": url,
                    "thumb_url": info.get("thumburl") or url,
                    "license": lic,
                    "license_url": _strip_html((meta.get("LicenseUrl") or {}).get("value"))
                    or _canonical_license_url(lic),
                    "author": _strip_html((meta.get("Artist") or {}).get("value")) or "Unknown",
                    "source_engine": "wikimedia_commons",
                    "title": str(page.get("title") or query).removeprefix("File:"),
                }
            )
            if len(out) >= limit:
                return out
    return out


def _search_smithsonian(query: str, limit: int, timeout: float) -> list[dict[str, Any]]:
    api_key = os.environ.get("SMITHSONIAN_API_KEY")
    if not api_key:
        return []
    params = urllib.parse.urlencode(
        {"q": query, "api_key": api_key, "rows": max(1, min(limit, 20))}
    )
    data = _http_json(f"https://api.si.edu/openaccess/api/v1.0/search?{params}", timeout)
    rows = ((data.get("response") or {}).get("rows")) or []
    out: list[dict[str, Any]] = []
    for row in rows[:limit]:
        content = row.get("content") or {}
        media = (
            (content.get("descriptiveNonRecessedText") or {}).get("online_media") or {}
        ).get("media") or []
        url = ""
        for m in media:
            if m.get("type") in {"Images", "image", None} and m.get("content"):
                url = m["content"]
                break
        if not url:
            continue
        names = ((content.get("freetext") or {}).get("name")) or []
        author = names[0].get("content") if names else "Smithsonian"
        out.append(
            {
                "source_url": url,
                "thumb_url": url,
                "license": "CC0",
                "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                "author": author or "Smithsonian",
                "source_engine": "smithsonian",
                "title": row.get("title") or query,
            }
        )
    return out


def _search_openverse(query: str, limit: int, timeout: float) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode(
        {"q": query, "page_size": max(1, min(limit, 20)), "license": "cc0,by,by-sa,pdm"}
    )
    data = _http_json(f"https://api.openverse.org/v1/images/?{params}", timeout)
    results = data.get("results") or []
    out: list[dict[str, Any]] = []
    for item in results[:limit]:
        lic = item.get("license") or ""
        if not _is_allowed_license(lic):
            continue
        url = item.get("url") or ""
        if not url:
            continue
        out.append(
            {
                "source_url": url,
                "thumb_url": item.get("thumbnail") or url,
                "license": lic,
                "license_url": item.get("license_url") or _canonical_license_url(lic),
                "author": item.get("creator") or "Unknown",
                "source_engine": "openverse",
                "title": item.get("title") or query,
            }
        )
    return out


_ENGINE_SEARCHERS = {
    "nasa": _search_nasa,
    "wikimedia_commons": _search_wikimedia,
    "smithsonian": _search_smithsonian,
    "openverse": _search_openverse,
}


def search_source(
    engine: str,
    query: str,
    *,
    limit: int = 6,
    timeout: float = REQUEST_TIMEOUT,
) -> list[dict[str, Any]]:
    """Search one archive and return licence-filtered image candidates.

    Each candidate is a dict with ``source_url``, ``thumb_url``, ``license``,
    ``license_url``, ``author``, ``source_engine`` and ``title``.
    """
    searcher = _ENGINE_SEARCHERS.get(engine)
    if searcher is None or not str(query or "").strip():
        return []
    try:
        return searcher(str(query).strip(), limit, timeout)
    except Exception as exc:  # network/API failures are surfaced to the breaker
        logger.debug("search_source(%s) failed for %r: %s", engine, query, exc)
        raise


# --------------------------------------------------------------------------- #
# Grouping + query construction
# --------------------------------------------------------------------------- #
STOP_WORDS = {
    "the", "this", "that", "these", "those", "and", "but", "or", "because",
    "as", "until", "while", "of", "at", "by", "for", "with", "about", "against",
    "between", "into", "through", "during", "before", "after", "above", "below",
    "to", "from", "up", "down", "in", "out", "on", "off", "over", "under", "again",
    "further", "then", "once", "here", "there", "when", "where", "why", "how",
    "all", "any", "both", "each", "few", "more", "most", "other", "some", "such",
    "no", "nor", "not", "only", "own", "same", "so", "than", "too", "very", "can",
    "will", "just", "should", "now", "is", "are", "was", "were", "be", "been",
    "has", "have", "had", "it", "its", "their", "they", "we", "our", "you", "your",
    "he", "she", "his", "her", "him", "them", "us", "i", "a", "an", "do", "does",
    "did", "would", "could", "may", "might", "must", "also", "which", "who",
}


def _token_set(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOP_WORDS and len(t) > 2}


_STYLE_NOISE = re.compile(
    r"(stylized|cinematic|feature-quality|soft rounded|matte surfaces|subsurface|"
    r"volumetric|depth of field|colour grade|photorealistic|live action|2d illustration|"
    r"anime|stick figure|no text|no letters|no numbers|no watermark|not )",
    re.IGNORECASE,
)


def _clean_prompt(prompt: str) -> str:
    """Bỏ style lock trước khi lấy từ khoá tìm ảnh thật.

    Trước đây query lấy cả "One Stylized Camera International" từ style prefix,
    nên search ra ảnh Dubai/deerstone chẳng liên quan. Style không bao giờ là
    subject.
    """
    text = _STYLE_NOISE.sub(" ", str(prompt or ""))
    text = re.sub(r"\s+", " ", text)
    return text.strip(" ,.;:-")


def _query_from_shots(group: list[dict[str, Any]]) -> str:
    # Ưu tiên reference_query do shot contract khai; sau đó narration (thứ đang
    # được kể), cuối cùng mới tới visual_prompt đã bỏ style.
    explicit = " ".join(str(s.get("reference_query") or "").strip() for s in group).strip()
    if explicit:
        return re.sub(r"\s+", " ", explicit)[:120]

    narration = " ".join(str(s.get("narration") or "").strip() for s in group).strip()
    source = narration or _clean_prompt(" ".join(str(s.get("visual_prompt") or "") for s in group))

    entities: list[str] = []
    for word in re.findall(r"\b[A-Z][A-Za-z0-9-]{2,}\b", source):
        if word.lower() not in STOP_WORDS and word not in entities:
            entities.append(word)
    terms: list[str] = entities[:4]
    if len(terms) < 4:
        for token in re.findall(r"[a-z0-9]{3,}", source.lower()):
            if token in STOP_WORDS:
                continue
            capital = token.capitalize()
            if capital not in terms:
                terms.append(capital)
            if len(terms) >= 6:
                break
    if not terms:
        first = group[0].get("index", 1) if group else 1
        return f"documentary shot {first}"
    return " ".join(terms[:6])


def _group_record(group: list[dict[str, Any]], start_index: int) -> dict[str, Any]:
    indexes = [
        int(s.get("index") or (start_index + offset + 1))
        for offset, s in enumerate(group)
    ]
    narration = str(group[0].get("narration") or "").strip()
    snippet = narration[:90] + ("..." if len(narration) > 90 else "")
    return {
        "shot_indexes": indexes,
        "query": _query_from_shots(group),
        "narration_snippet": snippet,
    }


def build_groups(shots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group consecutive shots into scene-sized batches.

    A group never crosses a ``shot_type`` change and never exceeds
    ``SHOTS_PER_GROUP``; one search query is derived per group.
    """
    if not shots:
        return []

    groups: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []
    current_start = 0

    for position, shot in enumerate(shots):
        if not current:
            current = [shot]
            current_start = position
            continue
        prev_type = current[-1].get("shot_type") or ""
        shot_type = shot.get("shot_type") or ""
        same_type = shot_type == prev_type
        if same_type and len(current) < SHOTS_PER_GROUP:
            current.append(shot)
        else:
            groups.append(_group_record(current, current_start))
            current = [shot]
            current_start = position

    if current:
        groups.append(_group_record(current, current_start))
    return groups


# Backwards-compatible helper retained for callers that still want flat anchors.
def extract_reference_anchors(
    shots: list[dict[str, Any]],
    target_count: int = 15,
    item_title: str = "",
) -> list[dict[str, Any]]:
    """Return one anchor per grouped scene (kept for legacy callers)."""
    anchors: list[dict[str, Any]] = []
    for seq, group in enumerate(build_groups(shots), start=1):
        anchors.append(
            {
                "seq_num": seq,
                "shot_index": group["shot_indexes"][0],
                "covered_shot_indexes": group["shot_indexes"],
                "query": group["query"],
                "narration_snippet": group["narration_snippet"],
                "shot_type": (shots[0].get("shot_type") if shots else "scene"),
            }
        )
    return anchors[: max(1, int(target_count))]


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #
def _normalise_engines(engines: list[str] | tuple[str, ...] | None) -> list[str]:
    selected = list(engines) if engines else list(DEFAULT_ENGINES)
    result: list[str] = []
    for name in selected:
        name = str(name).strip()
        if name not in _ENGINE_SEARCHERS or name in result:
            continue
        if name == "smithsonian" and not os.environ.get("SMITHSONIAN_API_KEY"):
            # Silently skip: an absent optional key must never fail the run.
            continue
        result.append(name)
    return result


def _accept_image(data: bytes) -> tuple["Image.Image", int, int, str] | None:
    """Decode bytes, returning (image, width, height, dhash) or None."""
    if not HAS_PIL or Image is None:
        return None
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        width, height = img.size
        return img, int(width), int(height), compute_dhash(img)
    except Exception:
        return None


def collect_references_for_shots(
    shots: list[dict[str, Any]],
    out_dir: Path,
    target_count: int | None = None,
    deadline_sec: float = 900,
    engines: list[str] | tuple[str, ...] | None = None,
    query: str | None = None,
    start_seq: int = 1,
) -> dict[str, Any]:
    """Collect real, licensed reference photos for groups of shots.

    Returns ``{"refs": [...], "misses": [...], "stats": {...}}``.  There is no
    synthetic fallback: groups with no usable photo are reported in ``misses``.

    ``query`` ghi đè câu tìm của MỌI group. Video một chủ thể (trạm không gian,
    một con tàu) mà để máy tự suy câu tìm từ lời bình thì nó ghép những chữ
    viết hoa rời rạc — "Five Air Russian Twenty-five" — và mang về đúng một
    chiếc Su-25 cho job ISS. Chủ thể là việc của người viết, không phải của
    bộ tách từ.
    """
    out_dir = Path(out_dir)
    groups = build_groups(shots)
    forced_query = re.sub(r"\s+", " ", str(query or "")).strip()[:120]
    if forced_query:
        for group in groups:
            group["query"] = forced_query
    selected_engines = _normalise_engines(engines)
    if target_count is None:
        target_count = max(len(groups) * REFS_PER_GROUP, 1)
    target_count = max(int(target_count), 0)

    stats: dict[str, Any] = {
        "groups": len(groups),
        "found": 0,
        "rejected_license": 0,
        "rejected_size": 0,
        "rejected_dup": 0,
        "sources": {engine: 0 for engine in selected_engines},
    }
    refs: list[dict[str, Any]] = []
    misses: list[dict[str, Any]] = []
    seen_hashes: list[str] = []
    breaker = {engine: {"failures": 0, "tripped": False} for engine in selected_engines}

    deadline = time.monotonic() + max(float(deadline_sec), 0.0)
    seq = max(1, int(start_seq))
    # Khi mọi group dùng CHUNG một câu tìm, group sau mà search lại đúng chuỗi
    # đó thì nhận lại đúng 6 ứng viên cũ, tất cả đều `rejected_dup` theo phash
    # — group 2 trở đi không có ảnh nào, dù chủ thể hoàn toàn đúng. Nên search
    # một lần rồi chia dần: giữ con trỏ theo (engine, query).
    search_cache: dict[tuple[str, str], dict[str, Any]] = {}
    # Nhiều group CÙNG một câu tìm — hoặc vì job khai `query` chung, hoặc vì
    # máy suy ra trùng. Cả hai đều phải chia pool, không được để group đầu ăn hết.
    shared_queries = len({g["query"] for g in groups}) < len(groups)
    # Câu tìm chung cần nhiều ứng viên hơn 6 mới đủ chia cho các group.
    search_limit = 6 if not shared_queries else max(6, min(30, len(groups) * REFS_PER_GROUP + 6))

    for group_pos, group in enumerate(groups):
        if time.monotonic() >= deadline or len(refs) >= target_count:
            break

        group_refs = 0
        for engine in selected_engines:
            if group_refs >= REFS_PER_GROUP or len(refs) >= target_count:
                break
            state = breaker[engine]
            if state["tripped"]:
                continue
            if time.monotonic() >= deadline:
                break

            key = (engine, group["query"])
            cached = search_cache.get(key)
            if cached is None:
                try:
                    found = search_source(
                        engine, group["query"], limit=search_limit, timeout=REQUEST_TIMEOUT
                    )
                except Exception as exc:
                    state["failures"] += 1
                    logger.debug("Source %s failed (%d/%d): %s", engine, state["failures"], CIRCUIT_BREAKER_THRESHOLD, exc)
                    if state["failures"] >= CIRCUIT_BREAKER_THRESHOLD:
                        state["tripped"] = True
                    continue
                state["failures"] = 0
                cached = {"items": list(found or []), "cursor": 0}
                search_cache[key] = cached
            start = int(cached["cursor"])
            candidates = cached["items"][start:]
            # Chia đều chứ không "ai trước no trước": một câu tìm chung với 6
            # ứng viên mà group đầu lấy hết 4 thì các group sau chỉ còn 2 — và
            # group thứ ba trở đi không có ảnh nào dù kho ảnh đúng chủ thể.
            #
            # `engine_cap` là phần của RIÊNG engine này, `group_refs` mới là
            # tổng của group. Dùng chung một biến cho cả hai thì group lấy đủ
            # từ engine đầu rồi BỎ LUÔN các engine sau — kho thứ hai, thứ ba
            # không bao giờ được hỏi, và ảnh chỉ còn từ một nguồn.
            engine_taken = 0
            engine_cap = REFS_PER_GROUP
            if shared_queries:
                same_q_left = max(
                    1, sum(1 for g in groups[group_pos:] if g["query"] == group["query"]))
                pool_left = max(0, len(cached["items"]) - start)
                engine_cap = max(1, min(REFS_PER_GROUP, pool_left // same_q_left))
            consumed = 0

            for candidate in candidates:
                consumed += 1
                if (group_refs >= REFS_PER_GROUP or engine_taken >= engine_cap
                        or len(refs) >= target_count):
                    consumed -= 1
                    break
                if time.monotonic() >= deadline:
                    consumed -= 1
                    break

                license_text = str(candidate.get("license") or "").strip()
                if not _is_allowed_license(license_text):
                    stats["rejected_license"] += 1
                    continue

                source_url = str(candidate.get("source_url") or "").strip()
                if not source_url:
                    continue
                try:
                    data = _fetch_bytes(source_url, timeout=REQUEST_TIMEOUT)
                except Exception as exc:
                    logger.debug("Download failed for %s: %s", source_url, exc)
                    continue

                accepted = _accept_image(data)
                if accepted is None:
                    stats["rejected_size"] += 1
                    continue
                _img, width, height, phash = accepted

                if width < MIN_WIDTH or height < MIN_HEIGHT:
                    stats["rejected_size"] += 1
                    continue
                ratio = width / height if height else 0
                if ratio < 0.5 or ratio > 2.4:
                    stats["rejected_size"] += 1
                    continue
                if any(_hamming(phash, other) < MIN_PHASH_DISTANCE for other in seen_hashes):
                    stats["rejected_dup"] += 1
                    continue

                out_dir.mkdir(parents=True, exist_ok=True)
                dest = out_dir / f"reference_{seq:04d}{_detect_image_ext(data)}"
                dest.write_bytes(data)

                author = str(candidate.get("author") or "").strip() or "Unknown"
                license_url = str(candidate.get("license_url") or "").strip() or _canonical_license_url(license_text)

                refs.append(
                    {
                        "seq_num": seq,
                        "shot_index": group["shot_indexes"][0],
                        "covered_shot_indexes": list(group["shot_indexes"]),
                        "file_path": str(dest),
                        "query": group["query"],
                        "source_engine": str(candidate.get("source_engine") or engine),
                        "source_title": str(candidate.get("title") or group["query"]),
                        "license": license_text,
                        "license_url": license_url,
                        "author": author,
                        "source_url": source_url,
                        "phash": phash,
                        "retrieved_at": time.time(),
                        "width": width,
                        "height": height,
                    }
                )
                seen_hashes.append(phash)
                stats["found"] += 1
                stats["sources"][engine] = stats["sources"].get(engine, 0) + 1
                group_refs += 1
                engine_taken += 1
                seq += 1

            cached["cursor"] = start + consumed

        if group_refs == 0:
            misses.append(
                {
                    "shot_indexes": list(group["shot_indexes"]),
                    "query": group["query"],
                    "reason": "no_reference_found",
                }
            )

    return {"refs": refs, "misses": misses, "stats": stats}
