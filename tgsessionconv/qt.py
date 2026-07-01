"""Minimal QDataStream-compatible reader/writer.

Telegram Desktop serializes its local data with Qt's ``QDataStream`` set to
version ``Qt_5_1``. QDataStream is **big-endian** and encodes ``QByteArray`` as
a 4-byte big-endian length followed by the raw bytes, with the special length
value ``0xFFFFFFFF`` meaning a *null* byte array.

Only the handful of primitives the tdata format actually uses are implemented.
"""

from __future__ import annotations

import struct

QBYTEARRAY_NULL = 0xFFFFFFFF


class QDataStreamWriter:
    def __init__(self):
        self._buf = bytearray()

    def write_raw(self, data: bytes) -> "QDataStreamWriter":
        self._buf += data
        return self

    def write_int32(self, value: int) -> "QDataStreamWriter":
        self._buf += struct.pack(">i", value)
        return self

    def write_uint32(self, value: int) -> "QDataStreamWriter":
        self._buf += struct.pack(">I", value & 0xFFFFFFFF)
        return self

    def write_uint64(self, value: int) -> "QDataStreamWriter":
        self._buf += struct.pack(">Q", value & 0xFFFFFFFFFFFFFFFF)
        return self

    def write_int64(self, value: int) -> "QDataStreamWriter":
        self._buf += struct.pack(">q", value)
        return self

    def write_bytearray(self, data, *, null: bool = False) -> "QDataStreamWriter":
        if null or data is None:
            self._buf += struct.pack(">I", QBYTEARRAY_NULL)
        else:
            self._buf += struct.pack(">I", len(data))
            self._buf += bytes(data)
        return self

    def data(self) -> bytes:
        return bytes(self._buf)


class QDataStreamReader:
    def __init__(self, data: bytes):
        self._data = data
        self._pos = 0

    @property
    def at_end(self) -> bool:
        return self._pos >= len(self._data)

    def _take(self, n: int) -> bytes:
        if self._pos + n > len(self._data):
            raise EOFError("QDataStream underflow")
        chunk = self._data[self._pos : self._pos + n]
        self._pos += n
        return chunk

    def read_raw(self, n: int) -> bytes:
        return self._take(n)

    def read_int32(self) -> int:
        return struct.unpack(">i", self._take(4))[0]

    def read_uint32(self) -> int:
        return struct.unpack(">I", self._take(4))[0]

    def read_uint64(self) -> int:
        return struct.unpack(">Q", self._take(8))[0]

    def read_int64(self) -> int:
        return struct.unpack(">q", self._take(8))[0]

    def read_bytearray(self):
        length = self.read_uint32()
        if length == QBYTEARRAY_NULL:
            return None
        return self._take(length)
