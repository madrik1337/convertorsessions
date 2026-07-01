"""Read and write Telethon sessions.

Telethon's ``SQLiteSession`` (telethon/sessions/sqlite.py) and ``StringSession``
(telethon/sessions/string.py):

* **SQLite** ``<name>.session`` — table ``sessions(dc_id, server_address, port,
  auth_key, takeout_id)``. NOTE: Telethon does **not** store ``user_id`` in the
  session (unlike Pyrogram); it is recovered from the API at runtime.
* **String** — ``'1' + base64url(struct '>B{ip_len}sH256s')`` =
  (dc_id, packed_ip, port, auth_key); IPv4 -> ip_len 4, IPv6 -> 16.

Because Telethon sessions carry no ``user_id``, conversions out of Telethon may
have ``user_id = None`` unless one is supplied explicitly.
"""

from __future__ import annotations

import base64
import ipaddress
import os
import sqlite3
import struct
import tempfile

from .model import PROD_DCS, TEST_DCS, TelegramSession

CURRENT_SQLITE_VERSION = 7
CURRENT_STRING_VERSION = "1"

SCHEMA = """
CREATE TABLE version (version integer primary key);
CREATE TABLE sessions (
    dc_id integer primary key,
    server_address text,
    port integer,
    auth_key blob,
    takeout_id integer
);
CREATE TABLE entities (
    id integer primary key,
    hash integer not null,
    username text,
    phone integer,
    name text,
    date integer
);
CREATE TABLE sent_files (
    md5_digest blob,
    file_size integer,
    type integer,
    id integer,
    hash integer,
    primary key(md5_digest, file_size, type)
);
CREATE TABLE update_state (
    id integer primary key,
    pts integer,
    qts integer,
    date integer,
    seq integer
);
"""


def _dc_address(dc_id: int, test_mode: bool):
    return (TEST_DCS if test_mode else PROD_DCS).get(dc_id, PROD_DCS[2])


def _is_test_address(server_address: str) -> bool:
    return any(server_address == addr for addr, _ in TEST_DCS.values())


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------
def from_string(session_string: str) -> TelegramSession:
    session_string = session_string.strip()
    if session_string and session_string[0] == CURRENT_STRING_VERSION:
        session_string = session_string[1:]
    data = base64.urlsafe_b64decode(session_string + "=" * (-len(session_string) % 4))
    ip_len = len(data) - (1 + 2 + 256)  # B + H + 256s
    if ip_len not in (4, 16):
        raise ValueError("not a Telethon string session (bad length)")
    dc_id, ip, port, auth_key = struct.unpack(">B%dsH256s" % ip_len, data)
    server = str(ipaddress.ip_address(ip))
    return TelegramSession(
        dc_id=dc_id,
        auth_key=auth_key,
        user_id=None,
        test_mode=_is_test_address(server),
    )


def from_sqlite_file(path: str) -> TelegramSession:
    uri = "file:%s?mode=ro" % os.path.abspath(path).replace("?", "%3f")
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.OperationalError:
        with open(path, "rb") as f:
            data = f.read()
        tmp = tempfile.NamedTemporaryFile(suffix=".session", delete=False)
        tmp.write(data)
        tmp.close()
        conn = sqlite3.connect(tmp.name)
    try:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()]
        if not cols:
            raise ValueError("not a Telethon session: no 'sessions' table")
        row = conn.execute("SELECT * FROM sessions").fetchone()
        if row is None:
            raise ValueError("empty 'sessions' table")
        record = dict(zip(cols, row))
        auth_key = record.get("auth_key")
        if not auth_key:
            raise ValueError("session is not authorized (auth_key is empty)")
        server = record.get("server_address") or ""
        return TelegramSession(
            dc_id=record["dc_id"],
            auth_key=bytes(auth_key),
            user_id=None,
            test_mode=_is_test_address(server),
        )
    finally:
        conn.close()


def is_telethon_sqlite(path: str) -> bool:
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % os.path.abspath(path), uri=True)
    except sqlite3.OperationalError:
        return False
    try:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()]
        return bool(cols) and "takeout_id" in cols and "user_id" not in cols
    except sqlite3.DatabaseError:
        return False
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------
def to_string(session: TelegramSession) -> str:
    addr, port = _dc_address(session.dc_id, session.test_mode)
    ip = ipaddress.ip_address(addr).packed
    packed = struct.pack(">B%dsH256s" % len(ip), session.dc_id, ip, port, session.auth_key)
    return CURRENT_STRING_VERSION + base64.urlsafe_b64encode(packed).decode("ascii")


def to_sqlite_file(session: TelegramSession, path: str) -> str:
    if os.path.exists(path):
        os.remove(path)
    addr, port = _dc_address(session.dc_id, session.test_mode)
    conn = sqlite3.connect(path)
    try:
        conn.executescript(SCHEMA)
        conn.execute("INSERT INTO version VALUES (?)", (CURRENT_SQLITE_VERSION,))
        conn.execute(
            "INSERT INTO sessions (dc_id, server_address, port, auth_key, takeout_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (session.dc_id, addr, port, session.auth_key, None),
        )
        conn.commit()
    finally:
        conn.close()
    return path
