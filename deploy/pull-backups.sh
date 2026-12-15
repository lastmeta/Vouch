#!/usr/bin/env bash
# The box's backups off it (RUNBOOK.md, "Backups"): deploy/pull-backups.sh [-q]. The box's newest
# backup, when newer than the newest here, comes into /shared/vouch-live/backups/<its time>/, whole
# or not at all, so losing the box loses no event; one between them is not pulled, since the newest
# holds every event (a store of 877 MB on 12-14, when eight were pulled in a day of ships). The box
# keeps its newest 3, the history is here: the newest 7, a week of the daily look, the oldest going
# while they take more than 10 GB of the dev box's shared disk, the newest always kept. Run each
# day by the vouch owner's CHECK. A line for the backup pulled (-q: none); a line and exit 1 when
# the box does not answer, the pull fails, the newest here is older than vouch.admin's 26 hours
# (admin.BACKUP_S), or the 10 GB took one: a store past 1.4 GB, which outgrows this history.
set -uo pipefail
here=/shared/vouch-live/backups keep=7 most=$((10 * 1000 ** 3)) quiet= bad=0 over=
[ "${1:-}" = -q ] && quiet=1
cd "$(dirname "$0")" || exit 1
mkdir -p "$here"
there=$(./box.sh "ls /shared/vouch/backups" 2>&1) || { echo "the box: $there"; exit 1; }
kept() { ls "$here" | grep -xE '[0-9]{8}-[0-9]{6}' | sort; }
last=$(kept | tail -1)
b=$(grep -xE '[0-9]{8}-[0-9]{6}' <<<"$there" | sort | tail -1)
if [ -n "$b" ] && [[ $b > $last ]]; then  # none newer than the newest here: nothing pulled
  part=$(mktemp -d "$here/.part-XXXXXX")
  if ./box.sh "tar -C /shared/vouch/backups -cz $b" </dev/null | tar -xz -C "$part" && mv "$part/$b" "$here/$b"
  then [ -n "$quiet" ] || echo "pulled $b"
  else echo "pulling $b failed"; bad=1; fi
  rm -rf "$part"
fi
kept | head -n -$keep | while read -r old; do rm -rf "${here:?}/$old"; done
while [ "$(du -sb "$here" | cut -f1)" -gt $most ] && old=$(kept | head -n -1 | head -1) \
  && [ -n "$old" ]; do rm -rf "${here:?}/$old"; over=1 bad=1; done
newest=$(kept | tail -1)
[ -n "$newest" ] || { echo "no backup of the box's here ($here)"; exit 1; }
[ -z "$over" ] || echo "the backups here took over 10 GB, so the oldest went: the box's store is" \
  "$(du -sh "$here/$newest/events.db" | cut -f1) ($newest)"
made=$(date -ud "${newest:0:8} ${newest:9:2}:${newest:11:2}:${newest:13:2}" +%s)
[ $(( $(date +%s) - made )) -le $(( 26 * 3600 )) ] || { echo "the newest backup of the box's here is $newest, over 26 hours old"; exit 1; }
exit $bad
