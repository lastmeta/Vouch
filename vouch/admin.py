"""Vouch run on this box (CLAUDE.md, "Run"): its events backed up, put back from a backup and
checked, its day's ledger published to Vouch.sol, what the MCP registry lists read in
(gather.py) and the reviewers' weights and the things' verdicts published (weight.py). Usage:
python -m vouch.admin backup | restore <backup> | check | publish | gather | weigh"""
import argparse
import json
import os
import re
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timezone

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

import vouch
from vouch import chain, cli, db, erc8004, gather, keys, ledger, web, weight

BACKUP_S = 26 * 3600  # a daily backup, and two hours' grace
DAY_S = 24 * 3600  # the newest backup's age when the next is due (backup --due)
KEEP = 30  # backups kept, the newest; VOUCH_KEEP when set, as the server's (deploy/compose.yml)
CHAIN_STATE = "chain.json"  # vouch-chain's state, beside the events (services.sh)
STAMP = "%Y%m%d-%H%M%S"  # a backup's folder: when it was made, UTC
NO_WEIGHT = "No weight key: VOUCH_KEY_WEIGHT in the environment or the key file"  # never made
# by weigh: one made where a server runs goes with its container, and the next signs as another
PUBLISHED_S = 16 * 60 + chain.WAIT_S  # after a UTC midnight, by when the day's publish has posted:
# vouch-publish at 00:16 (services.sh) and its receipt's wait


class Error(Exception):
    pass


def backups(path):
    return path.parent / "backups"


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime(STAMP)


def made_backups(path):
    """(when, folder) of each backup of this file, oldest first: the old index's backups beside
    them (vouch.db, the old design's) are its record, never rotated out."""
    found = [p for p in backups(path).glob("*")
             if re.fullmatch(r"\d{8}-\d{6}", p.name) and (p / path.name).exists()]
    return sorted((datetime.strptime(p.name, STAMP).replace(tzinfo=timezone.utc).timestamp(), p)
                  for p in found)


def whole_json(path, tries=5):
    """A JSON file's text once it parses: anvil rewrites its state every 30 s, so a read may land
    mid-write."""
    for left in reversed(range(tries)):
        text = path.read_text()
        try:
            json.loads(text)
            return text
        except ValueError:
            if not left:
                raise
            time.sleep(1)


def backup(path, now=None):
    """The events (SQLite's online backup, whole while Vouch writes) in backups/<UTC time>/
    beside them, the newest KEEP (VOUCH_KEEP) kept, with vouch-chain's state (chain.json beside
    the events) where there is one. It is written in backups/.part-<UTC time>/, a name nothing
    takes for a backup, and named so once whole; one that fails is removed. A file there is
    backed up as it is, never migrated first, so a change that migrates is undone from it; none
    there is made first, so a first start has its backup too."""
    if not path.exists():
        db.init(path)
    dest = backups(path) / stamp(time.time() if now is None else now)
    part = dest.with_name(f".part-{dest.name}")
    part.mkdir(parents=True)
    try:
        src, out = sqlite3.connect(path), sqlite3.connect(part / path.name)
        src.backup(out)
        out.close(), src.close()
        if (state := path.with_name(CHAIN_STATE)).exists():
            (part / CHAIN_STATE).write_text(whole_json(state))
        part.rename(dest)
    except BaseException:
        shutil.rmtree(part)
        raise
    for _, old in made_backups(path)[:-int(os.environ.get("VOUCH_KEEP") or KEEP)]:
        shutil.rmtree(old)
    return dest


def due(path, now=None):
    """Whether a backup is due: none made, or the newest a day old. The backup loops look each
    hour (deploy/compose.yml, services.sh), so one comes a day after the last whenever a loop
    started, a reboot's start too."""
    made = made_backups(path)
    return not made or (time.time() if now is None else now) - made[-1][0] >= DAY_S


def with_log(path):
    """A store's file, its write-ahead log and the log's index."""
    return path, *(path.with_name(path.name + end) for end in ("-wal", "-shm"))


