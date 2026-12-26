#!/bin/bash
# A command on Vouch's server: deploy/box.sh '<command>'; none opens a shell. stdin goes through, so
# a commit's source can be piped up (ship.sh). The box is the one known_hosts beside this file pins,
# its address and its host key: a box answering with another key is refused, and with none pinned
# there is no box yet (RUNBOOK.md, "A new box"). As rsync's remote shell (rsync -e 'box.sh --rsh'),
# the host rsync names is dropped.
cd "$(dirname "$0")" || exit 1
[ "${1:-}" != --rsh ] || shift 2
box=$(awk 'NF {print $1; exit}' known_hosts)
[ -n "$box" ] || { echo "no box yet: deploy/known_hosts pins none (RUNBOOK.md, \"A new box\")" >&2; exit 1; }
exec ssh -o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=yes \
  -o UserKnownHostsFile="$PWD/known_hosts" "root@$box" "$@"
