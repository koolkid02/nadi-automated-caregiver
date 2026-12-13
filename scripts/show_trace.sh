#!/usr/bin/env bash
# Pretty-print the Nadi dev trace (needs NADI_DEBUG_TRACE=1 on the running app). Developer use only: it holds patient words.
#   scripts/show_trace.sh                 # last 20 turns from the docker compose project "nadilive"
#   scripts/show_trace.sh -n 50           # last 50
#   scripts/show_trace.sh -p myproject    # another compose project
#   scripts/show_trace.sh -d data/runtime # a local runtime directory instead of docker
#   scripts/show_trace.sh -f              # keep following (polls every 2 s)
set -euo pipefail
project="nadilive"; count=20; dir=""; follow=0
while getopts "n:p:d:f" opt; do
  case $opt in n) count=$OPTARG;; p) project=$OPTARG;; d) dir=$OPTARG;; f) follow=1;; *) exit 2;; esac
done
fetch() {
  if [ -n "$dir" ]; then tail -n 400 "$dir/debug_trace.log" 2>/dev/null || true
  else
    cid=$(docker ps -q --filter "label=com.docker.compose.project=$project" --filter "label=com.docker.compose.service=app" | head -n1)
    [ -n "$cid" ] || cid=$(docker ps -q --filter "label=com.docker.compose.project=$project" | head -n1)
    [ -n "$cid" ] || { echo "no running container for compose project '$project' (use -p or -d)" >&2; exit 1; }
    docker exec "$cid" sh -c 'tail -n 400 "${NADI_RUNTIME_DIR:-/code/data/runtime}/debug_trace.log" 2>/dev/null || tail -n 400 /code/data/runtime/debug_trace.log' || true
  fi
}
pretty() {
  python3 -c '
import json, sys
n = int(sys.argv[1]); rows = []
for l in sys.stdin:
    try: rows.append(json.loads(l))
    except ValueError: pass
for r in rows[-n:]:
    print("=" * 72)
    print(r.get("at", ""), r.get("kind", ""), r.get("call_kind", ""), ("#%s" % r["call_id"]) if r.get("call_id") else "")
    if r.get("kind") != "turn":
        print("  ", json.dumps({k: v for k, v in r.items() if k not in ("at", "kind")}, ensure_ascii=False)); continue
    for k in ("step", "heard", "tap", "source", "readings", "decision"):
        if r.get(k) not in (None, "", [], {}): print("  %-9s %s" % (k + ":", r[k] if isinstance(r[k], str) else json.dumps(r[k], ensure_ascii=False)))
    for s in r.get("said", []): print("  nadi:     %s%s" % (("[%s] " % s["phrase_id"]) if s.get("phrase_id") else "", s.get("text")))
    if r.get("events"): print("  events:   %s" % json.dumps(r["events"], ensure_ascii=False))
' "$count"
}
if [ "$follow" = 1 ]; then while true; do clear; fetch | pretty; sleep 2; done; else fetch | pretty; fi
