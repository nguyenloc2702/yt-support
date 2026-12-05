"""ISS v7 — sửa các lệnh gen TỰ CHẶN mình dưới ngưỡng 95.

Bằng chứng từ chính phiếu chấm (không phải suy đoán):

  * shot 3 — 87 và 94, cả hai phiếu nói cùng một câu: "narration is
    crew-centred ('Nobody left. Not one person') and the frame shows no crew".
    Lệnh gen ghi "no person anywhere in the frame".  Hợp đồng biến câu đó
    thành `must_not_show` = ["person anywhere in the frame", ...] — tức là
    judge bị DẶN ĐỪNG tìm người, trong khi lời thoại nói về đúng chuyện con
    người ở lại. Shot này không có cách nào đạt 95, vẽ đẹp đến đâu cũng vậy.
  * shot 4 — 81/83/86/89/95, cả bốn phiếu yếu nói cùng một câu: "the station
    shows no fire, smoke or breakup at all, so 'will catch fire over the
    Pacific' is entirely absent". Lệnh gen ghi "no fire, no flames, no smoke
    yet" ⇒ `must_not_show` = ["flames", "smoke yet"].

Cơ chế: `service_contract.not_clauses()` đọc mọi vế "NOT …" / "no …" trong
lệnh gen và đưa nguyên văn vào `must_not_show`. Câu phủ định nào mâu thuẫn với
lời thoại thì biến thành trần điểm. Đây là lỗi nội dung lệnh, không phải lỗi
của muse, và cũng không phải lỗi của thang chấm.

Nguyên tắc sửa: giữ phủ định để chống lỗi thật (chữ trên hình, watermark,
sai vật thể, ra ảnh thật), bỏ phủ định chống lại chính lời thoại.

Mười hai shot:
   1  người thứ 5 quay mặt về phía camera (judge: "faces the camera instead of
      the hatch"), người thứ 2 "one foot pushing off a rack" bị đọc thành đứng
      trên sàn (judge: "crouches with feet planted as if under gravity")
   3  bỏ "no person anywhere", dựng cảnh phi hành đoàn Ở LẠI
   4  bỏ "no fire/flames/smoke yet", dựng lúc ngọn lửa vừa bén
   6  bỏ "NOT a person" — lời thoại nói "one last crew saying goodbye"
   7  "This is the International Space Station" mà lệnh gen chỉ có một chấm sáng
   9  lời thoại là Zarya một mình, lệnh gen lại là bệ phóng đóng băng
  12  lời thoại là tốc độ / mười sáu lần mặt trời mọc, lệnh gen là đường cao tốc
  19  lệnh gen cấm "a round window" trong khi Cupola có đúng một ô tròn ở giữa
  25  "He missed the ground" mà lệnh gen cấm luôn Trái Đất trong ô cửa
  42  "twenty-two fire at once" mà lệnh gen vẽ bốn vệt lửa và cấm chữ "fire"
  57  Esperance bị phạt vì xả rác — lệnh gen là phố trống không có mảnh rác
  70  "only two stations fly. This one, and China's Tiangong" mà lệnh gen cấm ISS

Chạy trên VPS:  python3 _iss_narr_fix.py --dry | --apply
"""
from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.request

import _iss_prompts_all as P
import _iss_refs_plan as R

BASE = "http://127.0.0.1:8090"
ITEM = P.ITEM

# ------------------------------------------------------- dựng lại toàn thân
OVERRIDE: dict[int, str] = {}

