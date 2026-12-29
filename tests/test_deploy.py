"""deploy/: a ship's scripts on the box (RUNBOOK.md), run here against a stand-in docker that says
what it was asked and fails what a test says."""
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from conftest import ending

DEPLOY = Path(__file__).parent.parent / "deploy"
DOCKER = r"""#!/usr/bin/env bash
echo "$*" >> "$DOCKER_LOG"
case "$*" in
  *"compose run"*) [ -z "$FAIL_BACKUP" ] || { echo "no space left on device" >&2; exit 1; }
    echo "Backed up to /shared/vouch/backups/20261211-000000";;
  *"compose ps"*) fmt=$(sed -n 's/.*--format \([^ ]*\).*/\1/p' <<<"$*")
    [ -z "$RUNS" ] || echo "${fmt//\{\{.Image\}\}/$RUNS}";;
esac
"""


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A box's /root: vouch/ as a ship left it, tag old running, and docker a stand-in on PATH."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "docker").write_text(DOCKER)
    (bin_ / "docker").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    monkeypatch.setenv("DOCKER_LOG", str(tmp_path / "docker.log"))
    here = tmp_path / "root" / "vouch"
    here.mkdir(parents=True)
    write(here, "old")
    shutil.copy(DEPLOY / "up.sh", here)
    return tmp_path


def write(folder, tag):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".env").write_text(f"TAG={tag}\nVOUCH_DOMAIN=vouch.invalid\n")
    (folder / "compose.yml").write_text(f"# {tag}'s\n")
    (folder / "Caddyfile").write_text(f"# {tag}'s\n")


def asked(box):
    return (box / "docker.log").read_text().splitlines()


