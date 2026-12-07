"""Vouch run on this box (CLAUDE.md, "Run"): served by services.sh, its index backed up at each
start and each day, put back from a backup, and checked."""
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from vouch import admin, db

T = 1_800_000_000  # a now, fixed
REPO = Path(__file__).parent.parent


@pytest.fixture
def index(tmp_path, monkeypatch):
    """The index's file as VOUCH_DB names it, not made yet; Vouch stopped unless a test says."""
    path = tmp_path / "vouch" / "vouch.db"
    monkeypatch.setenv("VOUCH_DB", str(path))
    monkeypatch.setattr(admin, "answers", lambda port=None: False)
    return path


def listings(path):
    c = sqlite3.connect(path)
    try:
        return c.execute("select count(*) from listings").fetchone()[0]
    finally:
        c.close()


def test_a_backup_holds_the_index_as_it_was(index, ann):
    db.init(index)
    with db.connect(index) as c:
        ann.write(c, "listing")
    dest = admin.backup(index, now=T)
    with db.connect(index) as c:
        ann.write(c, "listing", name="Mailer 2")
    assert dest == index.parent / "backups" / "20270115-080000"
    assert listings(dest / "vouch.db") == 1 and listings(index) == 2


def test_the_first_start_makes_the_index_and_backs_it_up(index):
    dest = admin.backup(index, now=T)
    assert listings(index) == 0 and listings(dest / "vouch.db") == 0


def test_the_newest_30_backups_are_kept(index):
    made = [admin.backup(index, now=T + hour * 3600).name for hour in range(32)]
    assert sorted(p.name for p in (index.parent / "backups").iterdir()) == made[2:]


def test_a_restore_brings_the_backup_back_and_keeps_what_it_replaced(index, ann):
    dest = admin.backup(index, now=T)
    with db.connect(index) as c:
        ann.write(c, "listing")
    aside = admin.restore(index, dest.name, now=T + 60)
    assert aside == index.parent / "backups" / "20270115-080100-replaced"
    assert listings(index) == 0 and listings(aside / "vouch.db") == 1


def test_a_restore_refuses_while_vouch_answers(index, monkeypatch):
    dest = admin.backup(index, now=T)
    monkeypatch.setattr(admin, "answers", lambda port=None: True)
    with pytest.raises(admin.Error, match="Stop Vouch first"):
        admin.restore(index, dest.name, now=T + 60)


def test_a_restore_of_no_such_backup_says_so_and_moves_nothing(index, ann, capsys):
    db.init(index)
    with db.connect(index) as c:
        ann.write(c, "listing")
    assert admin.main(["restore", "20200101-000000"]) == 1
    assert "No backup 20200101-000000" in capsys.readouterr().err
    assert listings(index) == 1 and not (index.parent / "backups").exists()


def test_check_names_vouch_not_answering_and_a_backup_missing_or_a_day_old(index, monkeypatch):
    assert admin.check(index, now=T) == ["Vouch does not answer on :8790", "No backup yet"]
    admin.backup(index, now=T)
    monkeypatch.setattr(admin, "answers", lambda port=None: True)
    assert admin.check(index, now=T + 26 * 3600) == []
    assert admin.check(index, now=T + 27 * 3600) == ["The newest backup is 27 h old"]


def test_the_cli_check_prints_each_problem_or_nothing(index, monkeypatch, capsys):
    monkeypatch.setattr(admin, "answers", lambda port=None: True)
    assert admin.main(["check"]) == 1 and capsys.readouterr().out == "No backup yet\n"
    assert admin.main(["backup"]) == 0 and "backups" in capsys.readouterr().out
    assert admin.main(["check"]) == 0 and capsys.readouterr().out == ""


def test_vouch_serves_this_box_on_its_port_and_answers_says_so(tmp_path):
    """python -m vouch.server, as services.sh starts it: on 127.0.0.1 at VOUCH_PORT, the index at
    VOUCH_DB made as it starts."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert not admin.answers(port)
    path = tmp_path / "vouch.db"
    served = subprocess.Popen([sys.executable, "-m", "vouch.server"], cwd=REPO,
                              env={"PATH": "/usr/bin:/bin", "VOUCH_DB": str(path),
                                   "VOUCH_PORT": str(port)}, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if admin.answers(port):
                break
            time.sleep(0.1)
        assert admin.answers(port) and listings(path) == 0
    finally:
        served.terminate()
        served.wait(10)


def test_every_start_makes_a_backup_first(tmp_path):
    """services.sh run against stand-ins for tmux, the venv's Python and sleep (none real, and tmux
    pointed at a folder of its own): vouch-web backs up, then serves and serves again when it
    dies; vouch-backup backs up after each day; a session up is left be."""
    site, bin_, log, made = tmp_path / "site", tmp_path / "bin", tmp_path / "log", tmp_path / "made"
    (site / ".venv/bin").mkdir(parents=True)
    bin_.mkdir()
    shutil.copy(REPO / "services.sh", site)

    def stand_in(path, body):
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
    stand_in(bin_ / "tmux", f'case "$1" in has-session) [ -n "$UP" ];; '
                            f"new-session) printf '%s\\0%s\\0' \"$4\" \"$7\" >> {made};; esac")
    stand_in(site / ".venv/bin/python", f'echo "python $*" >> {log}')
    stand_in(bin_ / "sleep", f'echo "sleep $1" >> {log}; [ $(grep -c ^sleep {log}) -lt 2 ] || kill $PPID')
    env = {"PATH": f"{bin_}:/usr/bin:/bin", "TMUX_TMPDIR": str(tmp_path), "HOME": str(tmp_path)}

    def run(cmd, **more):
        log.write_text("")
        subprocess.run(["bash", "-c", cmd], cwd=site, env=env | more, timeout=10)
        return log.read_text().splitlines()
    run(f"{site}/services.sh")
    started = dict(zip(*[iter(made.read_text().split("\0")[:-1])] * 2))
    assert set(started) == {"vouch-web", "vouch-backup"}
    backup, serve = "python -m vouch.admin backup", "python -m vouch.server"
    assert run(started["vouch-web"]) == [backup, serve, "sleep 5", serve, "sleep 5"]
    assert run(started["vouch-backup"]) == ["sleep 86400", backup, "sleep 86400"]
    made.write_text("")
    run(f"{site}/services.sh", UP="1")
    assert made.read_text() == ""
