#!/usr/bin/env bash
# On the box, in /root/vouch, where ship.sh copies it: web stopped and a backup made, so a deploy
# that migrates the events is undone from it (RUNBOOK.md, "If a check fails"), as services.sh backs
# up before each deploy on the dev box; the stack up as .env and compose.yml say,
# Caddy reloaded on the Caddyfile (compose leaves a running Caddy on the file it read; a bad one
# keeps the last and says why), the relay waited for (its model loaded, its NIP-11 document
# answered), then what earlier ships left goes (RUNBOOK.md, "Ship"). ship.sh and
# rollback.sh end with it.
set -euo pipefail
cd /root/vouch
docker compose stop web 2>&1 | grep -vE 'Stopp' || true
docker compose run --rm -T backup python -m vouch.admin backup 2>&1 | grep -vE ' (Network|Container) ' \
  || { docker compose start web >/dev/null 2>&1; echo "!! no backup, so no deploy" >&2; exit 1; }
docker compose up -d --remove-orphans --quiet-pull 2>&1 | grep -vE 'Running|Waiting|Healthy|Creat|Start' || true
out=$(docker compose exec -T caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile 2>&1) \
  || { echo "!! Caddy kept its last config: $out" >&2; exit 1; }
for i in $(seq 90); do
  docker compose exec -T web python -c 'import urllib.request as u
u.urlopen(u.Request("http://localhost:8790/", headers={"Accept": "application/nostr+json"}), timeout=3)' \
    2>/dev/null && break
  sleep 2
done
docker images vouch-web --format '{{.Repository}}:{{.Tag}}' | tail -n +6 | xargs -r docker rmi >/dev/null || true  # newest first; one a container runs is refused
{ ls -td before-*/ 2>/dev/null || true; } | tail -n +6 | xargs -r rm -r
docker image prune -f >/dev/null
docker builder prune -af --filter until=24h >/dev/null
