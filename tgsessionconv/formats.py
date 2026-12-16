"""Format registry: autodetection and any-to-any conversion.

Supported formats (id -> kind):

    pyrogram          Pyrogram/Kurigram SQLite .session   (read/write)
    pyrogram-string   Pyrogram string session             (read/write)
    telethon          Telethon SQLite .session            (read/write)
    telethon-string   Telethon string session             (read/write)
    mtcute            mtcute SQLite storage (client.session) (read/write)
    mtcute-string     mtcute string session (exportSession)  (read/write)
    tdata             Telegram Desktop tdata folder        (read/write)
    ios               Telegram-iOS account container       (read/write*)

``*`` iOS writing needs a SQLCipher provider; see :mod:`tgsessionconv.ios_postbox`.
"""

from __future__ import annotations

import json
import os
import sqlite3

from . import mtcute_session, pyrogram_session, telethon_session
from .atomic_output import atomic_output
from .model import TelegramSession
from .tdata import read_tdata, write_tdata

ALL_FORMATS = (
    "pyrogram",
    "pyrogram-string",
    "telethon",
    "telethon-string",
    "mtcute",
    "mtcute-string",
    "tdata",
    "ios",
)

FILE_FORMATS = ("pyrogram", "telethon", "mtcute")  # single .session file
STRING_FORMATS = ("pyrogram-string", "telethon-string", "mtcute-string")
FOLDER_FORMATS = ("tdata", "ios")


