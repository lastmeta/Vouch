"""Vouch run on this box (CLAUDE.md, "Run"): served by services.sh, its events backed up at each
start and each day, put back from a backup, and checked."""
import json
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from vouch import admin, chain, db, keys, store
from conftest import VOUCH, ending

T = 1_800_000_000  # a now, fixed
REPO = Path(__file__).parent.parent


@pytest.fixture
def index(tmp_path, monkeypatch):
    """The events' file as VOUCH_DB names it, not made yet; Vouch stopped unless a test says, and
    reading no chain."""
    path = tmp_path / "vouch" / "events.db"
    monkeypatch.setenv("VOUCH_DB", str(path))
    monkeypatch.setattr(admin, "answers", lambda port=None: False)
    monkeypatch.setattr(admin, "unpublished", lambda now=None: None)
    return path


def write(path, who, content="hello"):
    db.init(path)
    with db.connect(path) as c:
        assert store.accept(c, who.sign(1, content))[0]


def events(path):
    c = sqlite3.connect(path)
    try:
        return c.execute("select count(*) from events").fetchone()[0]
    finally:
        c.close()


def test_a_backup_holds_the_events_as_they_were(index, ann):
    write(index, ann)
    dest = admin.backup(index, now=T)
    write(index, ann, "again")
    assert dest == index.parent / "backups" / "20270115-080000"
    assert events(dest / "events.db") == 1 and events(index) == 2


def test_a_backup_that_fails_is_removed_so_the_newest_is_still_whole(index):
    """A backup the disk fills under (each file capped here at 16 KB, a store far more) leaves no
    folder that check, the rotation, pull-backups.sh or a restore would take for a backup."""
    whole = admin.backup(index, now=T)
    failed = subprocess.run([sys.executable, "-c", "import resource, sys\n"
                             "from vouch import admin\n"
                             "resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 14, 1 << 14))\n"
                             "sys.exit(admin.main(['backup']))"], cwd=REPO, capture_output=True)
    assert failed.returncode == 1
    assert [p.name for p in (index.parent / "backups").iterdir()] == [whole.name]


def test_the_first_start_makes_the_events_file_and_backs_it_up(index):
    dest = admin.backup(index, now=T)
    assert events(index) == 0 and events(dest / "events.db") == 0


def test_a_backup_keeps_the_chains_state_beside_the_events_whole(index, monkeypatch):
    """vouch-chain's state, read again when a read lands in anvil's rewrite of it."""
    assert not (admin.backup(index, now=T) / "chain.json").exists()  # no chain here
    state = index.with_name("chain.json")
    state.write_text('{"block": {"number": "0x1"}, "accou')  # mid-write
    monkeypatch.setattr(admin.time, "sleep", lambda s: state.write_text('{"block": {"number": "0x1"}}'))
    assert (admin.backup(index, now=T + 1) / "chain.json").read_text() == '{"block": {"number": "0x1"}}'


def test_the_newest_30_backups_are_kept_and_the_old_indexs_never_rotated_out(index):
    old = index.parent / "backups" / "20261207-031107"
    old.mkdir(parents=True)
    (old / "vouch.db").write_bytes(b"the old design's index")
    made = [admin.backup(index, now=T + hour * 3600).name for hour in range(32)]
    assert sorted(p.name for p in (index.parent / "backups").iterdir()) == [old.name, *made[2:]]


def test_vouch_keep_names_how_many_are_kept(index, monkeypatch):
    """The server keeps fewer (deploy/compose.yml's backup); the dev box, KEEP."""
    monkeypatch.setenv("VOUCH_KEEP", "3")
    made = [admin.backup(index, now=T + hour * 3600).name for hour in range(5)]
    assert sorted(p.name for p in (index.parent / "backups").iterdir()) == made[2:]


def test_a_restore_brings_the_backup_back_and_keeps_what_it_replaced(index, ann):
    dest = admin.backup(index, now=T)
    write(index, ann)
    aside = admin.restore(index, dest.name, now=T + 60)
    assert aside == index.parent / "backups" / "20270115-080100-replaced"
    assert events(index) == 0 and events(aside / "events.db") == 1


def killed_after_a_write(path):
    """A relay killed after a write, never closed: what it wrote is in its write-ahead log alone."""
    subprocess.run([sys.executable, "-c", "import os, sqlite3, sys\n"
                    "c = sqlite3.connect(sys.argv[1])\n"
                    "c.execute('pragma wal_autocheckpoint = 0')\n"
                    "c.execute(\"insert into chain_read values ('x', 1)\")\n"
                    "c.commit()\n"
                    "os._exit(0)", str(path)], check=True)
    assert path.with_name("events.db-wal").exists()