# shot 1 — ba câu judge chỉ đích danh, sửa tại chỗ trên bản đang chạy:
#   * "one crewman crouches with feet planted on the floor rails as if under
#     gravity"  ⇐ "one foot pushing off a rack"
#   * "the flag-patched commander faces the camera instead of the hatch"
#     ⇐ "head turned back toward the crew"
#   * lệnh gen cũ không có ký hiệu camera ⇒ bộ đếm đọc là "none"
OVERRIDE[1] = (
    "Medium shot inside a dim ISS module at night, deep blue night shadows, "
    "exactly five astronauts drifting in a loose line toward a round docking "
    "hatch, no sixth person anywhere. The module is a cylinder lined on every "
    "side — walls, ceiling and floor — with square equipment racks with plain "
    "blank faces, blue handrails and white stowage bags; loose cable bundles "
    "loop and tie between the racks. At the far end the module narrows into a "
    "cone bulkhead with one round hatch: a closed solid round hatch door with a "
    "central hub and bolts around its rim, two short red warning strip lights on "
    "the rim casting a hard red glow, not a glowing ring, not an open doorway. "
    "Person 1, nearest the camera at lower left, seen from behind in "
    "three-quarter back view, the flight engineer: a woman with dark hair tied "
    "back in a ponytail, blue flight suit with sleeves rolled to the elbow, a "
    "wide orange stripe over her right shoulder running down her back to the "
    "belt, a small silver watch clearly visible on her left wrist, carrying a "
    "white helmet against her left hip, nobody wearing a helmet. Person 2 upper "
    "left gripping a blue handrail with one hand, body angled, both feet clear "
    "of every surface, drifting free. Person 3 center drifting toward the hatch "
    "at a slight angle. Person 4 lower right floating weightless in mid-air "
    "above the floor panels at a slight diagonal angle toward the hatch, knees "
    "softly bent and relaxed, both feet free in the air touching nothing. "
    "Person 5 at the hatch, floating in front of the closed hatch door inside "
    "the module, his whole body visible: the commander, a man in his fifties "
    "with short grey hair and a close-trimmed grey beard, blue flight suit, US "
    "flag patch on his left upper arm and a blank black tag on his left chest, "
    "seen from behind at three-quarter back view, facing the hatch, his face not "
    "visible, a thin scar over his right eyebrow. Nobody is standing and no foot "
    "is planted on the floor; every body floats free. All hands relaxed with "
    "fingers together, no close-up hands. One small warm practical lamp glow at "
    "the upper left racks, overall dark night mood, shallow focus holding the "
    "hatch and commander sharp, foreground softly blurred. Camera: static. "
    "NOT a smooth metal corridor, NOT a cutaway, NOT a bank-vault door, "
    "NOT a sci-fi portal, no readable labels, no control-panel text."
)

OVERRIDE[3] = (
    # Chủ thể đứng ĐẦU câu, ngay sau style block. Lần trước phi hành đoàn nằm
    # sau 450 ký tự tả cửa hatch, và muse-06 vẽ ra đúng cái cửa trống — phiếu
    # chấm nói "no crew visible, so the beat is only symbolic, not shown".
    "Medium shot — three crew members are still aboard and none of them is "
    "leaving: nearest "
    "the camera, seen from behind, a woman in a blue flight suit with a wide "
    "orange stripe over her right shoulder passes the open hatch with her back "
    "to it, one hand on a blue handrail, both feet clear of every surface; "
    "further down the module two more crew in blue flight suits drift among "
    "square equipment racks, one folding a white stowage bag, one reading a "
    "checklist. They are inside a cold blue-white ISS module two hours after "
    "the evacuation order was lifted, and the escape route stands open beside "
    "them: at the far end of the module the round hatch door is hinged at the "
    "left rim and has swung inward about forty degrees, away from the camera, "
    "so the disc overlaps the opening and blocks its left half, leaving only a "
    "crescent of warm amber light spilling through onto the cold wall, dust "
    "motes drifting in the beam, and that crescent is empty. "
    "Camera: static. NOT a crowd, NOT a lit exterior, NOT a fully open hatch, "
    "NOT a fully closed hatch, NOT a person inside the hatch opening."
)

