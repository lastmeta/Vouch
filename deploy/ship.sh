#!/usr/bin/env bash
# Ships a commit of Vouch to its server (RUNBOOK.md, "Ship"): deploy/ship.sh [commit], origin/main
# by default, from the repository root or anywhere in it. The commit's source goes up and its image
# is built there, tagged by it (vouch-web:<tag>). What ran before, .env, compose.yml and Caddyfile,
# is kept in /root/vouch/before-<tag>/ (rollback.sh's); up.sh brings the stack up on the commit's
# compose.yml and Caddyfile and .env with its TAG moved, and check-live.sh says how it went.
set -euo pipefail
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
ref=${1:-origin/main}
tag=$(git rev-parse --short "$ref")
echo "shipping $tag ($(git log -1 --format=%s "$ref" | cut -c1-70))"
git archive --format=tar "$ref" vouch deploy requirements.txt | gzip | deploy/box.sh "set -e
s=/root/vouch/src-$tag; rm -rf \$s; mkdir -p \$s; tar -xz -C \$s; cd \$s
docker build -q -t vouch-web:$tag -f deploy/Dockerfile . >/dev/null
cd /root/vouch; b=before-$tag
if [ ! -e \$b ]; then mkdir \$b; cp -p .env \$b/; for f in compose.yml Caddyfile; do [ ! -e \$f ] || cp -p \$f \$b/; done; fi
cp -p .env \$s/deploy/; sed -i 's/^TAG=.*/TAG=$tag/' \$s/deploy/.env; cp \$s/deploy/up.sh .
r=0; bash up.sh \$s/deploy || r=\$?
rm -rf \$s; exit \$r"
deploy/check-live.sh "$tag"
