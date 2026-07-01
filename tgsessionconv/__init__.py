"""tgsessionconv — a self-contained Telegram session converter.

Convert a Pyrogram / Kurigram session (SQLite ``.session`` file or string
session) into a Telegram Desktop ``tdata`` folder, reconstructed from the
official client sources rather than relying on any pre-existing converter.

Public API::

    from tgsessionconv import load_pyrogram, TelegramSession
    from tgsessionconv.tdata import write_tdata

    session = load_pyrogram("my_account.session")
    write_tdata(session, "out/")
"""

from __future__ import annotations

from .model import TelegramSession
from .pyrogram_session import (
    from_sqlite_file as load_pyrogram_file,
    from_string as load_pyrogram_string,
    load as load_pyrogram,
)
from . import formats, pyrogram_session, telethon_session

__version__ = "1.1.0"


def convert(source, dest, *, to_fmt, from_fmt="auto", **opts):
    """Convenience wrapper around :func:`tgsessionconv.formats.convert`."""
    return formats.convert(source, dest, from_fmt=from_fmt, to_fmt=to_fmt, **opts)


__all__ = [
    "TelegramSession",
    "load_pyrogram",
    "load_pyrogram_file",
    "load_pyrogram_string",
    "formats",
    "pyrogram_session",
    "telethon_session",
    "convert",
]
