"""Publish single-file sessions only after the writer closes successfully."""

import os
import sqlite3
import tempfile
from contextlib import closing, contextmanager


@contextmanager
def atomic_output(path):
    dest = os.path.abspath(path)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(dest)) as directory:
        tmp = os.path.join(directory, "session")
        # Keep the exported credentials private after the rename.
        os.close(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        yield tmp
        # A journal left by an open or interrupted database belongs to the old file.
        if any(os.path.lexists(dest + suffix) for suffix in ("-wal", "-shm", "-journal")):
            raise OSError("SQLite sidecar found; close or recover the destination database first")
        os.replace(tmp, dest)


@contextmanager
def atomic_sqlite(path):
    with atomic_output(path) as tmp:
        with closing(sqlite3.connect(tmp)) as conn:
            yield conn
            conn.commit()
