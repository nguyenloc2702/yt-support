#!/usr/bin/env python3
"""muse_admin.py — quan ly danh tinh muse khong can Chrome profile.

Van de: moi muse hien la mot Chrome profile dang nhap bang ma 6 so. Ma 6 so
chi la giay vao cua: `POST /api/v1/auth/login` doi no lay mot token HMAC song
30 ngay (`SESSION_TTL_SEC`). Token do mang san identity + scope, nen tu do
KHONG can cookie, KHONG can trinh duyet — chi can header
`Authorization: Bearer <token>`.

Tool nay lam 3 viec:
  1. doi ma 6 so -> token 30 ngay, cache tren dia (0600), tu dang nhap lai
     khi token het han.
  2. gui request thay cho muse: whoami / next / score.
  3. nhin ca doi: ai con song, ai chua tung dang nhap, ai nen thu hoi.

Vi du:
    python3 tools/muse_admin.py fleet
    python3 tools/muse_admin.py login muse-01
    python3 tools/muse_admin.py token muse-01        # dan vao prompt agent
    python3 tools/muse_admin.py next muse-01
    python3 tools/muse_admin.py score muse-01 bgt_xxx --file score.json
    python3 tools/muse_admin.py prune --days 14      # dry-run

Khong can thu vien ngoai: chi stdlib, de chay duoc ca tren VPS lan may dev.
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

DEFAULT_BASE = os.environ.get("VIDFAC_BASE", "https://vidfac.gacdero.vn")
STATE_DIRS = [
    Path("/etc/muse/tokens"),
    Path.home() / ".muse" / "tokens",
]
CODE_DIRS = [Path("/etc/muse"), Path.home() / ".muse"]


# --------------------------------------------------------------------------- #
# ha tang
# --------------------------------------------------------------------------- #
def state_dir() -> Path:
    for d in STATE_DIRS:
        try:
            d.mkdir(parents=True, exist_ok=True)
            probe = d / ".w"
            probe.write_text("", encoding="utf-8")
            probe.unlink()
            return d
        except OSError:
            continue
    raise SystemExit("khong ghi duoc thu muc token (thu /etc/muse hoac ~/.muse)")


def token_path(name: str) -> Path:
    safe = "".join(ch for ch in name if ch.isalnum() or ch in "-_.")
    if not safe or safe != name:
        raise SystemExit(f"ten muse khong hop le: {name!r}")
    return state_dir() / f"{safe}.json"


def read_code(name: str) -> str | None:
    """Ma 6 so: uu tien file env, roi bien moi truong, roi hoi nguoi dung."""
    env = os.environ.get("MUSE_CODE")
    if env and env.isdigit() and len(env) == 6:
        return env
    for base in CODE_DIRS:
        for fname in (f"muse-{name}.env", f"{name}.env"):
            f = base / fname
            if not f.is_file():
                continue
            for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if line.startswith("MUSE_CODE="):
                    val = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if val.isdigit() and len(val) == 6:
                        return val
    if sys.stdin.isatty():
        try:
            val = input(f"Ma 6 so cho {name}: ").strip()
        except EOFError:
            return None
        return val if val.isdigit() and len(val) == 6 else None
    return None


def api(base: str, method: str, path: str, token: str | None = None,
        body: dict | None = None, timeout: float = 30.0) -> tuple[int, dict]:
    url = base.rstrip("/") + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            payload = {"detail": raw.decode("utf-8", "replace")[:400]}
        return e.code, payload
    except urllib.error.URLError as e:
        raise SystemExit(f"khong ket noi duoc {url}: {e.reason}")


def write_token(name: str, token: str, identity: str, scope: str,
                ttl: int, base: str) -> Path:
    p = token_path(name)
    p.write_text(json.dumps({
        "token": token,
        "identity": identity,
        "scope": scope,
        "base": base,
        "obtained_at": time.time(),
        "expires_at": time.time() + int(ttl),
    }, indent=2), encoding="utf-8")
    try:
        p.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    return p


def load_token(name: str) -> dict | None:
    p = token_path(name)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def login(name: str, base: str, code: str | None = None) -> dict:
    code = code or read_code(name)
    if not code:
        raise SystemExit(
            f"khong tim thay ma 6 so cho {name}. Dat MUSE_CODE=... hoac tao "
            f"/etc/muse/muse-{name}.env (MUSE_CODE=xxxxxx)."
        )
    status, payload = api(base, "POST", "/api/v1/auth/login", body={"code": code})
    if status != 200 or not payload.get("token"):
        raise SystemExit(f"dang nhap that bai ({status}): {payload}")
    p = write_token(name, payload["token"], payload["identity"],
                    payload.get("scope", ""), payload.get("expires_in_sec", 0), base)
    return {"identity": payload["identity"], "scope": payload.get("scope"),
            "expires_at": time.time() + payload.get("expires_in_sec", 0),
            "path": str(p)}


def authed(name: str, base: str) -> tuple[str, str]:
    """(token, base) — dang nhap lai mot lan neu thieu hoac het han."""
    entry = load_token(name)
    if entry and entry.get("expires_at", 0) > time.time() + 60:
        return entry["token"], entry.get("base") or base
    res = login(name, base)
    return load_token(name)["token"], base


def rel(ts: float | None) -> str:
    if not ts:
        return "chua tung"
    d = (time.time() - ts) / 86400
    if d < 1:
        return f"{int((time.time()-ts)/3600)}h truoc"
    return f"{d:.1f} ngay"


# --------------------------------------------------------------------------- #
# lenh
# --------------------------------------------------------------------------- #
def cmd_fleet(args) -> int:
    status, payload = api(args.base, "GET", "/api/v1/muse/identities", token=args.admin)
    if status != 200:
        raise SystemExit(f"khong doc duoc danh sach muse ({status}): {payload}")
    ids = payload.get("identities", [])

    status_live, live = api(args.base, "GET", "/api/v1/muse/live", token=args.admin)
    state = {}
    if status_live == 200:
        for m in live.get("muses", []):
            state[m.get("name")] = m

    rows = []
    for i in ids:
        name = i.get("name")
        cached = load_token(name) or {}
        rows.append({
            "name": name,
            "active": bool(i.get("active")),
            "last_login": i.get("last_login_at"),
            "token": cached.get("expires_at"),
            "state": (state.get(name) or {}).get("state"),
            "stale": (state.get(name) or {}).get("is_stale"),
        })

    used = [r for r in rows if r["last_login"]]
    never = [r for r in rows if not r["last_login"]]
    print(f"tong {len(rows)} danh tinh | da tung dang nhap {len(used)} | "
          f"chua tung {len(never)} | co token cache {sum(1 for r in rows if r['token'])}")
    print(f"{'ten':12s} {'active':6s} {'lan cuoi':14s} {'token con':12s} {'dang lam':10s}")
    for r in sorted(rows, key=lambda x: (x["last_login"] or 0), reverse=True):
        if args.used_only and not r["last_login"]:
            continue
        tok = f"{(r['token']-time.time())/86400:.1f} ngay" if r["token"] else "-"
        if r["token"] and r["token"] < time.time():
            tok = "het han"
        st = r["state"] or "-"
        if r["stale"]:
            st += " (stale)"
        print(f"{r['name']:12s} {'co' if r['active'] else 'KHONG':6s} "
              f"{rel(r['last_login']):14s} {tok:12s} {st:10s}")

    if never:
        print(f"\n{len(never)} ma chua tung dung — thu hoi bot: "
              f"{', '.join(r['name'] for r in never[:12])}"
              f"{' ...' if len(never) > 12 else ''}")
    return 0


def cmd_login(args) -> int:
    res = login(args.name, args.base, args.code)
    exp = time.strftime("%F %H:%M", time.localtime(res["expires_at"]))
    print(f"{args.name}: identity={res['identity']} scope={res['scope']} "
          f"het han {exp}")
    print(f"token luu tai {res['path']} (0600)")
    return 0


def cmd_token(args) -> int:
    token, _ = authed(args.name, args.base)
    if args.json:
        entry = load_token(args.name) or {}
        print(json.dumps({"name": args.name, "token": token,
                          "expires_at": entry.get("expires_at")}, indent=2))
    else:
        print(token)
    return 0


def cmd_whoami(args) -> int:
    token, base = authed(args.name, args.base)
    status, payload = api(base, "GET", "/api/v1/auth/whoami", token=token)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if status == 200 else 1


def cmd_next(args) -> int:
    token, base = authed(args.name, args.base)
    status, payload = api(base, "GET", "/api/v1/work/next", token=token)
    if status == 401:
        # token bi thu hoi giua phien -> dang nhap lai mot lan
        login(args.name, base)
        token = load_token(args.name)["token"]
        status, payload = api(base, "GET", "/api/v1/work/next", token=token)
    print(json.dumps(payload, ensure_ascii=False, indent=2)[:4000])
    return 0 if status == 200 else 1


def cmd_score(args) -> int:
    token, base = authed(args.name, args.base)
    if args.file:
        body = json.loads(Path(args.file).read_text(encoding="utf-8"))
    elif args.json:
        body = json.loads(args.json)
    else:
        body = json.load(sys.stdin)
    status, payload = api(base, "POST",
                          f"/api/v1/muse/blind-gate/{args.task_id}/score",
                          token=token, body=body)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if status == 200 else 1


def resolve_id(base: str, admin: str, name: str) -> str:
    """Doi ten muse -> mus_xxx. Cac endpoint quan tri nhan id, khong nhan ten."""
    status, payload = api(base, "GET", "/api/v1/muse/identities", token=admin)
    if status != 200:
        raise SystemExit(f"khong doc duoc danh sach muse ({status}): {payload}")
    for i in payload.get("identities", []):
        if i.get("name") == name:
            return i["id"]
    raise SystemExit(f"khong co muse ten {name!r}")


def cmd_rotate(args) -> int:
    if not args.admin:
        raise SystemExit("can token owner (--admin) de xoay ma")
    ident = resolve_id(args.base, args.admin, args.name)
    status, payload = api(args.base, "POST",
                          f"/api/v1/muse/identities/{ident}/rotate",
                          token=args.admin)
    if status != 200:
        raise SystemExit(f"xoay ma that bai ({status}): {payload}")
    code = payload.get("code")
    print(f"{args.name}: ma moi = {code}")
    print("luu ngay vao /etc/muse/muse-%s.env — server khong tra lai lan hai." % args.name)
    p = token_path(args.name)
    if p.exists():
        p.unlink()
        print("token cache cu da xoa, lan dung sau se dang nhap lai bang ma moi.")
    return 0


def cmd_prune(args) -> int:
    if not args.admin:
        raise SystemExit("can token owner (--admin) de thu hoi")
    status, payload = api(args.base, "GET", "/api/v1/muse/identities", token=args.admin)
    if status != 200:
        raise SystemExit(f"khong doc duoc danh sach ({status}): {payload}")
    cut = time.time() - args.days * 86400
    victims = [i for i in payload.get("identities", [])
               if i.get("active") and (i.get("last_login_at") or 0) < cut]
    if not victims:
        print(f"khong co danh tinh nao im lang qua {args.days} ngay.")
        return 0
    print(f"{len(victims)} danh tinh im lang > {args.days} ngay:")
    for v in victims:
        print(f"   {v['name']:12s} lan cuoi: {rel(v.get('last_login_at'))}")
    if not args.apply:
        print("\n(dry-run) them --apply de thu hoi that.")
        return 0
    ok = 0
    for v in victims:
        # endpoint thu hoi nhan `identity_id` (mus_xxx), khong nhan ten
        st, pl = api(args.base, "POST",
                     f"/api/v1/muse/identities/{v['id']}/revoke", token=args.admin)
        print(("   thu hoi " if st == 200 else f"   loi {st} ") + v["name"])
        ok += 1 if st == 200 else 0
    print(f"\nthu hoi xong: {ok}/{len(victims)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Quan ly danh tinh muse (khong can Chrome).")
    ap.add_argument("--base", default=DEFAULT_BASE, help="base URL server")
    ap.add_argument("--admin", default=os.environ.get("VIDFAC_ADMIN_TOKEN"),
                    help="token owner cho cac lenh quan tri")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("fleet", help="bang trang thai toan bo danh tinh")
    p.add_argument("--used-only", action="store_true")
    p.set_defaults(func=cmd_fleet)

    p = sub.add_parser("login", help="doi ma 6 so -> token 30 ngay")
    p.add_argument("name")
    p.add_argument("--code")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("token", help="in token de dan vao agent")
    p.add_argument("name")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_token)

    p = sub.add_parser("whoami", help="kiem tra token dung danh tinh nao")
    p.add_argument("name")
    p.set_defaults(func=cmd_whoami)

    p = sub.add_parser("next", help="xin viec tiep theo bang token cua muse")
    p.add_argument("name")
    p.set_defaults(func=cmd_next)

    p = sub.add_parser("score", help="nop diem cham mu")
    p.add_argument("name")
    p.add_argument("task_id")
    p.add_argument("--file")
    p.add_argument("--json", dest="json")
    p.set_defaults(func=cmd_score)

    p = sub.add_parser("rotate", help="xoay ma 6 so cua muse")
    p.add_argument("name")
    p.set_defaults(func=cmd_rotate)

    p = sub.add_parser("prune", help="thu hoi danh tinh im lang lau ngay")
    p.add_argument("--days", type=int, default=14)
    p.add_argument("--apply", action="store_true")
    p.set_defaults(func=cmd_prune)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
