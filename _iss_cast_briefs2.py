"""ISS v7 — brief nhân vật: từ "một tư thế" sang "phiếu xoay vòng".

Vấn đề đo được: cả ba phiếu vừa vẽ (commander v4, flight_engineer v3) chỉ có
MỘT tư thế nhìn thẳng. Nhưng shot 1 yêu cầu thấy lưng người kỹ sư ("seen from
behind in three-quarter back view... a wide orange stripe over her right
shoulder running down her back to the belt"). Không có ảnh lưng thì người vẽ
keyframe phải TỰ NGHĨ ra cái lưng — và mỗi shot sẽ nghĩ một kiểu. Đó đúng là
kiểu lỗi mà `CHARACTER_CODES` gọi là MISSING_SIGNATURE / IDENTITY_DRIFT.

Phiếu xoay vòng (turnaround sheet) là cách các xưởng hoạt hình vẫn làm: cùng
một người, bốn tư thế, cùng tỉ lệ, cùng ánh sáng, trên một khung. Có nó thì
mọi góc máy đều có căn cứ.

Kèm theo, vá hai chỗ brief cũ nói khác lệnh gen:
  * commander — lệnh gen tả "a blank black tag on his left chest", brief không
    có ⇒ người vẽ bỏ qua, keyframe thiếu dấu hiệu nhận dạng.
  * flight_engineer — brief chỉ nói "an orange shoulder stripe". Shot 1 tả nó
    chạy "down her back to the belt". Phải nói rõ là chạy CẢ trước lẫn sau,
    nếu không thì mặt trước có sọc, mặt sau trơn.

Chạy trên VPS:  python3 _iss_cast_briefs2.py --dry | --apply
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time

DB = "/opt/video-system/data/video_system.sqlite3"
ITEM = "itm_2cae6528d496"

LAYOUT = (
    " SHEET LAYOUT: one wide 16:9 character sheet on a plain neutral grey studio "
    "backdrop, the same person repeated four times at identical scale in a single "
    "row, left to right — full-body front view, full-body three-quarter front "
    "view, full-body back view, full-body profile view. Neutral standing pose, "
    "arms relaxed at the sides, feet slightly apart, head level, expression "
    "neutral, whole body in frame head to boots in every view. The same soft even "
    "key light on all four, no dramatic shadows, no colour shift between views. "
    "Along the bottom edge a small detail strip: {details}. "
    "no text, no letters, no numbers, no watermark, no labels."
)

PROPORTION = (
    " REALISTIC ADULT PROPORTIONS: head one seventh of the total height, adult "
    "shoulder width, arms reaching mid-thigh, normal leg length — not a "
    "caricature, not chibi, not a child, not a toy figurine. Stylized 3D film "
    "character: matte fabric with visible weave, subsurface skin shading, "
    "believable weight."
)

BRIEFS = {
    "commander": (
        "Mission commander, man in his fifties, short grey hair, close-trimmed "
        "grey beard, blue NASA flight suit with a US flag patch on the left upper "
        "arm and a blank black rectangular tag on the left chest, calm and "
        "deliberate, usually seen in three-quarter view. Distinctive: a thin pale "
        "scar over the right eyebrow."
        + LAYOUT.format(
            details="a close crop of the face showing the scar over the right "
                    "eyebrow, and a close crop of the left arm showing the flag "
                    "patch and the blank black chest tag")
        + PROPORTION
    ),
    "cosmonaut": (
        "Russian cosmonaut, man in his forties, close-cropped dark hair, white "
        "Orlan EVA suit with red trim on the collar and cuffs and a red chest "
        "tag, gold-mirrored visor on the helmet, the white life-support backpack "
        "on his back, methodical and unhurried. Distinctive: a broad flat nose "
        "and a heavy brow."
        + LAYOUT.format(
            details="a close crop of the helmet with the gold visor mirroring the "
                    "station, and a close crop of the backpack and its straps")
        + PROPORTION
    ),
    "flight_engineer": (
        "Flight engineer, woman in her thirties, dark hair tied back in a "
        "ponytail, blue NASA flight suit with sleeves rolled to the elbow and a "
        "wide orange stripe running over her right shoulder and continuing down "
        "both the front of the chest and the back to the belt, so the stripe is "
        "visible from every angle, a small silver watch on her left wrist worn "
        "over the sleeve, quick and precise with her hands, usually seen working. "
        "Distinctive: a small mole on the left cheek."
        + LAYOUT.format(
            details="a close crop of the watch on the left wrist, and a close "
                    "crop of the orange shoulder stripe seen from the back")
        + PROPORTION
    ),
}


def main() -> None:
    apply = "--apply" in sys.argv
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    now = time.time()
    for name, brief in BRIEFS.items():
        row = c.execute(
            "SELECT id, version, status, sheet_round, length(brief) blen "
            "FROM character_sheets WHERE item_id=? AND name=? "
            "ORDER BY version DESC LIMIT 1", (ITEM, name)).fetchone()
        if not row:
            print(f"{name}: không có sheet")
            continue
        print(f"{name}: v{row['version']} {row['status']} brief {row['blen']} "
              f"-> {len(brief)} chars")
        if not apply:
            continue
        c.execute("UPDATE character_sheets SET brief=? WHERE id=?",
                  (brief, row["id"]))
        if row["status"] == "pending_review":
            # Đang chờ duyệt mà brief đã khác ⇒ phiếu đó không còn là phiếu của
            # brief này. Hạ xuống rejected để dispatch vẽ lại, bump vòng.
            c.execute(
                "UPDATE character_sheets SET status='rejected', approved_by=NULL, "
                "approved_at=NULL, sheet_round=sheet_round+1, "
                "reject_count=reject_count+1 WHERE id=?", (row["id"],))
            print(f"  -> rejected, round {row['sheet_round']} -> "
                  f"{row['sheet_round'] + 1}")
        elif row["status"] == "approved":
            c.execute(
                "UPDATE character_sheets SET status='rejected', approved_by=NULL, "
                "approved_at=NULL, sheet_round=sheet_round+1, "
                "reject_count=reject_count+1 WHERE id=?", (row["id"],))
            print("  -> approved cũng phải hạ: brief đổi thì phiếu không còn khớp")
        c.execute("UPDATE character_reviews SET stale=1 WHERE item_id=? "
                  "AND character_name=? AND stale=0", (ITEM, name))
        c.execute(
            "INSERT INTO events (id, item_id, shot_id, type, actor, "
            "payload_json, at) VALUES (?,?,?,?,?,?,?)",
            (f"evt_{int(now * 1000)}_{name}", ITEM, None,
             "character.brief_turnaround", "owner",
             json.dumps({"character": name,
                         "note": "brief chuyển sang phiếu xoay vòng 4 tư thế"},
                        ensure_ascii=False), now))
    if apply:
        c.commit()
        print("đã ghi")


if __name__ == "__main__":
    main()
