"""Read Pyrogram / Kurigram sessions into a :class:`TelegramSession`.

Pyrogram supports two on-disk forms, both reproduced here from
``pyrogram/storage/sqlite_storage.py`` and ``pyrogram/storage/storage.py``:

* **SQLite file** (``<name>.session``): a single-row ``sessions`` table with
  columns ``dc_id, server_address, port, api_id, test_mode, auth_key, date,
  user_id, is_bot`` (older revisions have a subset of these).

* **String session**: ``base64.urlsafe`` of a packed struct. The current
  format is ``>BI?256sQ?`` = (dc_id, api_id, test_mode, auth_key, user_id,
  is_bot). Two legacy variants are also handled.
"""

from __future__ import annotations

import base64
import sqlite3
import struct
import tempfile
import os

from .model import PROD_DCS, TEST_DCS, TelegramSession

# storage.py
SESSION_STRING_FORMAT = ">BI?256sQ?"
OLD_SESSION_STRING_FORMAT = ">B?256sI?"
OLD_SESSION_STRING_FORMAT_64 = ">B?256sQ?"
SESSION_STRING_SIZE = 351
SESSION_STRING_SIZE_64 = 356


def from_string(session_string: str) -> TelegramSession:
    session_string = session_string.strip()
    try:
        raw = base64.b64decode(
            session_string + "=" * (-len(session_string) % 4),
            altchars=b"-_", validate=True,
        )
    except ValueError as exc:
        raise ValueError("not a valid Pyrogram string session (invalid base64)") from exc

    fmt = {
        SESSION_STRING_SIZE: OLD_SESSION_STRING_FORMAT,
        SESSION_STRING_SIZE_64: OLD_SESSION_STRING_FORMAT_64,
    }.get(len(session_string), SESSION_STRING_FORMAT)
    expected = struct.calcsize(fmt)
    if len(raw) != expected:
        raise ValueError(
            "not a valid Pyrogram string session (decoded %d bytes, expected %d)"
            % (len(raw), expected)
        )
    if fmt != SESSION_STRING_FORMAT:
        dc_id, test_mode, auth_key, user_id, is_bot = struct.unpack(fmt, raw)
        return TelegramSession(
            dc_id=dc_id,
            auth_key=auth_key,
            user_id=user_id,
            test_mode=bool(test_mode),
            is_bot=bool(is_bot),
        )

    dc_id, api_id, test_mode, auth_key, user_id, is_bot = struct.unpack(
        SESSION_STRING_FORMAT, raw
    )
    return TelegramSession(
        dc_id=dc_id,
        auth_key=auth_key,
        user_id=user_id,
        test_mode=bool(test_mode),
        api_id=api_id,
        is_bot=bool(is_bot),
    )


def from_sqlite_file(path: str) -> TelegramSession:
    # Open read-only so we never mutate the user's session file.
    uri = "file:%s?mode=ro" % os.path.abspath(path).replace("?", "%3f")
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.OperationalError:
        # Some platforms/locked files: fall back to a temp copy.
        with open(path, "rb") as f:
            data = f.read()
        tmp = tempfile.NamedTemporaryFile(suffix=".session", delete=False)
        tmp.write(data)
        tmp.close()
        conn = sqlite3.connect(tmp.name)
    try:
        return _read_conn(conn)
    finally:
        conn.close()


def _read_conn(conn: sqlite3.Connection) -> TelegramSession:
    cols = [r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()]
    if not cols:
        raise ValueError("not a Pyrogram session: no 'sessions' table")
    row = conn.execute("SELECT * FROM sessions").fetchone()
    if row is None:
        raise ValueError("empty 'sessions' table")
    record = dict(zip(cols, row))

    auth_key = record.get("auth_key")
    if not auth_key:
        raise ValueError("session is not authorized (auth_key is empty)")

    return TelegramSession(
        dc_id=record["dc_id"],
        auth_key=bytes(auth_key),
        user_id=record.get("user_id"),
        test_mode=bool(record.get("test_mode") or 0),
        api_id=record.get("api_id"),
        is_bot=bool(record.get("is_bot") or 0),
    )


def load(source: str) -> TelegramSession:
    """Best-effort loader: a path to a ``.session`` SQLite file, or a string
    session passed directly."""
    if os.path.exists(source):
        return from_sqlite_file(source)
    return from_string(source)


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------
# kurigram schema (VERSION 7), reproduced so the output is a genuine Pyrogram DB.
WRITE_SCHEMA = """
CREATE TABLE sessions (
    dc_id          INTEGER PRIMARY KEY,
    server_address TEXT,
    port           INTEGER,
    api_id         INTEGER,
    test_mode      INTEGER,
    auth_key       BLOB,
    date           INTEGER NOT NULL,
    user_id        INTEGER,
    is_bot         INTEGER
);
CREATE TABLE peers (
    id INTEGER PRIMARY KEY, access_hash INTEGER, type INTEGER NOT NULL,
    phone_number TEXT,
    last_update_on INTEGER NOT NULL DEFAULT (CAST(STRFTIME('%s', 'now') AS INTEGER))
);
CREATE TABLE usernames (id INTEGER, username TEXT, FOREIGN KEY (id) REFERENCES peers(id));
CREATE TABLE update_state (id INTEGER PRIMARY KEY, pts INTEGER, qts INTEGER, date INTEGER, seq INTEGER);
CREATE TABLE version (number INTEGER PRIMARY KEY);
"""
WRITE_VERSION = 7


def to_string(session: TelegramSession, api_id: int = None) -> str:
    """Export a Pyrogram (current) string session ``>BI?256sQ?``."""
    packed = struct.pack(
        SESSION_STRING_FORMAT,
        session.dc_id,
        api_id if api_id is not None else (session.api_id or 0),
        bool(session.test_mode),
        session.auth_key,
        session.user_id or 0,
        bool(session.is_bot),
    )
    return base64.urlsafe_b64encode(packed).decode().rstrip("=")


def to_sqlite_file(session: TelegramSession, path: str, api_id: int = None) -> str:
    if os.path.exists(path):
        os.remove(path)
    addr, port = session.server_address()
    conn = sqlite3.connect(path)
    try:
        conn.executescript(WRITE_SCHEMA)
        conn.execute("INSERT INTO version VALUES (?)", (WRITE_VERSION,))
        conn.execute(
            "INSERT INTO sessions "
            "(dc_id, server_address, port, api_id, test_mode, auth_key, date, user_id, is_bot) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session.dc_id, addr, port,
                api_id if api_id is not None else session.api_id,
                int(bool(session.test_mode)),
                session.auth_key, 0,
                session.user_id,
                int(bool(session.is_bot)),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return path
