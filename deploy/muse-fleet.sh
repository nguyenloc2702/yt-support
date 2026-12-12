#!/usr/bin/env bash
# muse-fleet.sh — quan ly N muse worker tren VPS, moi worker mot danh tinh.
#
#   ./muse-fleet.sh init 01 02 03      # tao /etc/muse/muse-XX.env tu ma 6 so
#   ./muse-fleet.sh start 3            # bat muse-01..03
#   ./muse-fleet.sh stop 3             # tat muse-01..03
#   ./muse-fleet.sh status             # ai song, dang lam gi
#
# Ma 6 so: lay tu danh sach ma muse (owner giu). Mot ma = mot danh tinh.
# KHONG dung cung mot ma cho hai worker: hai process cung identity se tu choi
# bai cua nhau (403 self_judge) va cung giu claim cua nhau.
set -euo pipefail

SVC="muse@"
ENVDIR="/etc/muse"
PATTERN="muse-%s"

usage() { sed -n '2,12p' "$0"; exit 1; }
[[ $# -ge 1 ]] || usage
cmd="$1"; shift

init() {
  install -d -m 700 "$ENVDIR"
  for id in "$@"; do
    f="$ENVDIR/$(printf "$PATTERN" "$id").env"
    if [[ -f "$f" ]]; then echo "skip $f (da co)"; continue; fi
    read -rp "Ma 6 so cho muse-$id: " code
    [[ "$code" =~ ^[0-9]{6}$ ]] || { echo "ma phai 6 chu so"; exit 1; }
    printf 'MUSE_CODE=%s\n' "$code" > "$f"
    chmod 600 "$f"
    echo "created $f"
  done
}

start() {
  local n="${1:?so luong}"
  for i in $(seq -w 1 "$n"); do
    systemctl enable --now "${SVC}${i}" && echo "started muse-$i"
  done
}

stop() {
  local n="${1:?so luong}"
  for i in $(seq -w 1 "$n"); do
    systemctl disable --now "${SVC}${i}" 2>/dev/null || true
    echo "stopped muse-$i"
  done
}

status() {
  echo "== systemd =="
  systemctl list-units --type=service --all 'muse@*' --no-legend \
    | awk '{printf "%-14s %-10s %s\n", $1, $3, $4}'
  echo
  echo "== API (presence that) =="
  curl -s http://127.0.0.1:8090/api/v1/muse/live | python3 -m json.tool 2>/dev/null | head -60
  echo
  echo "== Canh bao muse treo =="
  curl -s 'http://127.0.0.1:8090/api/v1/muse/alerts?limit=10' \
    | python3 -m json.tool 2>/dev/null | head -40
}

case "$cmd" in
  init)   init "$@" ;;
  start)  start "$@" ;;
  stop)   stop "$@" ;;
  status) status ;;
  *)      usage ;;
esac
