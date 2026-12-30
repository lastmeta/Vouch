#!/usr/bin/env bash
# The box's backups off it (RUNBOOK.md, "Backups"): deploy/pull-backups.sh [-q]. The box's newest
# backup, when newer than the newest here, comes into /shared/vouch-live/backups/<its time>/, whole
# or not at all (by rsync against the newest here, so only what differs crosses), so losing the box
# loses no event; one between them is not pulled, since the newest holds every event (a store of
# 877 MB on 12-14, when eight were pulled in a day of ships). The box
# keeps its newest 3, the history is here: the newest 7, the newest 2 as read and each older one's
# events.db gzipped, a quarter of its size, the oldest going while they take more than 10 GB of the
# dev box's shared disk, the newest always kept. For a run a day on the dev box. A line
# for the backup pulled (-q: none); a line and exit 1 when the box does not answer, the pull fails,
# the newest here is older than vouch.admin's 26 hours (admin.BACKUP_S), or the 10 GB took one: a
# store past 3 GB, which outgrows this history. A pull killed leaves its .part folder, gone an hour
# later.
# Bluesky's PDS (compose.yml's pds) too: its volume copied on the box by pds-copy.py into
# /shared/vouch-live/pds/pds-<time>.tar.gz, kept only with its account database in it, the newest
# 7; a copy that fails is a line and exit 1.
set -uo pipefail
here=/shared/vouch-live/backups pds=/shared/vouch-live/pds keep=7 most=$((10 * 1000 ** 3)) quiet= bad=0 over=
[ "${1:-}" = -q ] && quiet=1
cd "$(dirname "$0")" || exit 1
mkdir -p "$here" && mkdir -p -m 700 "$pds" || exit 1
find "$here" "$pds" -maxdepth 1 -name '.part-*' -mmin +60 -exec rm -rf {} +
there=$(./box.sh "ls /shared/vouch/backups" 2>&1) || { echo "the box: $there"; exit 1; }
kept() { ls "$here" | grep -xE '[0-9]{8}-[0-9]{6}' | sort; }
last=$(kept | tail -1)
b=$(grep -xE '[0-9]{8}-[0-9]{6}' <<<"$there" | sort | tail -1)
if [ -n "$b" ] && [[ $b > $last ]]; then  # none newer than the newest here: nothing pulled
  part=$(mktemp -d "$here/.part-XXXXXX")
  # The store sent whole (1.4 GB, 12-26) took over a minute and 310 MB a day; a day's differs from
  # the next's in 70 MB, compressed, matched by blocks of SQLite's page size
  if rsync -rtz --block-size=4096 -e "$PWD/box.sh --rsh" ${last:+--copy-dest="$here/$last"} \
       "box:/shared/vouch/backups/$b/" "$part/$b/" && mv "$part/$b" "$here/$b"
  then [ -n "$quiet" ] || echo "pulled $b"
  else echo "pulling $b failed"; bad=1; fi
  rm -rf "$part"
fi
kept | head -n -$keep | while read -r old; do rm -rf "${here:?}/$old"; done
f=pds-$(date -u +%Y%m%d-%H%M%S).tar.gz part=$(mktemp "$pds/.part-XXXXXX") || exit 1
if ./box.sh 'python3 - "$(docker volume inspect -f "{{.Mountpoint}}" vouch_pds-data)"' <pds-copy.py >"$part" &&
   tar -tzf "$part" | grep -x ./account.sqlite >/dev/null && mv "$part" "$pds/$f"
then [ -n "$quiet" ] || echo "pulled $f"
else echo "pulling the PDS failed"; rm -f "$part"; bad=1; fi
ls "$pds" | grep -xE 'pds-[0-9]{8}-[0-9]{6}\.tar\.gz' | sort | head -n -$keep | while read -r old; do rm -f "$pds/$old"; done
# Gzipped apart from this run: a 1 GB store takes longer than a caller's time limit leaves (CHECK's,
# 12-30), and a caller cut here leaves it to finish. It holds a lock on the folder, so two runs never
# write one file, and who needs the .gz waits on it (flock <here> true).
exec 9<"$here"
if flock -n 9; then
  kept | head -n -2 | setsid -f bash -c 'while read -r old; do
    [ ! -f "$0/$old/events.db" ] || nice gzip -1f "$0/$old/events.db"
    rm -f "$0/$old"/events.db-{shm,wal}  # left by a reader of the file as it was
  done' "$here" >/dev/null 2>&1
fi
exec 9<&-
while [ "$(du -sb "$here" | cut -f1)" -gt $most ] && old=$(kept | head -n -1 | head -1) \
  && [ -n "$old" ]; do rm -rf "${here:?}/$old"; over=1 bad=1; done
newest=$(kept | tail -1)
[ -n "$newest" ] || { echo "no backup of the box's here ($here)"; exit 1; }
[ -z "$over" ] || echo "the backups here took over 10 GB, so the oldest went: the box's store is" \
  "$(du -sh "$here/$newest/events.db" | cut -f1) ($newest)"
made=$(date -ud "${newest:0:8} ${newest:9:2}:${newest:11:2}:${newest:13:2}" +%s)
[ $(( $(date +%s) - made )) -le $(( 26 * 3600 )) ] || { echo "the newest backup of the box's here is $newest, over 26 hours old"; exit 1; }
exit $bad
