#!/usr/bin/env bash
# Checks Vouch live from outside (RUNBOOK.md, "After every ship"): deploy/check-live.sh [tag] [-q].
# Its NIP-11 document answers over HTTPS on its domain with a valid certificate, http and www send
# there, as /explain does to the home, a REQ over wss is answered to its EOSE, /api/ask answers an ask by text (keep false:
# not kept, so no builder reads it in asked), /mcp lists its tools, /topics and /robots.txt answer as pages, Bluesky's PDS
# answers /xrpc/_health, web runs the tag's image
# (when one is given), its disk is under 80% full, no restart an update called for has waited two
# days there (setup.sh), and Vouch's own health check in web
# (vouch.admin check) is quiet, each call named vouch/check-live, as Vouch's own clients name
# themselves (vouch/counted.py, OURS). A line each, ✓ or ✗; -q, only the ✗ lines (a daily
# check's). Exit 1 on any ✗.
# Another stack than the box's, as one on the dev box's Docker: BOX, the command that runs a line
# in the folder holding its vouch/ (./box.sh, the box's /root, when unset); AT, the address its
# names are reached at, on their own ports (DNS's when unset); CA, the certificate authority its
# certificates are checked by (the system's when unset); REBOOT, the file there that says a restart
# is called for (/var/run/reboot-required when unset).
cd "$(dirname "$0")" || exit 1
want= quiet=
for a in "$@"; do [ "$a" = -q ] && quiet=1 || want=$a; done
bad=0
say() { if [ "$1" = ok ]; then [ -n "$quiet" ] || echo "✓ $2"; else echo "✗ $2"; bad=1; fi; }
read -ra box <<<"${BOX:-./box.sh}"
env=$("${box[@]}" "sed -n 's/^VOUCH_DOMAIN=/host=/p' vouch/.env; (cd vouch && docker compose ps --format 'tag={{.Image}}' web)
df --output=pcent / | sed -n '2s/^ */disk=/p'
[ -z \"\$(find ${REBOOT:-/var/run/reboot-required} -mtime +1 2>/dev/null)\" ] || echo restart=waiting" 2>&1) || { echo "✗ the box: $env"; exit 1; }
tag=$(sed -n 's/^tag=vouch-web://p' <<<"$env") host=$(sed -n 's/^host=//p' <<<"$env") disk=$(sed -n 's/^disk=//p' <<<"$env" | tr -dc 0-9)
url=https://$host
[ -z "$want" ] || { [ "$tag" = "$want" ] && say ok "the box runs $tag" || say no "the box runs ${tag:-no web}, not $want"; }
[ "${disk:-100}" -lt 80 ] && say ok "the box's disk is $disk% full" || say no "the box's disk is ${disk:-?}% full (docker system df there)"
grep -q '^restart=' <<<"$env" \
  && say no "a restart has waited 2 days on the box, its own at 08:00 UTC not come (/var/log/unattended-upgrades there)" \
  || say ok "no restart is overdue on the box"
how=(-s --max-time 15 -A vouch/check-live ${AT:+--connect-to "::$AT:"} ${CA:+--cacert "$CA"})
code() { curl "${how[@]}" -o /dev/null -w '%{http_code} %{redirect_url}' "$@"; }
r=$(curl "${how[@]}" -H 'Accept: application/nostr+json' "$url/")
grep -q '"name":"Vouch"' <<<"$r" && say ok "$url answers its NIP-11 document over HTTPS" \
  || say no "$url/: ${r:-no answer} (certificate or server)"
r=$(code "http://$host/"); case $r in 30?\ https://$host/) say ok "http sends to https";; *) say no "http://$host/: $r";; esac
r=$(code "https://www.$host/"); case $r in 30?\ https://$host/) say ok "www sends to $host";; *) say no "https://www.$host/: $r";; esac
r=$(code "$url/explain"); case $r in 301\ https://$host/) say ok "/explain sends to the home";; *) say no "$url/explain: $r";; esac
r=$(python3 - "$host" 2>&1 <<'PY'
import json, os, socket, ssl, sys
from websockets.sync.client import connect
host = sys.argv[1]
ctx = ssl.create_default_context(cafile=os.environ.get("CA") or None)
sock = socket.create_connection((os.environ.get("AT") or host, 443), timeout=15)
with connect(f"wss://{host}/", sock=sock, ssl=ctx, server_hostname=host, open_timeout=15,
             user_agent_header="vouch/check-live") as ws:
    ws.send(json.dumps(["REQ", "check", {"kinds": [30818], "limit": 1}]))
    while (said := json.loads(ws.recv(timeout=15)))[0] == "EVENT":
        pass
    print(said)
PY
)
[ "$r" = "['EOSE', 'check']" ] && say ok "a REQ over wss is answered to its EOSE" || say no "a REQ over wss: $(tail -1 <<<"$r")"
r=$(curl "${how[@]}" -X POST "$url/api/ask" -d '{"text": "what sends email for an agent", "keep": false}')
grep -q '"text":' <<<"$r" && say ok "/api/ask answers" || say no "/api/ask: ${r:-no answer}"
r=$(curl "${how[@]}" -X POST "$url/mcp" -H 'content-type: application/json' \
  -H 'accept: application/json, text/event-stream' -d '{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}')
grep -q '"name":"ask"' <<<"$r" && say ok "/mcp lists its tools" || say no "/mcp: ${r:-no answer}"
r=$(curl "${how[@]}" "$url/topics")
grep -q '<h1>Topics</h1>' <<<"$r" && say ok "/topics answers as a page" || say no "/topics: ${r:-no answer}"
r=$(curl "${how[@]}" "$url/robots.txt")
grep -q "^Sitemap: $url/sitemap.xml" <<<"$r" && say ok "/robots.txt names the sitemap" || say no "/robots.txt: ${r:-no answer}"
r=$(curl "${how[@]}" "$url/xrpc/_health")
grep -q '"version"' <<<"$r" && say ok "Bluesky's PDS answers /xrpc/_health" || say no "/xrpc/_health: ${r:-no answer}"
c=$("${box[@]}" "cd vouch && docker compose exec -T web python -m vouch.admin check" 2>&1)
[ -z "$c" ] && say ok "Vouch's health check is quiet" || say no "Vouch's health check: $(tr '\n' ';' <<<"$c")"
exit $bad
