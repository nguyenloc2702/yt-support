"""Muse worker — ghé thăm (heartbeat) và xin việc, bằng token chứ không bằng Chrome.

Hai chế độ, cố ý tách rời vì chúng có hậu quả khác nhau:

    # 1. Ghé thăm: báo còn sống + xem có gì. KHÔNG giữ việc.
    python tools/muse_agent.py --base https://vidfac.gacdero.vn --code 123456

    # 2. Nhận đúng MỘT việc rồi in ra cho agent làm (claim + lease).
    python tools/muse_agent.py --base https://vidfac.gacdero.vn --code 123456 --take --json

Vì sao phải tách: `GET /work/next` claim ngay khi trả. Một con chỉ muốn xem
"có gì không" mà gọi nó sẽ giữ một signal 15 phút rồi bỏ đi — đúng vết tích
còn trên prod (2 signal bị muse-01/muse-05 giữ rồi biến mất). `POST /muse/visit`
đọc mà không claim.

Vì sao KHÔNG tự ack preflight: ack nghĩa là "tôi đã đọc SOP + contract + gate +
rubric". Tự ack hộ agent là dạy nó bỏ qua đúng thứ cổng đó canh. Worker chỉ in
ra cần đọc gì; đọc là việc của agent.

Mã 6 số chỉ dùng để đổi token (30 ngày). Token cache ở ~/.muse/tokens/<code>.json
mode 0600 — chạy lại không phải đăng nhập lại.
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

TOKEN_TTL_SLACK_SEC = 3600  # đăng nhập lại sớm 1 giờ trước khi token chết


# --------------------------------------------------------------------------- #
# HTTP tối giản — chỉ stdlib, chạy được cả trên VPS lẫn máy dev
# --------------------------------------------------------------------------- #
class Http:
    def __init__(self, base: str, token: str | None = None, timeout: float = 25.0):
        self.base = base.rstrip("/")
        self.token = token
        self.timeout = timeout

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        url = self.base + path
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read().decode("utf-8", "replace")
                return r.status, _json_or(raw)
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            return e.code, _json_or(raw)
        except urllib.error.URLError as e:
            return 0, {"ok": False, "error": {"code": "unreachable", "message": str(e.reason)}}


def _json_or(raw: str) -> dict:
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"data": parsed}
    except Exception:  # noqa: BLE001 — HTML lỗi của proxy vẫn phải đọc được
        return {"ok": False, "error": {"code": "non_json", "message": raw[:300]}}


# --------------------------------------------------------------------------- #
# Token cache
# --------------------------------------------------------------------------- #
def _state_dir() -> Path:
    for d in (Path.home() / ".muse" / "tokens", Path("/tmp/muse-tokens")):
        try:
            d.mkdir(parents=True, exist_ok=True)
            probe = d / ".w"
            probe.write_text("", encoding="utf-8")
            probe.unlink()
            return d
        except OSError:
            continue
    raise SystemExit("khong ghi duoc thu muc token (~/.muse/tokens hoac /tmp/muse-tokens)")


def _cache_path(code: str) -> Path:
    return _state_dir() / f"code-{code}.json"


def _load_cached(code: str, base: str) -> str | None:
    f = _cache_path(code)
    if not f.is_file():
        return None
    try:
        blob = json.loads(f.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if blob.get("base") != base:
        return None  # token của server khác thì vô nghĩa
    exp = float(blob.get("expires_at") or 0)
    if exp - TOKEN_TTL_SLACK_SEC <= time.time():
        return None
    return blob.get("token")


def _save_cached(code: str, base: str, token: str, ttl_sec: float) -> None:
    f = _cache_path(code)
    f.write_text(json.dumps({
        "base": base, "token": token, "expires_at": time.time() + ttl_sec,
    }), encoding="utf-8")
    try:
        f.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# Worker
# --------------------------------------------------------------------------- #
class Muse:
    def __init__(self, base: str, code: str, label: str = "") -> None:
        self.base = base.rstrip("/")
        self.code = code
        self.label = label or code
        self.identity = "?"
        self.scope = "?"
        self.http = Http(self.base)

    # -- đăng nhập ---------------------------------------------------------- #
    def login(self, force: bool = False) -> bool:
        token = None if force else _load_cached(self.code, self.base)
        if token:
            self.http.token = token
            status, body = self.http.call("GET", "/api/v1/muse/visit")
            if status == 200:
                self.identity = body.get("identity", "?")
                return True
        status, body = self.http.call("POST", "/api/v1/auth/login", {"code": self.code})
        if status != 200 or not body.get("token"):
            err = (body.get("error") or {}).get("message") or str(body)[:160]
            print(f"[{self.label}] đăng nhập hỏng ({status}): {err}", file=sys.stderr)
            return False
        self.http.token = body["token"]
        self.identity = body.get("identity", "?")
        self.scope = body.get("scope", "?")
        _save_cached(self.code, self.base, body["token"], float(body.get("expires_in_sec") or 0))
        return True

    # -- ghé thăm ----------------------------------------------------------- #
    def visit(self, note: str | None = None) -> tuple[int, dict]:
        body = {"note": note} if note else {}
        status, snap = self.http.call("POST", "/api/v1/muse/visit", body)
        if status == 401:
            self.login(force=True)
            status, snap = self.http.call("POST", "/api/v1/muse/visit", body)
        return status, snap

    # -- nhận việc ---------------------------------------------------------- #
    def take(self) -> tuple[int, dict]:
        status, work = self.http.call("GET", "/api/v1/work/next")
        if status == 401:
            self.login(force=True)
            status, work = self.http.call("GET", "/api/v1/work/next")
        return status, work

    def preflight(self) -> dict:
        status, st = self.http.call("GET", "/api/v1/muse/preflight")
        if status != 200:
            return {"ok": False, "missing": [], "error": (st.get("error") or {}).get("code")}
        return st


# --------------------------------------------------------------------------- #
# In kết quả
# --------------------------------------------------------------------------- #
def _fmt_visit(label: str, snap: dict) -> str:
    verdict = snap.get("verdict") or "?"
    nxt = snap.get("next_action") or {}
    hold = (snap.get("holdings") or {}).get("total", 0)
    kind = nxt.get("kind") or "-"
    n = nxt.get("available", 0) if nxt else 0
    pre = snap.get("presence") or {}
    state = pre.get("state") if isinstance(pre, dict) else None
    return (f"{label:<12} {str(snap.get('identity')):<14} {verdict:<20} "
            f"việc={snap.get('available_total', 0):<4} kế tiếp={kind}({n}) "
            f"đang_giữ={hold} state={state or '-'}")


def _print_sources(snap: dict) -> None:
    rows = [s for s in (snap.get("sources") or []) if s.get("available")]
    if not rows:
        print("  (mọi nguồn việc đều 0)")
        return
    for s in rows:
        gate = f" [chặn: {s['gated_by']}]" if s.get("gated_by") else ""
        print(f"  {s['kind']:<22} {s['available']:>4}  → {s['how'][:70]}{gate}")


# --------------------------------------------------------------------------- #
def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    p = argparse.ArgumentParser(description="Muse worker: ghé thăm + xin việc")
    p.add_argument("--base", required=True, help="URL API, vd https://vidfac.gacdero.vn")
    p.add_argument("--code", action="append", required=True,
                   help="mã 6 số của muse; lặp lại để chạy nhiều danh tính")
    p.add_argument("--interval", type=float, default=0.0,
                   help="giây giữa các vòng ghé thăm (0 = một vòng rồi thoát)")
    p.add_argument("--take", action="store_true",
                   help="nhận đúng MỘT việc rồi in ra (claim + lease). Cần preflight đã ack.")
    p.add_argument("--note", help="ghi chú hiện trên dashboard")
    p.add_argument("--json", action="store_true", help="in JSON thay vì bảng")
    args = p.parse_args()

    muses = [Muse(args.base, c) for c in args.code]
    for m in muses:
        if not m.login():
            return 2

    if args.take:
        # Nhận việc mà chưa đọc SOP là nhận việc mù. Nói thẳng ra thay vì ack hộ.
        for m in muses:
            st = m.preflight()
            if not st.get("ok"):
                missing = ", ".join(st.get("missing") or []) or "-"
                print(f"[{m.identity}] preflight CHƯA xong: {missing}", file=sys.stderr)
                print("Đọc các tài liệu trong GET /api/v1/muse/preflight rồi POST ack.",
                      file=sys.stderr)
                print(f"  report_line: {st.get('report_line')}", file=sys.stderr)
                return 3

    round_no = 0
    while True:
        round_no += 1
        out = []
        for m in muses:
            status, snap = m.visit(note=args.note)
            if status != 200:
                out.append({"identity": m.identity, "ok": False, "http": status,
                            "error": (snap.get("error") or {}).get("message")})
                continue
            snap["ok"] = True
            if args.take and snap.get("verdict") == "work_available":
                w_status, work = m.take()
                snap["taken"] = {"http": w_status, "work": work}
            out.append(snap)

        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=1))
        else:
            print(f"--- vòng {round_no} ---")
            for snap in out:
                if not snap.get("ok"):
                    print(f"  FAIL {snap.get('identity')}: {snap.get('error')}")
                    continue
                print("  " + _fmt_visit(snap.get("identity") or "?", snap))
                _print_sources(snap)
                if snap.get("advice"):
                    print(f"    → {snap['advice']}")
                taken = snap.get("taken")
                if taken:
                    print(f"    ĐÃ NHẬN (http {taken['http']}):")
                    print(json.dumps(taken["work"], ensure_ascii=False, indent=2))

        if args.take:
            return 0
        if not args.interval:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
