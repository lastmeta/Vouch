#!/usr/bin/env bash
# services.sh - start Vouch on this box in tmux, each session only if it is not up, so it is safe to
# run at any time. vouch-web: a backup of the events, then Vouch's relay (python -m vouch.server,
# on 127.0.0.1:8790, its events in /shared/vouch/events.db) on a loop that starts it again within
# seconds when it dies, so every deploy (a restart) has a backup before it. vouch-backup: a backup
# each day. Stop either with that session alone: tmux kill-session -t vouch-web.
cd "$(dirname "$0")" || exit 1
up() { tmux has-session -t "=$1" 2>/dev/null || { tmux new-session -d -s "$1" -c "$PWD" "$2" && echo "$1: started"; }; }
backup=".venv/bin/python -m vouch.admin backup"
up vouch-web "$backup; while true; do .venv/bin/python -m vouch.server; sleep 5; done"
up vouch-backup "while true; do sleep 86400; $backup; done"
