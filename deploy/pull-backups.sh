#!/usr/bin/env bash
# The box's backups off it (RUNBOOK.md, "Backups"): deploy/pull-backups.sh [-q]. Each backup on the
# box not yet here comes into /shared/vouch-live/backups/<its time>/, whole or not at all, the
# newest 30 kept, as vouch.admin keeps the box's (admin.KEEP), so losing the box loses no event.
# Run each day by the vouch owner's CHECK. A line for each backup pulled (-q: none); a line and exit
# 1 when the box does not answer, a pull fails or the newest here is older than vouch.admin's 26
# hours (admin.BACKUP_S).
set -uo pipefail
here=/shared/vouch-live/backups keep=30 quiet= bad=0
[ "${1:-}" = -q ] && quiet=1
cd "$(dirname "$0")" || exit 1
mkdir -p "$here"
there=$(./box.sh "ls /shared/vouch/backups" 2>&1) || { echo "the box: $there"; exit 1; }
for b in $(grep -xE '[0-9]{8}-[0-9]{6}' <<<"$there"); do
  [ -e "$here/$b" ] && continue
  part=$(mktemp -d "$here/.part-XXXXXX")
  if ./box.sh "tar -C /shared/vouch/backups -cz $b" </dev/null | tar -xz -C "$part" && mv "$part/$b" "$here/$b"
  then [ -n "$quiet" ] || echo "pulled $b"
  else echo "pulling $b failed"; bad=1; fi
  rm -rf "$part"
done
ls "$here" | grep -xE '[0-9]{8}-[0-9]{6}' | sort | head -n -$keep | while read -r old; do rm -rf "${here:?}/$old"; done
newest=$(ls "$here" | grep -xE '[0-9]{8}-[0-9]{6}' | sort | tail -1)
[ -n "$newest" ] || { echo "no backup of the box's here ($here)"; exit 1; }
made=$(date -ud "${newest:0:8} ${newest:9:2}:${newest:11:2}:${newest:13:2}" +%s)
[ $(( $(date +%s) - made )) -le $(( 26 * 3600 )) ] || { echo "the newest backup of the box's here is $newest, over 26 hours old"; exit 1; }
exit $bad
