"""Hợp đồng sinh artefact — MỘT lệnh, MỘT thang chấm, MỘT nguồn.

Vì sao có file này
------------------
Su co 2026-12-05: ba keyframe của pilot được vẽ lại theo lệnh mới, rồi bị chấm
0 / 87 / 94. Không phải vì ảnh xấu. Vì **lệnh gen và thang chấm là hai văn bản
độc lập do hai lần viết tay khác nhau**:

  - `shots.visual_prompt` (lệnh)  : "The capsule is sealed: no open hatch"
  - `must_show` (thang chấm)      : "two empty seats, no astronaut"
  - ảnh ra                        : thân kín, không cửa sổ lớn
  - judge                         : "không thấy hai ghế trống" → fidelity 0

Judge chấm đúng thứ nó được giao. Lệnh chưa bao giờ đòi hai ghế trống. Hệ thống
tự tạo ra một yêu cầu rồi tự trượt nó, và không ai thấy vì hai văn bản nằm ở hai
bảng khác nhau.

Nguyên tắc từ đây: mọi thứ RA LỆNH GEN (prompt, must_show, must_not_show,
reference_ids) và mọi thứ SINH RA artefact (keyframe, clip, thumbnail) phải đọc
từ cùng một bản ghi. Nếu lệnh không nhắc một điều mà thang chấm lại kiểm điều đó,
`create_task` từ chối tạo task. Sai lệch bị chặn ở cửa, không bị phát hiện sau
khi đã đốt một lượt gen.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .config import STYLE_LOCK, resolve_style_profile

CONTRACT_VERSION = "CONTRACT@v1"
MAX_FACTS = 8

# Từ nối / đại từ: có mặt khắp nơi nên không dùng để đối chiếu hình khối.
_STOP = {
    "a", "an", "the", "and", "or", "of", "in", "on", "at", "to", "for", "with",
    "is", "are", "was", "were", "be", "been", "it", "its", "this", "that", "these",
    "those", "as", "by", "from", "into", "over", "under", "than", "then", "but",
    "not", "no", "only", "same", "very", "more", "most", "partly", "below", "above",
    "his", "her", "their", "there", "here", "which", "who", "what", "when", "where",
    "has", "have", "had", "do", "does", "did", "can", "could", "should", "would",
    "one", "two", "three", "all", "any", "some", "each", "both", "just", "also",
}

# Chữ trên hình: style block cấm text/letters/numbers. Một "fact" nhắc tới chữ
# thì KHÔNG được đưa vào must_show — nếu không judge sẽ đòi một thứ mà lệnh
# (đúng) đã cấm, và ảnh đúng lại bị chấm 0.
_TEXT_TERMS = {
    "text", "letter", "letters", "lettering", "word", "words", "number", "numbers",
    "typography", "caption", "captions", "logo", "logos", "signage", "sign", "signs",
    "label", "labels", "writing", "inscription", "title", "subtitle", "subtext",
}

_NOT_SPLIT = re.compile(r"[,.;:]")


class ContractError(Exception):
    def __init__(self, status_code: int, message: str, code: str = "contract_error"):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code


# --------------------------------------------------------------------------- #
# chuẩn hoá văn bản
# --------------------------------------------------------------------------- #

def _norm(text: Any) -> str:
    return " ".join(str(text or "").split())


def _stem(word: str) -> str:
    """Số ít/số nhiều về cùng một gốc — theo quy tắc số nhiều, không cắt mù.

    Chỉ "ches/shes/xes/zes" mới bỏ "es". Bỏ "es" ở mọi từ kết thúc bằng "es" sẽ
    biến "portholes" thành "porthol", "cases" thành "cas", "horses" thành
    "hors" — và một mệnh đề đã nêu bị đọc thành "chưa nêu".
    """
    w = word.lower()
    if len(w) <= 3:
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith(("ches", "shes", "xes", "zes")):
        return w[:-2]
    if w.endswith(("ss", "us", "is", "ous")):
        return w
    if w.endswith("s"):
        return w[:-1]
    return w


def terms(text: str) -> list[str]:
    """Từ mang nội dung, đã bỏ từ nối và đã thống nhất số ít/số nhiều.

    Tách cả từ ghép: "heat-shield" và "heat shield" phải khớp nhau, nếu không
    một mệnh đề đã nêu trong lệnh vẫn bị đọc là "chưa nêu" và judge bị giao
    thiếu yêu cầu.
    """
    out: list[str] = []
    flat = re.sub(r"[-/—–]", " ", str(text or ""))
    for raw in re.findall(r"[A-Za-z][A-Za-z']+", flat):
        w = raw.strip("'")
        if len(w) < 3 or w.lower() in _STOP:
            continue
        s = _stem(w)
        if s not in out:
            out.append(s)
    return out


def style_block(style_lock_version: str | None = None) -> str:
    return _norm(resolve_style_profile(style_lock_version).get("style_block") or "")


# --------------------------------------------------------------------------- #
# luật prompt dùng chung — KHÔNG phải nội dung của từng shot
# --------------------------------------------------------------------------- #
# Ba khối dưới đây được dán vào MỌI prompt sinh ra, nên chúng là hằng số chứ
# không phải mô tả shot. Chúng nằm ở đây vì hai nơi phải đọc cùng một bản:
# `script_generator_en` (dán vào prompt) và `service_board.derive_tier` (phân
# loại rủi ro). Trước đây tier đọc cả prompt — kể cả các khối này — nên chữ
# "16:9" trong style block, "20%" trong luật bố cục và "fingers"/"text" trong
# khối negative khiến MỌI shot rơi vào tier A, và thứ tự chấm mất tác dụng.

COMPOSITION_LAW = (
    "Composition law: keep the bottom 20% of the frame clean and uncluttered for subtitles; "
    "characters receive subtle ambient rim-lighting and cast soft grounded shadows so they feel "
    "naturally inside the world, never flat pasted stickers."
)

# Bản không nhân vật: owner chốt "không đặt nặng yếu tố nhân vật". Một shot về
# radiator không được nhắc tới người, kể cả trong luật bố cục.
COMPOSITION_LAW_NO_FIGURE = (
    "Composition law: keep the bottom 20% of the frame clean and uncluttered for subtitles; "
    "every object sits in real light with grounded contact shadows, never flat pasted stickers."
)

TEXT_LAW = (
    "TEXT LAW: the frame contains NO text, NO letters, NO numerals, NO labels, "
    "NO signage and NO watermarks — all wording and numbers are added later by the overlay layer."
)

NEGATIVE = (
    "Negative: flat empty white-void background, childish crayon doodle texture, distorted hands with "
    "fingers, broken human anatomy, ANY text, letters, numerals, labels, "
    "signage, subtitles or watermark anywhere in the frame, cluttered HUD chaos, crowded bottom subtitle "
    "zone, fast shaky camera, morphing faces, extra limbs."
)


def composition_law(needs_character: bool = True) -> str:
    return COMPOSITION_LAW if needs_character else COMPOSITION_LAW_NO_FIGURE


# --------------------------------------------------------------------------- #
# palette — màu chủ đạo của PHONG CÁCH, không phải của từng shot
# --------------------------------------------------------------------------- #
# Prompt không được tự phát minh màu: bốn style trong một video là hậu quả của
# việc mỗi prompt chọn bảng màu riêng. Bảng dưới khoá theo id profile nên mọi
# shot của một video dùng chung một bảng màu; profile khai báo `palette:` trong
# YAML thì giá trị đó thắng.
_PROFILE_PALETTES: dict[str, str] = {
    "3d_exploded": (
        "matte graphite and steel grey, warm amber key light, deep teal shadow, "
        "one saturated crimson accent"
    ),
    "stick_hero": (
        "peach and warm cream skin tones, cool blue-grey 3D environment, "
        "warm amber key light, one saturated crimson accent"
    ),
}
_PALETTE_FALLBACK = (
    "cool graphite and steel grey, warm amber key light, one saturated crimson accent"
)


def style_palette(style_lock_version: str | None = None) -> str:
    profile = resolve_style_profile(style_lock_version)
    explicit = _norm(profile.get("palette") or "")
    if explicit:
        return explicit
    return _PROFILE_PALETTES.get(str(profile.get("id") or ""), _PALETTE_FALLBACK)


def _item_style_lock_version(store, item_id: str) -> str | None:
    row = store.query_one("SELECT style_lock_version FROM items WHERE id=?", (item_id,))
    return row.get("style_lock_version") if row else None


def _tail_after_style(command: str, style_lock_version: str | None = None) -> str:
    """Phần lệnh sau style block — nơi chứa nội dung riêng của shot.

    Style block chứa sẵn năm "NOT …" (photorealistic, live action, 2D
    illustration, anime, stick figure). Nếu cắt không sạch, chúng sẽ trôi vào
    `must_not_show` của shot và judge đi tìm những thứ chẳng liên quan.
    """
    block = style_block(style_lock_version)
    if block and block in command:
        return command.split(block, 1)[1]
    # Lệnh có thể đã bị chuẩn hoá khoảng trắng khác đi. Style block luôn kết thúc
    # bằng "no watermark." — cắt ở đó thay vì bỏ cuộc và đọc cả style block.
    marker = "no watermark."
    idx = command.lower().find(marker)
    if 0 <= idx <= 800:
        return command[idx + len(marker):]
    return command


def shot_body(command: str, style_lock_version: str | None = None) -> str:
    """Phần prompt RIÊNG của shot — bỏ mọi khối dùng chung.

    `_tail_after_style` mới chỉ cắt style block. Nhưng mỗi prompt còn được dán
    thêm luật bố cục ("bottom 20%"), luật chữ ("NO text, NO numerals…") và khối
    negative ("distorted hands with fingers, broken human anatomy, ANY text…").
    Đọc nguyên cả tail thì shot nào cũng "có số", "có người", "có chữ" — đúng
    chuỗi ký tự của ba khối đó — nên tier A cho tất cả.

    Trả về phần thân thật: subject / action / setting / camera / mechanism.
    Lệnh cũ không có các khối này thì trả về nguyên phần sau style block.
    """
    body = _tail_after_style(command, style_lock_version)
    for law in (COMPOSITION_LAW, COMPOSITION_LAW_NO_FIGURE):
        body = body.replace(law, " ")
    for marker in ("TEXT LAW:", "Negative:"):
        cut = body.find(marker)
        if cut >= 0:
            body = body[:cut]
    return _norm(body)


# --------------------------------------------------------------------------- #
# scripts.scenes_json — MỘT hình dạng duy nhất cho mọi chỗ ghi
# --------------------------------------------------------------------------- #
def script_scenes_payload(shots: list[dict[str, Any]]) -> str:
    """Đóng gói `scripts.scenes_json` = `{"beats": [...], "shots": [...]}`.

    Trước đây cột này là một LIST shot trần. Cổng phủ beat (`service_blind_gate`)
    đọc cột này để biết kịch bản khai những beat nào; gặp list shot trần nó đọc
    luôn `beat_id` của từng shot làm danh sách beat, nên "mọi beat đều có shot"
    đúng theo định nghĩa — cổng báo xanh mà không kiểm gì. Đó là kiểu hỏng tệ
    hơn không có cổng: nó nói dối.

    Vì vậy sổ beat phải được ghi TƯỜNG MINH, và `shots` vẫn giữ nguyên để không
    mất dữ liệu cũ. Chỉ `service_blind_gate` đọc cột này, nên đổi hình dạng là
    an toàn; nó đã đọc được dạng dict có khoá "beats".
    """
    from .pipeline_en.script_generator_en import enumerate_beats

    beats = enumerate_beats(shots)
    return json.dumps({"beats": beats, "shots": shots}, ensure_ascii=False)


# --------------------------------------------------------------------------- #
# nguồn sự thật: ảnh thật của shot
# --------------------------------------------------------------------------- #

def references_for_shot(store, item_id: str, shot_index: int) -> list[dict[str, Any]]:
    """Ảnh thật của shot, kể cả khi chúng được gắn vào shot ĐẦU của nhóm.

    Bộ thu ảnh gom 5 shot thành một nhóm và chỉ ghi ảnh vào `shot_index` của
    shot đầu (`reference_image_collector.py`), nhưng đánh dấu cả nhóm trong
    `covered_shot_indexes`. Lọc thuần `shot_index = ?` khiến 4/5 số shot không
    bao giờ thấy ảnh của chính nhóm mình — 45/82 shot của một item thật rơi vào
    cảnh này và sinh ra 41 hard-fail "Missing must_show".

    Đối chiếu thành viên trong Python, không dùng SQL `LIKE`: `LIKE '%1%'` sẽ
    cho shot 1 khớp cả 10, 11, 21…
    """
    rows = store.query(
        "SELECT seq_num,name,filename,note,license,author,source_url,license_url,"
        "shot_index,covered_shot_indexes "
        "FROM todo_images WHERE item_id=? AND kind='reference' ORDER BY seq_num",
        (item_id,),
    )
    want = int(shot_index)
    out: list[dict[str, Any]] = []
    for r in rows:
        raw_cov = r.get("covered_shot_indexes")
        covered: list[int] = []
        if raw_cov:
            try:
                covered = [int(x) for x in json.loads(raw_cov)]
            except (TypeError, ValueError):
                covered = []
        row_shot = r.get("shot_index")
        row_shot = int(row_shot) if row_shot is not None else None
        if row_shot != want and want not in covered:
            continue
        seq = int(r["seq_num"])
        raw = str(r.get("name") or r.get("filename") or "")
        label = raw.rsplit(".", 1)[0].replace("_", " ").strip()
        out.append({
            "seq_num": seq,
            "label": label or f"reference {seq}",
            "facts": _norm(r.get("note")) or None,
            "license": r.get("license"),
            "author": r.get("author"),
            "source_url": r.get("source_url"),
        })
    return out


UNVERIFIED_PREFIX = "[unverified]"


def is_unverified(note: Any) -> bool:
    """Ghi chú này có phải TIÊU ĐỀ TÌM KIẾM chứ không phải mô tả vật thật?

    Một định nghĩa duy nhất, dùng chung cho cả chỗ tách mệnh đề (`_split_facts`)
    lẫn chỗ phát ảnh tham chiếu cho người viết prompt (`service_board`). Nếu
    mỗi nơi tự so chuỗi thì sớm muộn cũng có nơi quên.
    """
    return _norm(note).lower().startswith(UNVERIFIED_PREFIX)


def _split_facts(note: str) -> list[str]:
    """Tách mô tả vật thật thành mệnh đề đo được.

    Ghi chú của người thu thập ảnh thường là một câu dài ngăn bằng ';' và ','.
    Tách ở ';' và '.' trước; mệnh đề nào còn quá dài thì tách tiếp ở ', ' —
    nếu không, cả mô tả thành MỘT "fact" và judge không có gì để đối chiếu.

    Ghi chú mở đầu bằng ``[unverified]`` là TIÊU ĐỀ KẾT QUẢ TÌM KIẾM, không
    phải mô tả hình khối. Bộ thu ảnh tự viết nó, và nếu để nguyên thì
    "Five Air Russian Twenty-five (via wikimedia)" trở thành một mệnh đề mà
    judge bắt buộc phải thấy — lệnh gen không bao giờ nhắc tới nó, nên shot
    vướng `no_fact_in_command` và KHÔNG có task chấm nào được tạo (im lặng).
    Tiêu đề vẫn giữ lại làm gợi ý cho người viết note, nhưng không tính là sự
    thật.
    """
    text = _norm(note)
    if not text:
        return []
    if is_unverified(text):
        return []
    chunks: list[str] = []
    # ':' tách NHÃN BỐI CẢNH khỏi phần hình khối: "Crew Dragon docked at ISS:
    # blunt truncated cone…". Không tách thì cả cụm thành một mệnh đề, phần hình
    # khối khớp là đủ để cụm được coi là "đã nêu" — và judge đi đòi cả cái ISS
    # trong khi lệnh ghi "capsule alone in orbit".
    for piece in re.split(r"[;.:]", text):
        piece = piece.strip()
        if not piece:
            continue
        if len(piece) > 110:
            chunks.extend(p.strip() for p in piece.split(", ") if p.strip())
        else:
            chunks.append(piece)
    out: list[str] = []
    for c in chunks:
        c = c.strip(" ,-—:")
        ts = terms(c)
        # Không có từ nội dung thì không đối chiếu được: "thân tàu kín" (tiếng
        # Việt) cho terms() = []. Giữ nó lại là giao cho judge một yêu cầu
        # không thể kiểm và không thể khớp với lệnh.
        if not ts:
            continue
        # "Skylab debris", "DJ chair": mẩu vụn, không phải mệnh đề đo được.
        if len(ts) < 3 and len(c) < 25:
            continue
        if c not in out:
            out.append(c)
    return out


def _facts_from_refs(refs: list[dict[str, Any]], limit: int = MAX_FACTS) -> list[str]:
    """Mệnh đề mô tả vật thật, lấy XEN KẼ giữa các ảnh.

    Trước đây lấy tuần tự theo seq_num rồi cắt 6: ảnh nền (đường phố, bối cảnh)
    có seq nhỏ hơn ảnh chủ thể nên ăn hết hạn mức, và mệnh đề quan trọng nhất —
    hình khối của vật thể — bị cắt mất. Xen kẽ bảo đảm mỗi ảnh đều góp ít nhất
    một mệnh đề.
    """
    pools = [_split_facts(r["facts"] or "") for r in refs]
    out: list[str] = []
    seen: list[set[str]] = []
    depth = 0
    while len(out) < limit and any(depth < len(p) for p in pools):
        for pool in pools:
            if depth < len(pool) and len(out) < limit:
                cand = pool[depth]
                ts = set(terms(cand))
                # "corrugated iron buildings" đã nằm trong "corrugated iron
                # single-storey buildings" — giữ cả hai thì judge bị giao hai
                # yêu cầu trùng nhau và dễ trượt oan.
                if cand in out or any(ts and ts <= s for s in seen):
                    continue
                out.append(cand)
                seen.append(ts)
        depth += 1
    return out


def facts_for_shot(store, item_id: str, shot_index: int,
                   limit: int = MAX_FACTS) -> list[str]:
    return _facts_from_refs(references_for_shot(store, item_id, shot_index), limit)


def _conflicts_with_no_text(fact: str) -> bool:
    return bool(set(t.lower() for t in terms(fact)) & _TEXT_TERMS)


# --------------------------------------------------------------------------- #
# shot của artefact
# --------------------------------------------------------------------------- #

def command_hash(command: str) -> str:
    """Dấu vết của lệnh gen — để biết một artefact có còn thuộc lệnh hiện tại.

    Không có nó thì sửa `visual_prompt` xong, ảnh cũ vẫn nằm nguyên, board vẫn
    xanh, và artefact đang được bảo chứng bằng một lệnh khác với lệnh đã sinh
    ra nó.
    """
    import hashlib

    return hashlib.sha256(_norm(command).encode("utf-8")).hexdigest()


def keyframe_is_stale(store, item_id: str, shot_index: int) -> bool:
    """Keyframe hiện tại có được vẽ bằng lệnh đang lưu không."""
    row = store.query_one(
        "SELECT keyframe_command_hash, keyframe_asset_id FROM shots "
        "WHERE item_id=? AND index_num=? AND status != 'superseded'",
        (item_id, int(shot_index)),
    )
    if not row or not row.get("keyframe_asset_id"):
        return False
    stored = (row.get("keyframe_command_hash") or "").strip()
    if not stored:
        return False  # ảnh cũ, chưa có dấu vết — không kết luận
    current = command_hash(_load_command(store, item_id, shot_index))
    return stored != current


def shot_index_for_artifact(store, item_id: str, kind: str,
                            seq: int) -> int | None:
    """Artefact này thuộc shot nào. None = không gắn shot / chưa có artefact.

    Trả None khi chưa có bản ghi artefact: lúc đó chưa biết nó thuộc shot nào,
    và đoán bừa `seq == shot_index` sẽ chặn nhầm những luồng không liên quan.
    """
    if kind == "clip":
        row = store.query_one(
            "SELECT covered_shot_indexes FROM todo_videos WHERE item_id=? AND seq_num=?",
            (item_id, int(seq)),
        )
        if not row:
            return None
        if row.get("covered_shot_indexes"):
            try:
                cov = [int(x) for x in json.loads(row["covered_shot_indexes"])]
                if cov:
                    return cov[0]
            except (TypeError, ValueError):
                pass
        return int(seq)
    if kind in {"keyframe", "thumbnail"}:
        row = store.query_one(
            "SELECT shot_index FROM todo_images WHERE item_id=? AND kind=? AND seq_num=?",
            (item_id, kind, int(seq)),
        )
        if not row:
            return None
        if row.get("shot_index") is None:
            return None
        return int(row["shot_index"])
    return None


def _shot_row(store, item_id: str, shot_index: int) -> dict[str, Any] | None:
    return store.query_one(
        "SELECT visual_prompt FROM shots WHERE item_id=? AND index_num=? "
        "AND status != 'superseded'",
        (item_id, int(shot_index)),
    )


def _load_command(store, item_id: str, shot_index: int) -> str:
    row = _shot_row(store, item_id, shot_index)
    return _norm(row.get("visual_prompt")) if row else ""


def _shot_exists(store, item_id: str, shot_index: int) -> bool:
    return _shot_row(store, item_id, shot_index) is not None


# --------------------------------------------------------------------------- #
# đối chiếu
# --------------------------------------------------------------------------- #

def missing_terms(command: str, phrase: str) -> list[str]:
    """Từ nội dung của `phrase` không có trong `command`."""
    have = set(terms(command))
    return [t for t in terms(phrase) if t not in have]


def _phrase_covered(command: str, phrase: str) -> bool:
    """Mệnh đề coi như đã được lệnh nhắc nếu phần lớn từ nội dung có mặt.

    Ngưỡng: thiếu dưới 34% từ nội dung. Lệnh được phép diễn đạt lại ("grey mesh
    radiator surface" → "grey mesh radiator"), nhưng không được bỏ một phần ba
    mệnh đề — bỏ xa hơn thì judge sẽ đòi một thứ lệnh chưa hề nêu.

    Mệnh đề không có từ nội dung nào (chữ không phải Latin, hoặc toàn từ nối)
    thì KHÔNG coi là đã nêu: không đối chiếu được thì không được cho qua.
    """
    ts = terms(phrase)
    if not ts:
        return False
    missing = missing_terms(command, phrase)
    return (len(missing) / len(ts)) < 0.34


def must_show_violations(command: str, must_show: list[str]) -> list[dict[str, Any]]:
    """Mục nào của thang chấm KHÔNG được lệnh gen nhắc tới."""
    out: list[dict[str, Any]] = []
    for item in must_show or []:
        item = _norm(item)
        if not item:
            continue
        if _phrase_covered(command, item):
            continue
        out.append({
            "code": "must_show_not_in_command",
            "detail": f'Thang chấm kiểm "{item}" nhưng lệnh gen không nhắc tới.',
            "item": item,
            "missing_terms": missing_terms(command, item),
        })
    return out




_NEGATORS = ("not", "no", "never", "without", "avoid", "avoiding", "instead of",
             "free of", "rather than", "none")


def banned_term_used(command: str, term: str) -> bool:
    """Lệnh có THẬT SỰ đòi cụm bị cấm, hay chỉ đang cấm chính nó?

    Su co 2026-12-05 (lan ba): 775 shot của 6 job bị chấm `banned_term_in_command`
    vì lệnh ghi "Absolutely NOT flat vector cartoon/3D/crayon texture". Đó là câu
    CẤM crayon — đúng ý style lock — nhưng phép kiểm cũ chỉ hỏi "chuỗi con có mặt
    không", nên biến một câu đúng thành một lỗi chặn.

    Luật: cắt lệnh thành mệnh đề. Một mệnh đề chứa cụm bị cấm mà KHÔNG có từ phủ
    định đứng trước nó trong cùng mệnh đề thì mới là đòi. Có phủ định thì bỏ qua.
    """
    low_cmd = str(command or "").lower()
    term_low = str(term or "").lower().strip()
    if not term_low or term_low not in low_cmd:
        return False
    for piece in _NOT_SPLIT.split(low_cmd):
        at = piece.find(term_low)
        if at < 0:
            continue
        before = piece[:at]
        # "not"/"no" phải đứng NGAY TRƯỚC cụm, hoặc mở đầu mệnh đề; "avoid"/
        # "without" được phép cách xa hơn vì chúng chi phối cả mệnh đề.
        tail_words = before.strip().split()
        if not tail_words:
            return True
        near = " ".join(tail_words[-4:])
        if not any(re.search(rf"\b{re.escape(n)}\b", near) for n in _NEGATORS):
            return True
    return False


def not_clauses(command: str, style_lock_version: str | None = None) -> list[str]:
    """Các điều lệnh CẤM — đọc từ chính lệnh, không viết tay lần hai.

    Nhận cả hai cách viết mà lệnh gen thật đang dùng: "NOT open hatch" và
    "no open hatch". Vế "no …" chỉ được nhận khi có từ 2 từ nội dung trở lên,
    để "no point", "no text" không trôi vào thang chấm.
    """
    tail = _tail_after_style(command, style_lock_version)
    out: list[str] = []
    for piece in _NOT_SPLIT.split(tail):
        p = _norm(piece).strip(" -—:")
        low = p.lower()
        if low.startswith("not "):
            p = p[4:].strip(" -—:")
        elif low.startswith("no "):
            p = p[3:].strip(" -—:")
            if not terms(p) or len(p) < 6:
                continue
        else:
            continue
        if 3 <= len(p) <= 80 and p not in out:
            out.append(p)
    return out[:10]


def build(store, item_id: str, shot_index: int,
          command_override: str | None = None) -> dict[str, Any]:
    """Bản hợp đồng đầy đủ của một shot.

    `must_show` ở đây là GIAO của hai tập: mệnh đề đo được từ ảnh thật ∩ mệnh đề
    lệnh gen thật sự nêu. Nhờ vậy judge không bao giờ bị giao một yêu cầu mà lệnh
    gen chưa từng đặt ra — đúng cơ chế đã đẻ ra điểm 0 của shot 1 (thang chấm đòi
    "hai ghế trống", lệnh ghi "thân kín, không cutaway").
    """
    row = _shot_row(store, item_id, shot_index)
    exists = row is not None
    command = (_norm(command_override) if command_override is not None
               else (_norm(row.get("visual_prompt")) if row else ""))
    refs = references_for_shot(store, item_id, shot_index)
    facts = _facts_from_refs(refs)

    usable: list[str] = []
    dropped: list[dict[str, Any]] = []
    for f in facts:
        if _conflicts_with_no_text(f):
            dropped.append({
                "code": "fact_conflicts_with_style",
                "detail": f'Bỏ "{f}" khỏi thang chấm: nhắc tới chữ/ký tự, '
                          "trong khi style block cấm text/letters/numbers.",
                "item": f,
            })
        else:
            usable.append(f)

    covered = [f for f in usable if command and _phrase_covered(command, f)]
    omitted = [f for f in usable if f not in covered]

    violations: list[dict[str, Any]] = [dict(v, blocking=False) for v in dropped]

    def add(code: str, detail: str, blocking: bool = True, **extra: Any) -> None:
        violations.append({"code": code, "detail": detail, "blocking": blocking, **extra})

    slv = _item_style_lock_version(store, item_id)
    profile = resolve_style_profile(slv)
    block = _norm(profile.get("style_block") or "")
    banned_list = profile.get("banned_terms") or []

    # Chưa có hàng `shots` thì không có lệnh để đối chiếu — đó là chuyện của
    # luồng khác, không phải lý do chặn chấm. Chỉ soi khi shot tồn tại thật.
    if exists:
        if not command:
            add("command_missing", "Shot chưa có lệnh gen (visual_prompt rỗng).")
        else:
            if block and block not in command:
                add("style_block_missing",
                    "Lệnh gen không chứa nguyên văn style block — ảnh sẽ trôi "
                    "khỏi style đã khoá.")
            if not command.rstrip().endswith((".", "!", "?")):
                add("command_truncated",
                    "Lệnh gen kết thúc giữa câu (không có dấu chấm) — "
                    f"160 ký tự cuối: …{command[-160:]}")
            for term in banned_list:
                if banned_term_used(command, term):
                    add("banned_term_in_command",
                        f'Lệnh gen đòi cụm bị cấm: "{term}".')
            if refs and "reference" not in command.lower():
                add("reference_uncited",
                    "Shot có ảnh thật nhưng lệnh gen không nhắc tới ảnh tham chiếu.")
            if usable and not covered:
                add("no_fact_in_command",
                    "Lệnh gen không nêu một mệnh đề nào của ảnh thật — "
                    "ảnh thật đang bị bỏ qua hoàn toàn.")
            elif len(usable) >= 3 and len(covered) / len(usable) < 0.34:
                add("low_fact_coverage",
                    f"Lệnh gen chỉ nêu {len(covered)}/{len(usable)} mệnh đề của ảnh "
                    "thật. Ảnh thật đang bị đọc lướt — xem `omitted_facts`.")

        if refs and not usable:
            add("no_facts",
                f"Shot có {len(refs)} ảnh thật nhưng chưa ghi mô tả vật thật "
                "(note) — judge không có căn cứ chấm fidelity. Ảnh vừa thu về "
                f"mang note `{UNVERIFIED_PREFIX} <tiêu đề tìm kiếm>`: viết lại "
                "note thành mô tả HÌNH KHỐI (PATCH /todos/{id}/images/{seq}), "
                "rồi mới dựng lệnh gen.")

    # Mệnh đề bị lệnh bỏ qua: không chặn, nhưng phải thấy được. Đây là chất
    # lượng lệnh, không phải lỗi khớp nối.
    for f in omitted:
        add("fact_omitted",
            f'Lệnh gen không nhắc "{f}" — mệnh đề này bị loại khỏi thang chấm '
            "để judge không đòi điều lệnh chưa đặt ra.", blocking=False, item=f)

    blocking = any(v["blocking"] for v in violations)
    return {
        "version": CONTRACT_VERSION,
        "item_id": item_id,
        "shot_index": int(shot_index),
        "shot_exists": exists,
        "command": command,
        "command_chars": len(command),
        "style_profile": profile["id"],
        "style_block_present": bool(block) and block in command,
        "reference_ids": [r["seq_num"] for r in refs],
        "references": refs,
        "facts": usable,
        "must_show": covered,
        "omitted_facts": omitted,
        "must_not_show": not_clauses(command, slv),
        "violations": violations,
        "blocking_codes": sorted({v["code"] for v in violations if v["blocking"]}),
        "valid": not blocking,
    }


def audit(store, item_id: str) -> dict[str, Any]:
    """Soi toàn bộ shot của một item — dùng trước khi giao việc cho muse."""
    rows = store.query(
        "SELECT index_num FROM shots WHERE item_id=? AND status != 'superseded' "
        "ORDER BY index_num",
        (item_id,),
    )
    shots = [build(store, item_id, int(r["index_num"])) for r in rows]
    bad = [s for s in shots if not s["valid"]]
    return {
        "version": CONTRACT_VERSION,
        "item_id": item_id,
        "shots": shots,
        "valid": not bad,
        "invalid_shots": [s["shot_index"] for s in bad],
        # Chỉ mã CHẶN. `fact_omitted` là chất lượng lệnh, không phải lỗi khớp
        # nối — trộn hai loại vào một danh sách thì không ai biết phải sửa gì.
        "violation_codes": sorted({c for s in bad for c in s["blocking_codes"]}),
        "warning_codes": sorted({
            v["code"] for s in shots for v in s["violations"] if not v["blocking"]
        }),
        "omitted_facts": sum(len(s["omitted_facts"]) for s in shots),
    }


def adoptable(store, item_id: str, shot_index: int,
              candidate: str) -> tuple[bool, list[dict[str, Any]]]:
    """Prompt thực thi có được phép thay lệnh hiện tại không.

    Prompt thực thi thắng (xem `_adopt_used_prompt`) — nhưng chỉ khi nó KHÔNG
    làm lệnh yếu đi. Su co 2026-12-05: một prompt bị công cụ gen cắt ở 932 ký tự
    giữa câu ("…with thumb and four fingers correct") đã được ghi đè thành lệnh
    của bản ghi. Lần gen sau sẽ nhận đúng câu cụt đó.
    """
    cand = _norm(candidate)
    if not cand:
        return False, [{"code": "candidate_empty", "detail": "Prompt rỗng."}]
    current = build(store, item_id, shot_index)

    # Chạy ứng viên qua ĐÚNG bộ kiểm của hợp đồng, không tự đoán lại. Kiểm mỗi
    # dấu chấm cuối câu là không đủ: công cụ gen cắt prompt rồi tự thêm dấu chấm,
    # hoặc bỏ mất câu "Match the reference exactly" — cả hai đều qua được vòng
    # kiểm hời và trở thành lệnh của bản ghi.
    trial = build(store, item_id, shot_index, command_override=cand)
    new_codes = sorted(set(trial["blocking_codes"]) - set(current["blocking_codes"]))
    if new_codes:
        return False, [{
            "code": "candidate_fails_contract",
            "detail": "Prompt thực thi không đạt hợp đồng (" + ", ".join(new_codes) + ").",
            "codes": new_codes,
        }]

    lost = [
        f for f in current["must_show"]
        if _phrase_covered(current["command"], f) and not _phrase_covered(cand, f)
    ]
    if lost:
        return False, [{
            "code": "candidate_loses_facts",
            "detail": "Prompt thực thi bỏ mất mệnh đề mà lệnh cũ đã nêu: "
                      + "; ".join(lost[:3]),
            "lost": lost,
        }]
    return True, []
