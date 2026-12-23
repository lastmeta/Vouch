"""deploy/pull-backups.sh, run on a faked box (box.sh) with folders of its own: the backups' history
off the box."""
import gzip
import os
import subprocess
import time
from pathlib import Path

DEPLOY = Path(__file__).parents[1] / "deploy"
BOX = """#!/usr/bin/env bash
case "$1" in
  ls*) ls "$(dirname "$0")/../backups" | tail -1 ;;  # none newer than the newest here
  *) d=$(mktemp -d) && : >"$d/account.sqlite" && tar -C "$d" -cz . && rm -r "$d" ;;  # the PDS
esac
"""


def test_the_older_backups_here_are_gzipped_and_a_killed_pulls_part_goes(tmp_path):
    here, deploy = tmp_path / "backups", tmp_path / "deploy"
    deploy.mkdir()
    script = (DEPLOY / "pull-backups.sh").read_text().replace("/shared/vouch-live", str(tmp_path))
    (deploy / "pull-backups.sh").write_text(script)
    (deploy / "box.sh").write_text(BOX)
    (deploy / "box.sh").chmod(0o755)
    (deploy / "pds-copy.py").touch()
    now = time.time()
    names = [time.strftime("%Y%m%d-%H%M%S", time.gmtime(now - d * 86400)) for d in range(8, -1, -1)]
    for name in names:
        (here / name).mkdir(parents=True)
        (here / name / "events.db").write_bytes(name.encode() * 100)
    killed, running = here / ".part-killed", here / ".part-running"
    killed.mkdir()
    running.mkdir()
    os.utime(killed, (now - 7200, now - 7200))

    for _ in range(2):  # the second run finds nothing left to do
        run = subprocess.run(["bash", str(deploy / "pull-backups.sh"), "-q"],
                             capture_output=True, text=True)
        assert (run.returncode, run.stdout, run.stderr) == (0, "", "")
        assert sorted(p.name for p in here.iterdir()) == [".part-running", *names[2:]]
        for name in names[2:-2]:
            assert [p.name for p in (here / name).iterdir()] == ["events.db.gz"]
            assert gzip.decompress((here / name / "events.db.gz").read_bytes()) == \
                name.encode() * 100
        for name in names[-2:]:  # as read: the newest two whole
            assert (here / name / "events.db").read_bytes() == name.encode() * 100
