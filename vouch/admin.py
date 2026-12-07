"""Vouch run on this box (CLAUDE.md, "Run"): its index backed up, put back from a backup, and
checked. Usage: python -m vouch.admin backup | restore <backup> | check"""
import argparse
import json
import re
import shutil
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from vouch import db, server

BACKUP_S = 26 * 3600  # a daily backup, and two hours' grace
KEEP = 30  # backups kept, the newest
STAMP = "%Y%m%d-%H%M%S"  # a backup's folder: when it was made, UTC


class Error(Exception):
    pass


def backups(path):
    return path.parent / "backups"


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime(STAMP)


def made_backups(path):
    """(when, folder) of each backup, oldest first."""
    found = [p for p in backups(path).glob("*") if re.fullmatch(r"\d{8}-\d{6}", p.name)]
    return sorted((datetime.strptime(p.name, STAMP).replace(tzinfo=timezone.utc).timestamp(), p)
                  for p in found)


def backup(path, now=None):
    """The index (SQLite's online backup, whole while Vouch writes) in backups/<UTC time>/ beside
    it, the newest KEEP kept. An index there is backed up as it is, never migrated first, so a
    change that migrates is undone from it; none there is made first, so a first start has its
    backup too."""
    if not path.exists():
        db.init(path)
    dest = backups(path) / stamp(time.time() if now is None else now)
    dest.mkdir(parents=True)
    src, out = sqlite3.connect(path), sqlite3.connect(dest / "vouch.db")
    src.backup(out)
    out.close(), src.close()
    for _, old in made_backups(path)[:-KEEP]:
        shutil.rmtree(old)
    return dest


def restore(path, name, now=None):
    """Puts a backup back, Vouch stopped; what it replaces goes to backups/<UTC time>-replaced/,
    so a restore is undone the same way."""
    src = backups(path) / name / "vouch.db"
    if not src.exists():
        raise Error(f"No backup {name} in {backups(path)}")
    if answers():
        raise Error(f"Stop Vouch first: it answers on :{server.port()} "
                    "(tmux kill-session -t vouch-web)")
    aside = backups(path) / f"{stamp(time.time() if now is None else now)}-replaced"
    aside.mkdir(parents=True)
    if path.exists():
        path.rename(aside / "vouch.db")
    shutil.copy2(src, path)
    return aside


def answers(port=None):
    """Whether Vouch answers its calls on this box: show, of an id it holds no record of."""
    asked = urllib.request.Request(f"http://127.0.0.1:{port or server.port()}/api/show",
                                   data=b'{"id": "0x"}')
    try:
        urllib.request.urlopen(asked, timeout=5)
    except urllib.error.HTTPError as e:
        try:
            return e.code == 404 and json.loads(e.read())["error"] == "no record 0x"
        except (OSError, ValueError, KeyError, TypeError):
            return False
    except OSError:
        return False
    return False


def check(path, now=None):
    """What is wrong now, one line each: Vouch not answering, its backup missing or a day old."""
    now = time.time() if now is None else now
    problems = [] if answers() else [f"Vouch does not answer on :{server.port()}"]
    if not (made := made_backups(path)):
        problems.append("No backup yet")
    elif (old := now - made[-1][0]) > BACKUP_S:
        problems.append(f"The newest backup is {old / 3600:.0f} h old")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m vouch.admin")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("backup", help="the index, kept beside it in backups/")
    put = sub.add_parser("restore", help="put a backup back, Vouch stopped")
    put.add_argument("backup", help="its folder's name in backups/")
    sub.add_parser("check", help="what is wrong now, one line each; nothing when all is well")
    args = parser.parse_args(argv)
    path = db.path()
    try:
        if args.command == "backup":
            print(f"Backed up to {backup(path)}")
        elif args.command == "restore":
            print(f"Restored {args.backup}; what it replaced is in {restore(path, args.backup)}")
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
