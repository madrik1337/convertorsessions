"""read and write mtcute sessions.

reproduced from mtcute (``@mtcute/core``):

* **string session** (``client.exportSession()`` / ``importSession()``,
  ``highlevel/utils/string-session.ts``) — base64url without padding of::

      uint8   version = 3
      int32   flags            (1 = has self, 2 = test mode (old), 4 = has media dc)
      bytes   main dc option
      bytes   media dc option  (only if flags & 4)
      int53   user id          (only if flags & 1)
      Bool    is bot           (only if flags & 1)
      bytes   auth key

  numbers are little-endian, ``bytes`` is tl-serialized (length prefix + padding
  to 4). a dc option (``utils/dcs.ts``) is ``[version=2, dc_id, flags] +
  string(ip) + int32(port)`` with flags 1 = ipv6, 2 = media only, 4 = test mode.

* **sqlite storage** (``SqliteStorage``, default for ``@mtcute/node``,
  file ``client.session``) — table ``auth_keys(dc, key)``, table
  ``key_value(key, value)`` with ``dc_main`` (dc option as above) and
  ``current_user`` (``int32 1, int32 flags, int53 user_id, ...``; flags 1 = bot),
  plus ``mtcute_migrations(repo, version)``.
"""

from __future__ import annotations

import base64
import os
import sqlite3
import struct

from .model import TelegramSession

STRING_VERSION = 3
DC_OPTION_VERSION = 2
BOOL_TRUE = 0x997275B5
BOOL_FALSE = 0xBC799737


# --------------------------------------------------------------------------
# tl primitives
# --------------------------------------------------------------------------
class _Reader:
    def __init__(self, data: bytes, pos: int = 0):
        self.data = data
        self.pos = pos

    def raw(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise ValueError("unexpected end of data")
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out

    def int(self) -> int:
        return struct.unpack("<i", self.raw(4))[0]

    def int53(self) -> int:
        return struct.unpack("<q", self.raw(8))[0]

    def bool(self) -> bool:
        val = struct.unpack("<I", self.raw(4))[0]
        if val not in (BOOL_TRUE, BOOL_FALSE):
            raise ValueError("expected boolTrue/boolFalse, got 0x%x" % val)
        return val == BOOL_TRUE

    def bytes(self) -> bytes:
        first = self.raw(1)[0]
        if first == 254:
            length = int.from_bytes(self.raw(3), "little")
            pad = length % 4
        else:
            length = first
            pad = (length + 1) % 4
        out = self.raw(length)
        if pad:
            self.raw(4 - pad)
        return out


def _tl_bytes(val: bytes) -> bytes:
    n = len(val)
    if n <= 253:
        head = bytes([n])
        pad = (n + 1) % 4
    else:
        head = b"\xfe" + n.to_bytes(3, "little")
        pad = n % 4
    return head + val + b"\x00" * ((4 - pad) % 4)


def _parse_dc_option(data: bytes):
    """returns (dc_id, test_mode)."""
    r = _Reader(data)
    version, dc_id, flags = r.raw(3)
    if version not in (1, 2):
        raise ValueError("unsupported mtcute dc option version %d" % version)
    r.bytes()  # ip address
    r.int()    # port
    return dc_id, version == 2 and bool(flags & 4)


def _dc_option(session: TelegramSession) -> bytes:
    addr, port = session.server_address()
    flags = 4 if session.test_mode else 0
    return (bytes([DC_OPTION_VERSION, session.dc_id, flags])
            + _tl_bytes(addr.encode()) + struct.pack("<i", port))


def _b64decode(s: str) -> bytes:
    s = s.strip()
    return base64.b64decode(s + "=" * (-len(s) % 4), altchars=b"-_", validate=True)


# --------------------------------------------------------------------------
# string session
# --------------------------------------------------------------------------
def from_string(session_string: str) -> TelegramSession:
    try:
        buf = _b64decode(session_string)
    except ValueError as exc:
        raise ValueError("not a valid mtcute string session (invalid base64)") from exc
    if not buf or buf[0] != STRING_VERSION:
        raise ValueError("not a valid mtcute string session (bad version)")

    r = _Reader(buf, 1)
    flags = r.int()
    dc_id, test_mode = _parse_dc_option(r.bytes())
    if flags & 4:
        r.bytes()  # media dc, not needed
    user_id, is_bot = None, False
    if flags & 1:
        user_id = r.int53()
        is_bot = r.bool()
    auth_key = r.bytes()
    if r.pos != len(buf):
        raise ValueError("not a valid mtcute string session (trailing data)")

    return TelegramSession(
        dc_id=dc_id,
        auth_key=auth_key,
        user_id=user_id,
        test_mode=test_mode or bool(flags & 2),
        is_bot=is_bot,
    )


def to_string(session: TelegramSession) -> str:
    flags = 1 if session.user_id else 0
    out = bytes([STRING_VERSION]) + struct.pack("<i", flags) + _tl_bytes(_dc_option(session))
    if flags & 1:
        out += struct.pack("<qI", session.user_id, BOOL_TRUE if session.is_bot else BOOL_FALSE)
    out += _tl_bytes(session.auth_key)
    return base64.urlsafe_b64encode(out).decode().rstrip("=")


# --------------------------------------------------------------------------
# sqlite storage
# --------------------------------------------------------------------------
def is_mtcute_sqlite(path: str) -> bool:
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % os.path.abspath(path), uri=True)
    except sqlite3.OperationalError:
        return False
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return "auth_keys" in tables and "key_value" in tables
    except sqlite3.DatabaseError:
        return False
    finally:
        conn.close()


