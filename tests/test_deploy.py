"""deploy/: a ship's scripts on the box (RUNBOOK.md), run here against a stand-in docker that says
what it was asked and fails what a test says."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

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
    run = subprocess.run([DEPLOY / "check-live.sh", tag], capture_output=True, text=True, env=env,
                         timeout=120)
    return next(line for line in run.stdout.splitlines() if "the box runs" in line)


def test_check_live_says_the_tag_web_runs_not_the_one_env_names(box):
    write(box / "root/vouch", "new")  # .env moved on, web still on old: a refused ship's
    assert check_live(box, "new", "vouch-web:old") == "✗ the box runs old, not new"
    assert check_live(box, "old", "vouch-web:old") == "✓ the box runs old"
    assert check_live(box, "new", "") == "✗ the box runs no web, not new"
