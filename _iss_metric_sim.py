"""So sánh chỉ số hình ảnh trước/sau khi sửa 12 lệnh gen.

Không sửa gì trên VPS — chỉ đọc `_iss_shots.json` (bản đang chạy) và chồng
12 thân cảnh mới lên, rồi tính đúng các chỉ số mà `production_standard.yaml`
bắt buộc. Mục đích: chắc chắn sửa nội dung không làm trượt chỉ số định dạng.
"""
import json
import re

import _iss_narr_fix as F

_SIZE = {
    "wide": r"\bwide\b|\bestablishing\b|\bextreme wide\b|\baerial\b|\boverhead\b",
    "medium": r"\bmedium shot\b|\bmedium\b|\bthree-quarter\b|\bwaist\b",
    "close": r"\bclose[- ]?up\b|\bclose detail\b|\binsert shot\b|\bmacro\b|\bdetail shot\b",
}
CUT = (r"cutaway|cross[- ]?section|exploded|see[- ]?through|transparent|inside the|"
       r"cut open|schematic|blueprint")
PEOPLE = (r"\b(astronaut|crew|cosmonaut|person|people|man|woman|engineer|"
          r"technician|locals|operator|workers|dj)\b")
PALETTE = r"([a-z][a-z \-]{3,40}palette)"
CAM = r"camera:\s*([a-z0-9 \-]+)"
CAM_KEYS = ("static", "push-in", "pull-out", "drift", "handheld", "whip", "zoom", "rack")


def size_of(p):
    low = p.lower()
    for k in ("close", "medium", "wide"):
        if re.search(_SIZE[k], low):
            return k
    return "unknown"


def cam_of(p):
    m = re.search(CAM, p.lower())
    if not m:
        return "none"
    raw = m.group(1)
    for k in CAM_KEYS:
        if k in raw:
            return k
    return raw.strip()[:20] or "none"


def stats(mapping, order):
    vals = [mapping[i] for i in order]
    n = len(vals)
    sizes = [size_of(v) for v in vals]
    cams = [cam_of(v) for v in vals]
    pal = {x.lower() for v in vals for x in re.findall(PALETTE, v.lower())}
    return {
        "wide": round(sizes.count("wide") / n, 3),
        "close": round(sizes.count("close") / n, 3),
        "static": round(cams.count("static") / n, 3),
        "palettes": len(pal),
        "cutaway": round(sum(1 for v in vals if re.search(CUT, v.lower())) / n, 3),
        "people": round(sum(1 for v in vals if re.search(PEOPLE, v.lower())) / n, 3),
        "no_camera": sum(1 for c in cams if c == "none"),
    }


def main():
    d = json.load(open("_iss_shots.json"))
    order = [s["index_num"] for s in d]
    live = {s["index_num"]: s["visual_prompt"] for s in d}
    new = dict(live)
    for n in F.OVERRIDE:
        new[n] = F.composed(n)
    a, b = stats(live, order), stats(new, order)
    lim = {"wide": (0.30, "<="), "close": (0.25, ">="), "static": (0.15, ">="),
           "palettes": (4, ">="), "cutaway": (0.08, ">="), "people": (0.15, ">=")}
    for k in a:
        if k not in lim:
            print(f"{k:9} {a[k]} -> {b[k]}")
            continue
        v, op = lim[k]
        ok = b[k] <= v if op == "<=" else b[k] >= v
        delta = "" if a[k] == b[k] else f"  ({a[k]} -> {b[k]})"
        print(f"{k:9} {b[k]:<6} {op}{v:<5} {'PASS' if ok else 'FAIL'}{delta}")


if __name__ == "__main__":
    main()
