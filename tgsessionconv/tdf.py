"""The tdesktop ``TDF$`` file container.

Layout produced by ``FileWriteDescriptor`` /
``WriteManager::writeHeader`` in storage_file_utilities.cpp:

    "TDF$"                       4 bytes, magic
    version                      int32, little-endian (native)
    safeData                     QByteArray(s) serialized by QDataStream
    md5                          16 bytes

where ``md5 = MD5(safeData + uint32_LE(len(safeData)) + int32_LE(version) + "TDF$")``.

``safeData`` is the concatenation of every ``writeData(QByteArray)`` call,
each encoded as a QDataStream QByteArray (4-byte big-endian length + bytes,
or 0xFFFFFFFF for a null array).
"""

from __future__ import annotations

import hashlib
import struct
from typing import List, Optional

from .qt import QDataStreamReader, QDataStreamWriter

TDF_MAGIC = b"TDF$"

# A deliberately old-but-post-multi-account app version. tdesktop refuses to
# read a file whose version is GREATER than the running client's
# (ReadFile: `if (version > AppVersion) continue;`), so a low value maximises
# compatibility while still being on the modern multi-account code path.
DEFAULT_APP_VERSION = 2008092


def build_tdf(blocks: List[Optional[bytes]], version: int = DEFAULT_APP_VERSION) -> bytes:
    writer = QDataStreamWriter()
    for block in blocks:
        writer.write_bytearray(block, null=(block is None))
    safe = writer.data()

    md5 = hashlib.md5()
    md5.update(safe)
    md5.update(struct.pack("<I", len(safe)))
    md5.update(struct.pack("<i", version))
    md5.update(TDF_MAGIC)

    return TDF_MAGIC + struct.pack("<i", version) + safe + md5.digest()


def parse_tdf(content: bytes):
    """Verify and parse a TDF file. Returns ``(version, QDataStreamReader)``
    positioned at the start of ``safeData``."""
    if content[:4] != TDF_MAGIC:
        raise ValueError("bad TDF magic")
    (version,) = struct.unpack_from("<i", content, 4)
    body = content[8:]
    data_size = len(body) - 16
    if data_size < 0:
        raise ValueError("TDF file too small")
    safe = body[:data_size]
    stored_md5 = body[data_size:]

    md5 = hashlib.md5()
    md5.update(safe)
    md5.update(struct.pack("<i", data_size))
    md5.update(struct.pack("<i", version))
    md5.update(TDF_MAGIC)
    if md5.digest() != stored_md5:
        raise ValueError("TDF signature mismatch")

    return version, QDataStreamReader(safe)


def _self_test() -> None:
    blocks = [b"salt-bytes", None, b"\x01\x02\x03"]
    version, reader = parse_tdf(build_tdf(blocks, 12345))
    assert version == 12345
    assert reader.read_bytearray() == b"salt-bytes"
    assert reader.read_bytearray() is None
    assert reader.read_bytearray() == b"\x01\x02\x03"
    assert reader.at_end


if __name__ == "__main__":
    _self_test()
    print("tdf self-test OK")