def chain_reads(path):
    c = sqlite3.connect(path)
    try:
        return c.execute("select count(*) from chain_read").fetchone()[0]
    finally:
        c.close()


def test_a_restore_moves_the_log_a_killed_relay_left_aside_with_what_it_replaced(index):
    """A relay killed after a write leaves its write-ahead log: left beside the backup put back,
    SQLite would replay it there."""
    dest = admin.backup(index, now=T)
    killed_after_a_write(index)
    aside = admin.restore(index, dest.name, now=T + 60)
    assert not index.with_name("events.db-wal").exists()
    assert chain_reads(index) == 0 and chain_reads(aside / "events.db") == 1


def test_a_restore_undone_brings_back_what_the_log_it_moved_aside_holds(index):
    """restore <stamp>-replaced puts the store back as it was, its write-ahead log too, so what a
    killed relay wrote is not lost."""
    dest = admin.backup(index, now=T)
    killed_after_a_write(index)
    aside = admin.restore(index, dest.name, now=T + 60)
    admin.restore(index, aside.name, now=T + 120)
    assert chain_reads(index) == 1


def test_a_restore_refuses_while_another_process_holds_the_store(index, ann):
    """A relay holds its store's lock as it serves (db.hold), from whatever container or network
    it runs in: a restore refuses while another process holds it, and moves nothing."""
    dest = admin.backup(index, now=T)
    write(index, ann)
    holder = subprocess.Popen([sys.executable, "-c", "import sys, time\n"
                               "from vouch import db\n"
                               "held = db.hold(sys.argv[1])\n"
                               "print(held is not None, flush=True)\n"
                               "time.sleep(60)", str(index)],
                              cwd=REPO, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline() == "True\n"
        with pytest.raises(admin.Error, match="Stop Vouch first"):
            admin.restore(index, dest.name, now=T + 60)
        assert events(index) == 1 and [*(index.parent / "backups").iterdir()] == [dest]
    finally:
        holder.kill()
        holder.wait(10)
    admin.restore(index, dest.name, now=T + 60)
    assert events(index) == 0


def test_a_restore_of_no_such_backup_says_so_and_moves_nothing(index, ann, capsys):
    write(index, ann)
    assert admin.main(["restore", "20200101-000000"]) == 1
    assert "No backup 20200101-000000" in capsys.readouterr().err
    assert events(index) == 1 and not (index.parent / "backups").exists()


def test_check_names_vouch_not_answering_and_a_backup_missing_or_a_day_old(index, monkeypatch):
    assert admin.check(index, now=T) == ["Vouch does not answer on :8790", "No backup yet"]
    admin.backup(index, now=T)
    monkeypatch.setattr(admin, "answers", lambda port=None: True)
    assert admin.check(index, now=T + 26 * 3600) == []
    assert admin.check(index, now=T + 27 * 3600) == ["The newest backup is 27 h old"]


def test_a_backup_is_due_when_there_is_none_or_the_newest_is_a_day_old(index):
    """What the backup loops look for each hour, so a backup comes a day after the last whenever
    a loop started: one that slept a day first left the box rebooted 12-18 a day without."""
    assert admin.due(index, now=T)
    admin.backup(index, now=T)
    assert not admin.due(index, now=T + 24 * 3600 - 1)
    assert admin.due(index, now=T + 24 * 3600)


def test_the_cli_backs_up_when_due_and_else_says_nothing(index, capsys):
    assert admin.main(["backup", "--due"]) == 0 and "Backed up to" in capsys.readouterr().out
    assert admin.main(["backup", "--due"]) == 0 and capsys.readouterr().out == ""
    assert len(admin.made_backups(index)) == 1


def test_the_check_asks_nothing_of_a_chain_where_vouch_reads_none(vouch, monkeypatch):
    monkeypatch.setenv("VOUCH_PORT", str(vouch.port))
    assert admin.unpublished() is None


def test_the_cli_check_prints_each_problem_or_nothing(index, monkeypatch, capsys):
    monkeypatch.setattr(admin, "answers", lambda port=None: True)
    assert admin.main(["check"]) == 1 and capsys.readouterr().out == "No backup yet\n"
    assert admin.main(["backup"]) == 0 and "backups" in capsys.readouterr().out
    assert admin.main(["check"]) == 0 and capsys.readouterr().out == ""


def test_weigh_publishes_the_weights_by_the_weight_key_which_it_never_makes(index, keyfile,
                                                                            monkeypatch, capsys):
    """python -m vouch.admin weigh: each key the seeds reach ranked by VOUCH_KEY_WEIGHT, the
    environment's or the key file's; with neither it says so and makes none, as a key made where
    a server runs is lost with its container and the next signs as another."""
    assert admin.main(["weigh"]) == 1 and "VOUCH_KEY_WEIGHT" in capsys.readouterr().err
    assert not keyfile.exists()
    monkeypatch.setenv("VOUCH_KEY_WEIGHT", "0x" + "11" * 32)
    assert admin.main(["weigh"]) == 0
    assert capsys.readouterr().out == (
        "Weighed 0 keys the seeds reach and judged 0 things: 1 event kept\n")
    assert admin.main(["weigh"]) == 0  # its profile kept already, no rank changed
    assert capsys.readouterr().out == (
        "Weighed 0 keys the seeds reach and judged 0 things: 0 events kept\n")


def test_vouch_serves_this_box_on_its_port_and_answers_says_so(tmp_path, monkeypatch):
    """python -m vouch.server, as services.sh starts it: on 127.0.0.1 at VOUCH_PORT, the events
    at VOUCH_DB made as it starts, Vouch's key the environment's or else the key file's, the
    answers is a REQ over
    WebSocket answered to its EOSE. With no key it refuses to start, saying so, where it made
    one in the key file: answers signed by a key made there are signed by someone not Vouch."""
    with socket.socket() as s, socket.socket() as o:
        s.bind(("127.0.0.1", 0))
        o.bind(("127.0.0.1", 0))
        port, other = s.getsockname()[1], o.getsockname()[1]
    assert not admin.answers(port)
    path, keyfile = tmp_path / "events.db", tmp_path / ".config/agent-keys/keys.env"
    env = {"PATH": "/usr/bin:/bin", "VOUCH_DB": str(path), "VOUCH_PORT": str(port),
           "HOME": str(tmp_path)}
    refused = subprocess.run([sys.executable, "-m", "vouch.server"], cwd=REPO, env=env,
                             capture_output=True, text=True, timeout=60)
    assert (refused.returncode, refused.stderr) == (1, keys.missing("vouch") + "\n")
    assert not keyfile.exists() and not path.exists()
    served = subprocess.Popen([sys.executable, "-m", "vouch.server"], cwd=REPO,
                              env=env | {"VOUCH_KEY_VOUCH": "0x" + VOUCH.secret},
                              stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 120  # its start took 20 s at load 24 (12-20)
        while served.poll() is None and not admin.answers(port) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert admin.answers(port) and events(path) == 0 and not keyfile.exists()
        said = urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{port}/", headers={"Accept": "application/nostr+json"}))
        assert json.load(said)["pubkey"] == VOUCH.pubkey
        # a restore that cannot reach it, as docker compose run's own network cannot, refuses
        monkeypatch.setenv("VOUCH_PORT", str(other))
        dest = admin.backup(path, now=T)
        with pytest.raises(admin.Error, match="Stop Vouch first"):
            admin.restore(path, dest.name, now=T + 60)
        again = subprocess.run([sys.executable, "-m", "vouch.server"], cwd=REPO,
                               env=env | {"VOUCH_KEY_VOUCH": "0x" + VOUCH.secret,
                                          "VOUCH_PORT": str(other)},
                               capture_output=True, text=True, timeout=60)
        assert (again.returncode, again.stderr) == (1, f"Vouch already serves {path}\n")
    finally:
        served.terminate()
        served.wait(10)


def services(tmp_path, contract=""):
    """services.sh, its contract named when one is given, run against stand-ins for tmux, anvil, the
    venv's Python, date and sleep (none real, and tmux pointed at a folder of its own; the second
    sleep ends the loop it is in): (run, the sessions it started, each name to its command)."""
    site, bin_, log, made = tmp_path / "site", tmp_path / "bin", tmp_path / "log", tmp_path / "made"
    (site / ".venv/bin").mkdir(parents=True)
    (tmp_path / ".foundry/bin").mkdir(parents=True)
    bin_.mkdir()
    text = (REPO / "services.sh").read_text()
    (site / "services.sh").write_text(re.sub(r"\ncontract=\S* ", f"\ncontract={contract} ", text))
    (site / "services.sh").chmod(0o755)

    def stand_in(path, body):
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
    stand_in(bin_ / "tmux", f'case "$1" in has-session) [ -n "$UP" ];; '
                            f"new-session) printf '%s\\0%s\\0' \"$4\" \"$7\" >> {made};; esac")
    stand_in(site / ".venv/bin/python",
             f'echo "python $*${{VOUCH_CONTRACT:+ on $VOUCH_CONTRACT}}" >> {log}')
    stand_in(tmp_path / ".foundry/bin/anvil", f'echo "anvil $*" >> {log}')
    stand_in(bin_ / "python", f'echo "python $*" >> {log}')  # the server's (deploy/compose.yml)
    stand_in(bin_ / "date", f"echo {T}")
    stand_in(bin_ / "sleep", f'echo "sleep $1" >> {log}; [ $(grep -c ^sleep {log}) -lt 2 ] || kill $PPID')
    env = {"PATH": f"{bin_}:/usr/bin:/bin", "TMUX_TMPDIR": str(tmp_path), "HOME": str(tmp_path)}

    def run(cmd, **more):
        log.write_text("")
        subprocess.run(ending(10, "bash", "-c", cmd), cwd=site, env=env | more)
        return log.read_text().splitlines()
    made.write_text("")
    run(f"{site}/services.sh")
    started = dict(zip(*[iter(made.read_text().split("\0")[:-1])] * 2))
    made.write_text("")
    run(f"{site}/services.sh", UP="1")
    assert made.read_text() == ""  # a session up is left be
    return run, started


def test_a_read_left_open_never_blocks_the_relays_writes(tmp_path):
    """The store keeps SQLite's write-ahead log: a reader mid-statement (a dashboard held one
    across its calls to the relay, which then could not write and failed) and a writer go on
    together, the reader seeing the store as it began."""
    path = tmp_path / "events.db"
    db.init(path)
    reader = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=0)
    with db.connect(path) as c:
        c.execute("insert into chain_read values ('a', 1), ('b', 1)")
    rows = reader.execute("select contract from chain_read")
    rows.fetchone()  # a statement open, as a loop broken out of leaves it
    with db.connect(path) as c:
        c.execute("pragma busy_timeout = 0")
        c.execute("insert into chain_read values ('c', 1)")
    assert [r for r in rows] == [("b",)]
    reader.close()


def test_every_start_makes_a_backup_first(tmp_path):
    """vouch-web backs up, then serves and serves again when it dies; vouch-backup backs up when
    one is due, looked for each hour; with no contract named, the ledger is test VOUCH's and
    nothing is published."""
    run, started = services(tmp_path)
    assert set(started) == {"vouch-chain", "vouch-web", "vouch-backup", "vouch-gather"}
    backup, serve = "python -m vouch.admin backup", "python -m vouch.server"
    assert run(started["vouch-web"]) == [backup, serve, "sleep 5", serve, "sleep 5"]
    assert run(started["vouch-backup"]) == [f"{backup} --due", "sleep 3600"] * 2
    box = re.search(r'\n  backup:\n(?:    .*\n)*?    command: sh -c "(.*)"',
                    (REPO / "deploy/compose.yml").read_text())[1]
    assert run(box) == run(started["vouch-backup"])  # the server's loop, a reboot's start too


def test_gather_reads_the_registry_at_its_start_and_each_day_after_then_weighs(tmp_path):
    """vouch-gather reads what the MCP registry lists at once, its first read whole, then each day
    what changed since; after each read, the reviewers' weights published."""
    run, started = services(tmp_path)
    day = ["python -m vouch.admin gather", "python -m vouch.admin weigh", "sleep 86400"]
    assert run(started["vouch-gather"]) == day * 2


def test_vouchs_chain_keeps_its_state_and_starts_again_when_it_dies(tmp_path):
    """vouch-chain serves chain.LOCAL's RPC, mines each transaction and a block each 5 minutes,
    and keeps its state on /shared across its restarts."""
    run, started = services(tmp_path)
    anvil = ("anvil --port 8547 --mixed-mining --block-time 300 --state /shared/vouch/chain.json"
             " --state-interval 30 -q")
    assert chain.RPC[chain.LOCAL] == "http://127.0.0.1:8547"
    assert run(started["vouch-chain"]) == [anvil, "sleep 5", anvil, "sleep 5"]


def test_where_a_contract_is_named_vouch_reads_it_and_publishes_at_each_start_and_day(tmp_path):
    """The relay and the publisher read the contract services.sh names; vouch-publish publishes
    at its start, then 16 minutes after each UTC midnight, when the day before is settled."""
    run, started = services(tmp_path, "0xabc")
    assert set(started) == {"vouch-chain", "vouch-web", "vouch-backup", "vouch-gather",
                            "vouch-publish"}
    assert run(started["vouch-web"])[1] == "python -m vouch.server on 0xabc"
    publish, wait = "python -m vouch.admin publish on 0xabc", "sleep 58560"  # T is 08:00 UTC
    assert run(started["vouch-publish"]) == [publish, wait, publish, wait]


def test_listing_prints_the_registrys_entry_for_a_domain(capsys):
    """What publishes Vouch in the MCP registry, its server.json, made for the domain given."""
    from vouch import server
    assert admin.main(["listing", "https://vouchindex.dev"]) == 0
    assert json.loads(capsys.readouterr().out) == server.listing("https://vouchindex.dev")
