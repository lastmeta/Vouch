"""Bluesky's PDS's volume (argv 1, compose.yml's pds-data) as a tar.gz on stdout, for
deploy/pull-backups.sh, which runs it on the box as root, the PDS's own user: each SQLite file by
SQLite's online backup, as a raw copy misses what its WAL holds; the rest as it is but the WAL and
shared-memory files and blocks/tempt, the uploads' staging. The standard library alone: the box
has python3, no sqlite3. Lit's deploy/pds-copy.py, ported."""
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile

v = sys.argv[1]
with tempfile.TemporaryDirectory() as t:
    for root, dirs, files in os.walk(v):
        dirs[:] = [d for d in dirs if os.path.relpath(os.path.join(root, d), v) != "blocks/tempt"]
        for f in files:
            src, dst = os.path.join(root, f), os.path.join(t, os.path.relpath(root, v), f)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if f.endswith(".sqlite"):
                a, b = sqlite3.connect(src), sqlite3.connect(dst)
                a.backup(b)
                a.close(), b.close()
            elif not f.endswith(("-wal", "-shm")):
                shutil.copy2(src, dst)
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as z:
        z.add(t, ".")