def test_a_deploy_runs_what_its_folder_holds_once_its_backup_is_made(box):
    write(box / "next", "new")
    run = subprocess.run(["bash", box / "root/vouch/up.sh", box / "next"],
                         capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    for f in (".env", "compose.yml", "Caddyfile"):
        assert (box / "root/vouch" / f).read_text() == (box / "next" / f).read_text()
    said = asked(box)
    assert said.index("compose stop web") < next(
        i for i, a in enumerate(said) if a.startswith("compose run")) < next(
        i for i, a in enumerate(said) if a.startswith("compose up"))


def test_a_deploy_refused_for_want_of_a_backup_leaves_what_ran_named_and_running(box, monkeypatch):
    """With no backup up.sh deploys nothing: web is started again on what ran, so .env, compose.yml
    and the Caddyfile still say what runs (the review's, check-live read the new tag as running)."""
    monkeypatch.setenv("FAIL_BACKUP", "1")
    write(box / "next", "new")
    run = subprocess.run(["bash", box / "root/vouch/up.sh", box / "next"],
                         capture_output=True, text=True)
    assert run.returncode == 1 and "no backup, so no deploy" in run.stderr
    for f in (".env", "compose.yml", "Caddyfile"):
        assert "old" in (box / "root/vouch" / f).read_text()
    said = asked(box)
    assert said[-1] == "compose start web" and not any(a.startswith("compose up") for a in said)


def test_on_a_docker_others_share_a_deploy_prunes_none_of_theirs(box, monkeypatch):
    """SHARED=1, the trial on the dev box's Docker (RUNBOOK.md, "On this box first"): no other's
    dangling image or build cache goes, as it does on the box."""
    write(box / "next", "new")
    for shared, prunes in (("", True), ("1", False)):
        monkeypatch.setenv("SHARED", shared)
        (box / "docker.log").unlink(missing_ok=True)
        run = subprocess.run(["bash", box / "root/vouch/up.sh", box / "next"],
                             capture_output=True, text=True)
        assert run.returncode == 0, run.stderr
        said = asked(box)
        assert ("image prune -f" in said and "builder prune -af --filter until=24h" in said) == prunes
        assert prunes or not any("prune" in a for a in said)


def test_a_first_deploy_stops_nothing(box):
    """Before a first ship the folder has .env alone (setup.sh's), so there is no web to stop."""
    for f in ("compose.yml", "Caddyfile"):
        (box / "root/vouch" / f).unlink()
    write(box / "next", "new")
    run = subprocess.run(["bash", box / "root/vouch/up.sh", box / "next"],
                         capture_output=True, text=True)
    assert run.returncode == 0 and not run.stderr, run.stderr
    assert "compose stop web" not in asked(box)


def check_live(box, tag, runs):
    """check-live.sh's line on the tag, the box a folder here and its web running runs's image."""
    env = {**os.environ, "BOX": f"env -C {box / 'root'} bash -c", "AT": "127.0.0.1",
           "RUNS": runs}
    run = subprocess.run(ending(120, DEPLOY / "check-live.sh", tag), capture_output=True,
                         text=True, env=env)
    return next(line for line in run.stdout.splitlines() if "the box runs" in line)


def test_check_live_says_the_tag_web_runs_not_the_one_env_names(box):
    write(box / "root/vouch", "new")  # .env moved on, web still on old: a refused ship's
    assert check_live(box, "new", "vouch-web:old") == "✗ the box runs old, not new"
    assert check_live(box, "old", "vouch-web:old") == "✓ the box runs old"
    assert check_live(box, "new", "") == "✗ the box runs no web, not new"


def test_check_live_says_a_restart_the_box_has_left_waiting(box, tmp_path):
    """The box restarts itself where an update calls for it (setup.sh): the file that says so,
    two days old, is a restart that never came."""
    waiting = tmp_path / "reboot-required"
    env = {**os.environ, "BOX": f"env -C {box / 'root'} bash -c", "AT": "127.0.0.1",
           "RUNS": "vouch-web:old", "REBOOT": str(waiting)}

    def said():
        run = subprocess.run(ending(120, DEPLOY / "check-live.sh", "old"), capture_output=True,
                             text=True, env=env)
        return [line for line in run.stdout.splitlines() if "restart" in line]

    assert said() == ["✓ no restart is overdue on the box"]  # none called for
    waiting.write_text("*** System restart required ***\n")
    assert said() == ["✓ no restart is overdue on the box"]  # tonight's hour takes it
    two_days = time.time() - 49 * 3600
    os.utime(waiting, (two_days, two_days))
    assert said()[0].startswith("✗ a restart has waited 2 days on the box")


def stand_in_box(tmp_path):
    """deploy/ copied, its pull-backups.sh pointed at folders here (here/ for the backups, pds/
    for the PDS's copies), so no run of it touches the real ones, beside a stand-in for the box:
    box.sh runs each command here, the box's backups a folder (box/), one made now, and the PDS's
    volume another (volume/, its account database in it), named by a docker of its own that knows
    only `docker volume inspect` of vouch_pds-data. Returns the folders and a run of it. Lit's
    tests/test_ops.py stand_in_box, ported."""
    import sqlite3
    import time
    d = {n: tmp_path / n for n in ("deploy", "bin", "box", "volume", "here", "pds")}
    for p in d.values():
        p.mkdir()
    for f in DEPLOY.iterdir():
        if f.is_file() and f.name != "box.sh":
            shutil.copy(f, d["deploy"])
    pull = d["deploy"] / "pull-backups.sh"
    script = pull.read_text()
    for real, here in (("/shared/vouch-live/backups", d["here"]), ("/shared/vouch-live/pds", d["pds"])):
        assert real in script
        script = script.replace(real, str(here))
    pull.write_text(script)
    (d["deploy"] / "box.sh").write_text(f'#!/bin/sh\n[ "$1" = --rsh ] && shift 2\n'  # rsync's
                                        f'cd {d["box"]} && sh -c "$(echo "$*" | sed '
                                        f'"s#/shared/vouch/backups#{d["box"]}#g")"\n')
    (d["bin"] / "docker").write_text('#!/bin/sh\n[ "$*" = "volume inspect -f {{.Mountpoint}} '
                                     f'vouch_pds-data" ] && echo {d["volume"]}\n')
    for f in (pull, d["deploy"] / "box.sh", d["bin"] / "docker"):
        f.chmod(0o755)
    (d["box"] / time.strftime("%Y%m%d-%H%M%S", time.gmtime())).mkdir()
    with sqlite3.connect(d["volume"] / "account.sqlite") as c:
        c.execute("create table actor (did text)")
        c.execute("insert into actor values ('did:plc:vouch')")
    c.close()
    d["run"] = lambda: subprocess.run(ending(30, pull), capture_output=True, text=True,
                                      env={"PATH": f"{d['bin']}:/usr/bin:/bin"})
    return d


def pds_copy(path):
    """A PDS copy's members (each name and the file's bytes, None for a folder)."""
    import tarfile
    with tarfile.open(path) as t:
        return {m.name: m.isfile() and t.extractfile(m).read() or None for m in t.getmembers()}


def test_a_newer_backup_comes_here_whole_only_what_changed_sent(tmp_path):
    """The store is 1.4 GB (12-26), sent whole daily it took over a minute and 310 MB of the
    month's data cap: the newest here is the basis, and only what differs crosses."""
    d = stand_in_box(tmp_path)
    store = os.urandom(3_000_000)  # that no compression makes small
    before = d["here"] / "20000101-000000"
    before.mkdir()
    (before / "events.db").write_bytes(store)
    newest = next(d["box"].iterdir())
    (newest / "events.db").write_bytes(store + os.urandom(4096))
    (d["bin"] / "rsync").write_text('#!/bin/sh\n[ "$1" = --server ] && exec /usr/bin/rsync "$@"\n'
                                    f'exec /usr/bin/rsync --stats "$@" >{tmp_path}/stats\n')
    (d["bin"] / "rsync").chmod(0o755)
    run = d["run"]()
    assert (run.returncode, run.stderr) == (0, "")
    assert (d["here"] / newest.name / "events.db").read_bytes() == \
        (newest / "events.db").read_bytes()
    assert sorted(p.name for p in d["here"].iterdir()) == ["20000101-000000", newest.name]
    stats = (tmp_path / "stats").read_text()
    sent = int(re.search(r"Total bytes received: ([\d,]+)", stats)[1].replace(",", ""))
    assert sent < 200_000, stats


def test_the_pds_is_pulled_whole_each_sqlite_file_by_its_online_backup(tmp_path):
    """Bluesky's PDS, the home of Vouch's own account there, has no copy off the box but this
    pull's: its volume, copied on the box, lands here whole, in a folder its own user alone
    reads (its signing keys are in it). Each SQLite file by SQLite's online backup, so a row
    still in its WAL is in the copy; the WAL and shared-memory files left out, and blocks/tempt, the uploads'
    staging; the rest as it is."""
    import sqlite3
    d = stand_in_box(tmp_path)
    actor, v = "actors/fe/did:plc:vouch", d["volume"]
    (v / actor).mkdir(parents=True)
    (v / actor / "key").write_bytes(b"signing key")
    sqlite3.connect(v / actor / "store.sqlite").execute("create table record (uri text)").close()
    for f in ("blocks/did:plc:vouch/bafkrei", "blocks/tempt/did:plc:vouch/half"):
        (v / f).parent.mkdir(parents=True, exist_ok=True)
        (v / f).write_bytes(b"blob")
    live = sqlite3.connect(v / "account.sqlite")  # held open, so its WAL is not checkpointed
    live.execute("pragma journal_mode=wal")
    live.execute("insert into actor values ('did:plc:in-the-wal')")
    live.commit()
    assert (v / "account.sqlite-wal").stat().st_size
    r = d["run"]()
    live.close()
    assert r.returncode == 0, r.stdout + r.stderr
    [copy] = d["pds"].iterdir()
    assert copy.stat().st_mode & 0o777 == 0o600
    files = {n: b for n, b in pds_copy(copy).items() if b is not None}
    assert sorted(files) == ["./account.sqlite", f"./{actor}/key", f"./{actor}/store.sqlite",
                             "./blocks/did:plc:vouch/bafkrei"]
    assert files[f"./{actor}/key"] == b"signing key"
    (tmp_path / "account.sqlite").write_bytes(files["./account.sqlite"])
    with sqlite3.connect(tmp_path / "account.sqlite") as c:
        assert [r[0] for r in c.execute("select did from actor")] == [
            "did:plc:vouch", "did:plc:in-the-wal"]
    c.close()
    assert r.stdout.splitlines()[-1] == f"pulled {copy.name}"


def test_a_pds_copy_without_its_account_database_is_not_kept(tmp_path):
    """A copy with no account.sqlite in it (the volume gone, or the copy cut short) leaves nothing
    here, says so and exits 1, as a backup that failed to pull does; the backup still pulled."""
    d = stand_in_box(tmp_path)
    (d["volume"] / "account.sqlite").unlink()
    r = d["run"]()
    assert r.returncode == 1
    assert "pulling the PDS failed" in r.stdout
    assert list(d["pds"].iterdir()) == [] and len(list(d["here"].iterdir())) == 1


def test_the_pds_copies_kept_are_the_newest_7_as_the_backups(tmp_path):
    d = stand_in_box(tmp_path)
    old = [f"pds-202612{day:02}-000000.tar.gz" for day in range(1, 10)]
    for name in old:
        (d["pds"] / name).write_text("copy")
    r = d["run"]()
    assert r.returncode == 0, r.stdout + r.stderr
    kept = sorted(p.name for p in d["pds"].iterdir())
    assert len(kept) == 7 and kept[:6] == old[-6:]


def test_web_never_holds_the_weight_keys_secret():
    """The weight key's secret is never where Vouch serves (weight.KEY): web reads the whole of
    .env, whose second key is gather's alone, so its environment blanks it."""
    web = (DEPLOY / "compose.yml").read_text().split("\n  web:\n")[1].split("\n  backup:\n")[0]
    assert 'env_file: .env' in web and '\n      VOUCH_KEY_WEIGHT: ""' in web