def restore(path, name, now=None):
    """Puts a backup back, Vouch stopped (no relay holding the store, db.hold), its write-ahead
    log too where it has one; what it replaces, its log too (else SQLite would replay it onto the backup), goes to backups/<UTC
    time>-replaced/, so a restore is undone the same way."""
    src = backups(path) / name / path.name
    if not src.exists():
        raise Error(f"No backup {name} in {backups(path)}")
    if (held := db.hold(path)) is None:
        raise Error(f"Stop Vouch first: a relay serves {path} (tmux kill-session -t vouch-web;"
                    " on its server, docker compose stop web)")
    with held:
        aside = backups(path) / f"{stamp(time.time() if now is None else now)}-replaced"
        aside.mkdir(parents=True)
        for f in with_log(path):
            if f.exists():
                f.rename(aside / f.name)
        for f in with_log(src):
            if f.exists():
                shutil.copy2(f, path.with_name(f.name))
    return aside


def answers(port=None):
    """Whether Vouch's relay answers on this box: a REQ for a topic, its stored events and EOSE."""
    try:
        with connect(f"ws://127.0.0.1:{port or vouch.port()}/", open_timeout=5) as ws:
            ws.send(json.dumps(["REQ", "check", {"kinds": [30818], "limit": 1}]))
            while (said := json.loads(ws.recv(timeout=5)))[0] == "EVENT":
                pass
            return said == ["EOSE", "check"]
    except (OSError, TimeoutError, ValueError, WebSocketException):
        return False


def unpublished(now=None):
    """What is wrong with the root Vouch.sol holds, asked of Vouch's relay (its owed call), so of
    the contract it reads: None when it reads none, or the root is the ledger at the last day's end
    (ledger.day_end), or the day before's till the day's publish has posted (PUBLISHED_S)."""
    now = time.time() if now is None else now
    try:
        as_of = cli.post(f"http://127.0.0.1:{vouch.port()}", "owed",
                         {"address": "0x" + "0" * 40})["as_of"]
    except cli.Error as e:  # not answering is answers()'s to say
        return None if e.status is None or str(e) == ledger.NO_CHAIN else str(e)
    end = ledger.day_end(now)
    due = [ledger.date(ledger.day_of(end))]
    if now - end - 1 < PUBLISHED_S:
        due.append(ledger.date(ledger.day_of(end) - 1))
    if as_of in due:
        return None
    return f"Vouch.sol holds the ledger at {as_of}'s end, not {due[0]}'s: not published since"


def check(path, now=None):
    """What is wrong now, one line each: Vouch not answering, its backup missing or a day old, and
    where it reads a contract, the root there not the last day's ledger."""
    now = time.time() if now is None else now
    if answers():
        problems = [why] if (why := unpublished(now)) else []
    else:
        problems = [f"Vouch does not answer on :{vouch.port()}"]
    if not (made := made_backups(path)):
        problems.append("No backup yet")
    elif (old := now - made[-1][0]) > BACKUP_S:
        problems.append(f"The newest backup is {old / 3600:.0f} h old")
    return problems


def publish(path, now=None):
    """The day's publish (chain.publish_day) by Vouch's key to the contract the environment names,
    said in words."""
    try:
        if not (reader := chain.configured()):
            raise Error("No contract named: VOUCH_CONTRACT, on VOUCH_RPC")
    except ValueError as e:
        raise Error(str(e))
    if not (key := keys.secret("vouch", make=False)):
        raise Error(keys.NO_VOUCH)
    now = time.time() if now is None else now
    try:
        tx = chain.publish_day(reader, path, key, now)
    except (OSError, RuntimeError) as e:
        raise Error(f"Not published: {e}")
    day = ledger.date(ledger.day_of(ledger.day_end(now)))
    return f"Published the ledger at {day}'s end: {tx}" if tx else \
        f"Vouch.sol holds the ledger at {day}'s end already"