def _looks_like_sqlite(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def _looks_like_atomic_state(path: str) -> bool:
    try:
        with open(path, "r", encoding="utf-8") as f:
            obj = json.load(f)
    except (OSError, ValueError):
        return False
    if not isinstance(obj, dict) or "records" not in obj:
        return False

    from .ios_postbox import _backup_from_atomic
    backup = _backup_from_atomic(obj)
    if not backup or not backup.get("masterDatacenterKey"):
        raise ValueError("no backupData auth key in atomic-state file %r" % path)
    return True


def detect(source: str) -> str:
    """Best-effort autodetection of an input's format."""
    if os.path.isdir(source):
        # tdata: either a tdata dir, or a parent containing one
        for base in (source, os.path.join(source, "tdata")):
            if os.path.isdir(base) and any(
                n.startswith("key_data") for n in os.listdir(base)
            ):
                return "tdata"
        # ios: contains account-*/postbox
        for name in os.listdir(source):
            if name.startswith("account-") and os.path.isdir(
                os.path.join(source, name, "postbox")
            ):
                return "ios"
        raise ValueError("could not detect folder session format in %r" % source)

    if os.path.isfile(source):
        if _looks_like_sqlite(source):
            if mtcute_session.is_mtcute_sqlite(source):
                return "mtcute"
            cols = _sqlite_session_columns(source)
            if "takeout_id" in cols and "user_id" not in cols:
                return "telethon"
            return "pyrogram"
        if _looks_like_atomic_state(source):
            return "ios"
        # otherwise treat file contents as a string session
        with open(source, "r", errors="ignore") as f:
            source = f.read().strip()

    # string session
    return _detect_string(source)


def _sqlite_session_columns(path: str):
    conn = sqlite3.connect("file:%s?mode=ro" % os.path.abspath(path), uri=True)
    try:
        return {r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
    finally:
        conn.close()


def _detect_string(s: str) -> str:
    s = s.strip()
    if s[:1] == telethon_session.CURRENT_STRING_VERSION:
        try:
            telethon_session.from_string(s)
            return "telethon-string"
        except Exception:
            pass
    try:
        mtcute_session.from_string(s)
        return "mtcute-string"
    except Exception:
        pass
    pyrogram_session.from_string(s)  # raises if not a valid pyrogram string
    return "pyrogram-string"


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------
def read(fmt: str, source: str, *, passcode: bytes = b"") -> TelegramSession:
    if fmt == "pyrogram":
        return pyrogram_session.from_sqlite_file(source)
    if fmt == "pyrogram-string":
        return pyrogram_session.from_string(_maybe_file(source))
    if fmt == "telethon":
        return telethon_session.from_sqlite_file(source)
    if fmt == "telethon-string":
        return telethon_session.from_string(_maybe_file(source))
    if fmt == "mtcute":
        return mtcute_session.from_sqlite_file(source)
    if fmt == "mtcute-string":
        return mtcute_session.from_string(_maybe_file(source))
    if fmt == "tdata":
        return read_tdata(_tdata_dir(source), passcode=passcode)
    if fmt == "ios":
        from . import ios_postbox
        return ios_postbox.read_ios(source)
    raise ValueError("unknown input format: %r" % fmt)


def read_auto(source: str, *, passcode: bytes = b"") -> TelegramSession:
    return read(detect(source), source, passcode=passcode)


def _maybe_file(source: str) -> str:
    if os.path.isfile(source):
        with open(source, "r", errors="ignore") as f:
            return f.read().strip()
    return source


def _tdata_dir(source: str) -> str:
    if os.path.isdir(os.path.join(source, "tdata")):
        return os.path.join(source, "tdata")
    return source


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------
def write(fmt: str, session: TelegramSession, dest: str, *, passcode: bytes = b"",
          api_id: int = None, **opts) -> dict:
    if fmt == "pyrogram":
        path = pyrogram_session.to_sqlite_file(session, _ensure_session_path(dest), api_id=api_id)
        return {"format": fmt, "path": path}
    if fmt == "pyrogram-string":
        return _write_text(dest, pyrogram_session.to_string(session, api_id=api_id), fmt)
    if fmt == "telethon":
        path = telethon_session.to_sqlite_file(session, _ensure_session_path(dest))
        return {"format": fmt, "path": path}
    if fmt == "telethon-string":
        return _write_text(dest, telethon_session.to_string(session), fmt)
    if fmt == "mtcute":
        path = mtcute_session.to_sqlite_file(session, _ensure_session_path(dest))
        return {"format": fmt, "path": path}
    if fmt == "mtcute-string":
        return _write_text(dest, mtcute_session.to_string(session), fmt)
    if fmt == "tdata":
        return write_tdata(session, dest, passcode=passcode, **opts)
    if fmt == "ios":
        from . import ios_postbox
        return ios_postbox.write_ios(session, dest, **opts)
    raise ValueError("unknown output format: %r" % fmt)


def _ensure_session_path(dest: str) -> str:
    # Accept a directory (write account.session inside) or an explicit file path.
    if dest.endswith(os.sep) or os.path.isdir(dest):
        os.makedirs(dest, exist_ok=True)
        return os.path.join(dest, "account.session")
    parent = os.path.dirname(dest)
    if parent:
        os.makedirs(parent, exist_ok=True)
    return dest


def _write_text(dest: str, text: str, fmt: str) -> dict:
    if dest.endswith(os.sep) or os.path.isdir(dest):
        os.makedirs(dest, exist_ok=True)
        dest = os.path.join(dest, "session.txt")
    else:
        parent = os.path.dirname(dest)
        if parent:
            os.makedirs(parent, exist_ok=True)
    with atomic_output(dest) as tmp:
        with open(tmp, "w") as f:
            f.write(text + "\n")
    return {"format": fmt, "path": dest, "string": text}


def convert(source: str, dest: str, *, from_fmt: str = "auto", to_fmt: str,
            passcode: bytes = b"", out_passcode: bytes = b"", api_id: int = None,
            user_id: int = None, **opts) -> dict:
    """Read ``source`` (format autodetected unless given) and write it as
    ``to_fmt`` into ``dest``."""
    src_fmt = detect(source) if from_fmt in (None, "auto") else from_fmt
    session = read(src_fmt, source, passcode=passcode)
    if user_id is not None:
        session.user_id = user_id
    result = write(to_fmt, session, dest, passcode=out_passcode, api_id=api_id, **opts)
    result["from"] = src_fmt
    result["to"] = to_fmt
    result["session"] = session
    return result