OVERRIDE[4] = (
    "Wide establishing shot of the International Space Station crossing the "
    "Pacific Ocean at orbital dawn, seen almost straight-on from the front: one "
    "straight horizontal truss runs level across the middle of the station, "
    "exactly eight solar array wings in four pairs, two pairs at the left end of "
    "the truss extending up and down and two pairs at the right end extending up "
    "and down, the wings dark navy blue with thin pale frames and grid lines. "
    "The pressurised modules are clustered at the centre of the truss, white and "
    "cylindrical, with a short stack of modules hanging below the centre and two "
    "small blue panels on the lower stack. Below the station the terminator line "
    "crosses the frame: deep blue Pacific water broken by one large white "
    "cyclone swirl and a scatter of small closed cloud cells, a thin band of "
    "sunrise orange glowing on the limb, black space with faint stars above. "
    "The burn has only just begun and the station is still whole and still "
    "recognisable: a thin white-hot shock front is building along the leading "
    "edges of the truss and along the leading edge of every solar wing, the hull "
    "glows dull orange at its seams, and a faint haze of ionised air trails "
    "behind the station. Camera: static. NOT a diagram, NOT a schematic, "
    "NOT labelled parts, no leader lines, no annotations, no land anywhere."
)

OVERRIDE[6] = (
    "Medium shot in a long dark assembly hangar at night, one white capsule "
    "sitting under a single hard work light, deep shadow either side, faint haze "
    "in the beam, cable runs on a concrete floor, a gantry rail crossing the "
    "background. Five crew members in blue flight suits stand in a loose "
    "half-circle at the capsule's open hatch, seen from behind and from the side "
    "so no face is visible, one with a palm flat on the white hull, heads "
    "lowered, saying goodbye; their flight bags sit on the floor beside them. "
    "Camera: static. NOT a crowd, no signage, no text on the capsule."
)

OVERRIDE[7] = (
    "Wide establishing shot of the whole International Space Station filling the "
    "frame at orbital sunrise, seen from slightly above and in front: one "
    "straight horizontal truss runs level across the frame with exactly eight "
    "solar array wings in four pairs, two pairs at each end extending up and "
    "down, the wings dark navy blue with thin pale frames; the white cylindrical "
    "pressurised modules are clustered at the centre of the truss with a short "
    "stack hanging below it. The sun has just crested Earth's limb behind the "
    "station and flares through the gaps in the truss, rimming every wing in "
    "hard white light; Earth's blue curve and a thin bright atmosphere line run "
    "along the bottom of the frame, black space above. Camera: slow drift left. "
    "NOT a diagram, no orbit lines, no labels, no text."
)

OVERRIDE[9] = (
    "Medium shot of a single small white cylindrical space station module alone "
    "in orbit at dawn, one short dark solar panel extending from each side on a "
    "slender arm, no other structure anywhere near it, its sunlit side warm "
    "white and its shadowed side deep blue, the sun just cresting Earth's limb "
    "behind it as a thin white-hot line, black space all around and the dark "
    "curve of Earth below. Camera: slow push-in. NOT a rocket, NOT a launch pad, "
    "NOT a finished station, no lettering on the module."
)

OVERRIDE[12] = (
    "Insert shot from orbit at the terminator, the sun breaking over Earth's "
    "limb as a hard white flare right beside the station's truss, the solar "
    "wings catching the first light while the modules behind them are still in "
    "deep blue shadow, the planet below half in night with a scatter of city "
    "lights and half in day, a thin bright arc of atmosphere along the curve. "
    "Camera: slow drift right. NOT a low-altitude flyover, no buildings in the "
    "foreground, no text."
)

OVERRIDE[19] = (
    "Medium shot inside the Cupola, seven panes of glass: six trapezoid panes "
    "arranged around one large round central pane, the frames black with rows of "
    "bolt heads, Earth's blue curve and cloud deck filling every pane, an "
    "astronaut's silhouette from behind with one hand on the frame, soft cool "
    "light on the interior walls. Camera: slow push-in. NOT a bare face, "
    "NOT a square window, no text."
)

OVERRIDE[25] = (
    "Medium shot of one astronaut alone in the docking module, helmet off, "
    "clipped to a wall handrail and looking out of a small round porthole at a "
    "thin sliver of blue Earth and white cloud along its lower edge, the module "
    "long and empty behind him, a single strip light overhead. "
    "Camera: slow push-in. NOT a crowd, no text."
)

OVERRIDE[42] = (
    "Close detail of a 3D exploded view of the thruster cluster, forty-six small "
    "nozzles arranged in concentric rings and floating apart from the manifold, "
    "twenty-two of them firing together as a ring of twenty-two separate white "
    "plumes fanning outward and merging into one soft bloom at the rim, the "
    "other twenty-four dark and cold, the metal around the firing nozzles "
    "glowing faint orange, black space beyond. Camera: static. "
    "NOT an explosion, NOT flames, NOT smoke, NOT a flat technical drawing, "
    "no text, no letters, no numbers."
)

