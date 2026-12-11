#!/usr/bin/env bash
# On the box, in /root/vouch, where ship.sh copies it: bash up.sh <folder>, the folder holding the
# .env, compose.yml and Caddyfile to run (ship.sh's, or rollback.sh's before-<tag>/). Web stopped
# and a backup made, so a deploy that migrates the events is undone from it (RUNBOOK.md, "If a
# check fails"), as services.sh backs up before each deploy on the dev box; with none, what ran is
# put back and started again, so .env names what runs. Then the stack up as the folder's files say,
# Caddy reloaded on the Caddyfile (compose leaves a running Caddy on the file it read; a bad one
# keeps the last and says why), the relay waited for (its model loaded, its NIP-11 document
# answered), then what earlier ships left goes (RUNBOOK.md, "Ship"). ship.sh and rollback.sh end
# with it. SHARED=1 on a Docker others use too, the dev box's (RUNBOOK.md, "On this box first"):
# only vouch-web's own images go, no other's dangling image or build cache.
set -euo pipefail
next=$(realpath "${1:?usage: up.sh <folder holding the .env, compose.yml and Caddyfile to run>}")
cd "$(dirname "$0")"
was=$(mktemp -d); trap 'rm -rf "$was"' EXIT
for f in .env compose.yml Caddyfile; do [ ! -e $f ] || cp -p $f "$was"/; done
[ ! -e compose.yml ] || docker compose stop web 2>&1 | grep -vE 'Stopp' || true  # none before a first ship
cp -p "$next"/.env "$next"/compose.yml "$next"/Caddyfile .
docker compose run --rm -T backup python -m vouch.admin backup 2>&1 | grep -vE ' (Network|Container) ' \
  || { cp -rp "$was"/. .; docker compose start web >/dev/null 2>&1 || true
       echo "!! no backup, so no deploy" >&2; exit 1; }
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
[ -n "${SHARED:-}" ] && exit
docker image prune -f >/dev/null
docker builder prune -af --filter until=24h >/dev/null
