#!/usr/bin/env bash
# Puts back what ran before a tag (RUNBOOK.md, "If a check fails"): its .env, compose.yml and
# Caddyfile from /root/vouch/before-<failed tag>/, once compose reads them and every image they
# name is on the box; then up.sh, as a ship ends. From the repository root:
#
#     deploy/box.sh "cd /root/vouch && bash -s <failed tag>" < deploy/rollback.sh
#
# The events are not put back: a deploy's own backup is the newest in /shared/vouch/backups, made
# by up.sh before its web started (RUNBOOK.md, "If a check fails").
set -euo pipefail
b=before-${1:?usage: rollback.sh <failed tag>}
[ -e "$b/.env" ] || { echo "!! no $b/.env: nothing ran before that tag" >&2; exit 1; }
[ -e "$b/compose.yml" ] || { echo "!! $b has no compose.yml: that tag was the first" >&2; exit 1; }
docker compose -f "$b/compose.yml" --env-file "$b/.env" config -q
for image in $(docker compose -f "$b/compose.yml" --env-file "$b/.env" config --images); do
  docker image inspect "$image" > /dev/null || { echo "!! $image is not on this box" >&2; exit 1; }
done
cp -p "$b/.env" "$b/compose.yml" "$b/Caddyfile" .
bash up.sh