OVERRIDE[57] = (
    "Medium shot of a small outback town's main street at midday, corrugated "
    "iron awnings, one parked utility truck, dust on the road, hard overhead "
    "sun. In the foreground a blackened piece of torn metal debris lies in the "
    "red dust at the edge of the road, still faintly scorched, and two locals in "
    "work shirts stand over it looking down at it. Camera: slow push-in. "
    "NOT a city, NOT a crowd, no shop signs with legible text."
)

OVERRIDE[70] = (
    "Medium shot of the Tiangong station in orbit, the T-shape of core and two "
    "lab modules with its solar wings spread, Earth's cloud deck below, hard "
    "sunlight from the upper left; far below and behind it the International "
    "Space Station shows as a small bright cross of truss and eight wings, both "
    "stations in the same frame, Tiangong large and dominant. "
    "Camera: slow push-in. NOT a diagram, no text."
)


CHAPTERS = [
    (1, 15, "Cold blue-white palette"),
    (16, 30, "Steel grey and pale gold palette"),
    (31, 45, "Warm tungsten and brass palette"),
    (46, 60, "Rust orange and ash palette"),
    (61, 75, "Deep ocean teal palette"),
    (76, 82, "Pale dawn rose palette"),
]
_CAM = re.compile(r"\bCamera (?!:)([^.]*?)\.")


def palette(shot: int) -> str:
    for lo, hi, name in CHAPTERS:
        if lo <= shot <= hi:
            return name + "."
    return CHAPTERS[0][2] + "."


def body(shot: int) -> str:
    """Thân cảnh sau khi sửa — dùng nguyên văn P.SHOTS nếu không có gì đổi."""
    if shot in OVERRIDE:
        return OVERRIDE[shot]
    return _CAM.sub(lambda m: f"Camera: {m.group(1).strip()}.", P.SHOTS[shot])


def composed(shot: int) -> str:
    tail = f" Match the reference: {R.clauses(shot)}." if shot in R.PLAN else ""
    return f"{palette(shot)} {P.STYLE} {body(shot)}{tail}"


def main() -> None:
    apply = "--apply" in sys.argv
    shots = sorted(OVERRIDE)
    bad = 0
    for shot in shots:
        cmd = composed(shot)
        codes = []
        if P.STYLE not in cmd:
            codes.append("style_block_missing")
        if "camera:" not in cmd.lower():
            codes.append("no_camera_notation")
        if not cmd.rstrip().endswith((".", "!", "?")):
            codes.append("truncated")
        low = cmd.lower()
        for t in ("soft gradient", "rounded cheerful", "crayon", "hand-drawn",
                  "watercolor"):
            if t in low:
                codes.append(f"banned:{t}")
        if codes:
            bad += 1
            print(f"shot {shot:2}: {codes}")
            continue
        if not apply:
            print(f"shot {shot:2}: ok  {len(cmd)} chars")
            continue
        req = urllib.request.Request(
            f"{BASE}/api/v1/todos/{ITEM}/shots/{shot}/prompt",
            data=json.dumps({"visual_prompt": cmd}).encode(),
            headers={"Content-Type": "application/json"}, method="PATCH")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                payload = json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            print(f"shot {shot:2}: PATCH FAILED {exc.code} {exc.read()[:200]!r}")
            bad += 1
            continue
        # Endpoint trả thẳng đối tượng hợp đồng, không bọc trong "contract".
        ct = payload if (payload or {}).get("version") else (payload or {}).get("contract") or {}
        flag = "ok" if ct.get("valid") else f"INVALID {ct.get('blocking_codes')}"
        print(f"shot {shot:2}: {flag}  not={ct.get('must_not_show')}")
        if not ct.get("valid"):
            bad += 1
    print(f"\n{len(shots)} shots, {bad} lỗi")
    raise SystemExit(1 if bad else 0)


if __name__ == "__main__":
    main()