def weigh(path, now=None):
    """The reviewers' weights and the things' verdicts published by the weight key
    (weight.publish), said in words."""
    if not (key := keys.secret("weight", make=False)):
        raise Error(NO_WEIGHT)
    db.init(path)
    with db.connect(path) as c:
        reached, judged, kept = weight.publish(c, key, now)
    return (f"Weighed {reached} key{'s' * (reached != 1)} the seeds reach and judged {judged}"
            f" thing{'s' * (judged != 1)}: {kept} event{'s' * (kept != 1)} kept")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m vouch.admin")
    sub = parser.add_subparsers(dest="command", required=True)
    made = sub.add_parser("backup", help="the events, kept beside them in backups/")
    made.add_argument("--due", action="store_true", help="only when none is made or the newest"
                      " is a day old")
    put = sub.add_parser("restore", help="put a backup back, Vouch stopped")
    put.add_argument("backup", help="its folder's name in backups/")
    sub.add_parser("check", help="what is wrong now, one line each; nothing when all is well")
    sub.add_parser("publish", help="the ledger at the last day's end, to the contract"
                   " VOUCH_CONTRACT names, by Vouch's key")
    sub.add_parser("gather", help="what the MCP registry lists, read into the store: changed"
                   " since the last read; then what npm and PyPI say of each package version its"
                   " servers name, or a review names unlisted, not yet read; then x402's Bazaar,"
                   " whole once a day; then each listed host's ERC-8004 agent, every 30 days, and"
                   " each such agent's feedback")
    sub.add_parser("weigh", help="each reviewer's weight the seeds reach, and each thing's"
                   " verdict, as NIP-85's ranks by the weight key, VOUCH_KEY_WEIGHT, kept where"
                   " they changed")
    sent = sub.add_parser("indexnow", help="the pages new or changed since the last send, sent"
                          " to the search engines that take IndexNow")
    sent.add_argument("url", help="where Vouch is served: https://<its domain>")
    listed = sub.add_parser("listing", help="Vouch's entry in the MCP registry, its server.json")
    listed.add_argument("url", help="where Vouch is served: https://<its domain>")
    args = parser.parse_args(argv)
    path = db.path()
    try:
        if args.command == "backup":
            if not args.due or due(path):
                print(f"Backed up to {backup(path)}")
        elif args.command == "restore":
            print(f"Restored {args.backup}; what it replaced is in {restore(path, args.backup)}")
        elif args.command == "publish":
            print(publish(path))
        elif args.command == "gather":
            db.init(path)
            with db.connect(path) as c:
                pages, servers = gather.read(c, gather.fetch)
                print(f"{gather.REGISTRY}: {pages} page{'s' * (pages != 1)} read, {servers}"
                      f" server{'s' * (servers != 1)} listed or changed", flush=True)
                read, missing = gather.packages(c, gather.fetch)
                print(f"npm and PyPI: {read} package version{'s' * (read != 1)} read, {missing}"
                      " not found", flush=True)
                read = gather.bazaar(c, gather.fetch)
            if read:
                pages, resources = read
                print(f"{gather.BAZAAR}: {pages} page{'s' * (pages != 1)} read, {resources}"
                      f" resource{'s' * (resources != 1)} listed")
            else:
                print(f"{gather.BAZAAR}: read whole within a day, not read again", flush=True)
            with db.connect(path) as c:
                hosts, agents = erc8004.verify(c, int(time.time()), erc8004.ask,
                                               erc8004.token_uri)
                print(f"ERC-8004: {hosts} listed host{'s' * (hosts != 1)} asked, {agents} agent"
                      f"{'s' * (agents != 1)} verified as one's", flush=True)
                agents, read, rated, unread = erc8004.rate(c, int(time.time()),
                                                           erc8004.reputation)
            print(f"ERC-8004 feedback: {agents} agent{'s' * (agents != 1)} read, {read} feedback"
                  f"{'s' * (read != 1)}, {rated} rating{'s' * (rated != 1)}"
                  + (f", {unread} client{'s' * (unread != 1)} too long to read" if unread else ""))
        elif args.command == "weigh":
            print(weigh(path))
        elif args.command == "indexnow":
            db.init(path)
            with db.connect(path) as c:
                print(web.indexnow(c, args.url.rstrip("/"), web.post))
        elif args.command == "listing":
            from vouch import server  # the MCP SDK's, loaded for this alone
            print(json.dumps(server.listing(args.url.rstrip("/")), indent=2))
        else:
            problems = check(path)
            print("".join(f"{p}\n" for p in problems), end="")
            return 1 if problems else 0
    except Error as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
