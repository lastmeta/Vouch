#!/usr/bin/env bash
# services.sh - start Vouch on this box in tmux, each session only if it is not up, so it is safe to
# run at any time. vouch-chain: Vouch's chain on this box (chain.LOCAL), an anvil on 127.0.0.1:8547
# that mines each transaction at once and a block each 5 minutes besides, so each day's end has a
# block past it by vouch-publish's 00:16; its state in /shared/vouch/chain.json, written each 30 s
# and on its exit, loaded at its start. vouch-web: a backup of the events, then Vouch's relay
# (python -m vouch.server, on 127.0.0.1:8790, its events in /shared/vouch/events.db) on a loop that
# starts it again within seconds when it dies, so every deploy (a restart) has a backup before it.
# vouch-backup: a backup a day after the last, looked for each hour (admin.due). Each backup is a
# whole copy of the store (863 MB on 12-15), so the newest 7 are kept here (VOUCH_KEEP), not
# admin.KEEP's 30. vouch-gather: what the MCP
# registry lists read into the store at its start, whole the first time, then each day what
# changed, and npm's and PyPI's word on its packages, then x402's Bazaar whole once a day
# (gather.py), then the reviewers' weights published by the weight key (weight.py,
# VOUCH_KEY_WEIGHT in the key file). vouch-publish, where a contract
# is named: the ledger as the last day ended, published to it by Vouch's key at its start
# and 16 minutes after each UTC midnight (ledger.day_end's 15 and one to spare). Stop any with that
# session alone: tmux kill-session -t vouch-web.
cd "$(dirname "$0")" || exit 1
# Vouch.sol, which the ledger reads (chain.configured), its chain's RPC and the block it was
# deployed in; none named, the ledger's VOUCH is test VOUCH
contract=0x9fe46736679d2d9a65f0992f2272de9f3c7fa6e0 rpc=http://127.0.0.1:8547 start=1142
on="VOUCH_CONTRACT=$contract VOUCH_RPC=$rpc VOUCH_START_BLOCK=$start"
up() { tmux has-session -t "=$1" 2>/dev/null || { tmux new-session -d -s "$1" -c "$PWD" "$2" && echo "$1: started"; }; }
backup="VOUCH_KEEP=7 .venv/bin/python -m vouch.admin backup"
up vouch-chain "while true; do $HOME/.foundry/bin/anvil --port 8547 --mixed-mining --block-time 300 \
  --state /shared/vouch/chain.json --state-interval 30 -q; sleep 5; done"
up vouch-web "$backup; while true; do $on .venv/bin/python -m vouch.server; sleep 5; done"
up vouch-backup "while true; do $backup --due; sleep 3600; done"
up vouch-gather "while true; do .venv/bin/python -m vouch.admin gather; .venv/bin/python -m vouch.admin weigh;
  sleep 86400; done"
[ -z "$contract" ] || up vouch-publish "while true; do $on .venv/bin/python -m vouch.admin publish;
  sleep \$((86400 - (\$(date +%s) - 960) % 86400)); done"