def from_sqlite_file(path: str) -> TelegramSession:
    uri = "file:%s?mode=ro" % os.path.abspath(path).replace("?", "%3f")
    conn = sqlite3.connect(uri, uri=True)
    try:
        kv = dict(conn.execute("SELECT key, value FROM key_value").fetchall())
        # like mtcute itself: without a stored primary dc the default (dc 2) is used
        dc_id, test_mode = 2, False
        if kv.get("dc_main"):
            dc_id, test_mode = _parse_dc_option(bytes(kv["dc_main"]))
        row = conn.execute("SELECT key FROM auth_keys WHERE dc = ?", (dc_id,)).fetchone()
        if not row or not row[0]:
            raise ValueError("session is not authorized (no auth key for dc %d)" % dc_id)

        user_id, is_bot = None, False
        if kv.get("current_user"):
            r = _Reader(bytes(kv["current_user"]))
            if r.int() == 1:
                flags = r.int()
                user_id = r.int53()
                is_bot = bool(flags & 1)
    finally:
        conn.close()

    return TelegramSession(
        dc_id=dc_id,
        auth_key=bytes(row[0]),
        user_id=user_id,
        test_mode=test_mode,
        is_bot=is_bot,
    )


# same tables mtcute's own migrations create (kv v1, auth_keys v1); the rest
# (peers, messages) mtcute creates itself on first start.
SCHEMA = """
create table mtcute_migrations (repo text not null primary key, version integer not null);
create table key_value (key text primary key, value blob not null);
create table auth_keys (dc integer primary key, key blob not null);
create table temp_auth_keys (
    dc integer not null, idx integer not null, key blob not null,
    expires integer not null, primary key (dc, idx)
);
insert into mtcute_migrations (repo, version) values ('kv', 1), ('auth_keys', 1);
"""


def to_sqlite_file(session: TelegramSession, path: str) -> str:
    if os.path.exists(path):
        os.remove(path)
    conn = sqlite3.connect(path)
    try:
        conn.executescript(SCHEMA)
        conn.execute("INSERT INTO auth_keys (dc, key) VALUES (?, ?)",
                     (session.dc_id, session.auth_key))
        conn.execute("INSERT INTO key_value (key, value) VALUES ('dc_main', ?)",
                     (_dc_option(session),))
        if session.user_id:
            user = struct.pack("<iiq", 1, 1 if session.is_bot else 0, session.user_id)
            conn.execute("INSERT INTO key_value (key, value) VALUES ('current_user', ?)", (user,))
        conn.commit()
    finally:
        conn.close()
    return path
