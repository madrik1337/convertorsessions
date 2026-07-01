"""Postbox binary coding — the format used by Telegram-iOS's database layer.

Faithful port of ``PostboxEncoder`` and ``murMurHashString32`` from
Telegram-iOS (``submodules/Postbox/Sources/Coding.swift`` and
``submodules/MurMurHash32/Sources/MurMurHash32.m``).

Wire format (all multi-byte integers are little-endian, matching the native
write on ARM/x86):

* a field is ``key`` then a 1-byte ``ValueType`` tag then the value;
* ``key`` = 1-byte length + UTF-8 bytes;
* Int32(tag 0)=4 bytes, Int64(tag 1)=8 bytes, Bool(tag 2)=1 byte,
  Double(tag 3)=8 bytes, String(tag 4)=Int32 length + UTF-8,
  Object(tag 5)=Int32 typeHash + Int32 length + inner-encoder bytes,
  Bytes(tag 10)=Int32 length + raw, Nil(tag 11)=nothing.

``typeHash`` = ``murMurHashString32("\\(type(of: value))")`` — MurmurHash3
x86_32 (seed -137723950) of the Swift type's simple name.
"""

from __future__ import annotations

import struct

# ValueType tags (Coding.swift:264)
T_INT32 = 0
T_INT64 = 1
T_BOOL = 2
T_DOUBLE = 3
T_STRING = 4
T_OBJECT = 5
T_INT32_ARRAY = 6
T_INT64_ARRAY = 7
T_OBJECT_ARRAY = 8
T_OBJECT_DICTIONARY = 9
T_BYTES = 10
T_NIL = 11
T_STRING_ARRAY = 12
T_BYTES_ARRAY = 13

_MURMUR_SEED = (-137723950) & 0xFFFFFFFF


def _rotl32(x, r):
    return ((x << r) | (x >> (32 - r))) & 0xFFFFFFFF


def _fmix(h):
    h ^= h >> 16
    h = (h * 0x85EBCA6B) & 0xFFFFFFFF
    h ^= h >> 13
    h = (h * 0xC2B2AE35) & 0xFFFFFFFF
    h ^= h >> 16
    return h & 0xFFFFFFFF


def murmur_hash32(s) -> int:
    """Signed 32-bit MurmurHash3 x86_32 (seed -137723950), as Telegram uses it."""
    data = s.encode("utf-8") if isinstance(s, str) else bytes(s)
    length = len(data)
    nblocks = length // 4
    h1 = _MURMUR_SEED
    c1, c2 = 0xCC9E2D51, 0x1B873593
    for i in range(nblocks):
        k1 = struct.unpack_from("<I", data, i * 4)[0]
        k1 = (k1 * c1) & 0xFFFFFFFF
        k1 = _rotl32(k1, 15)
        k1 = (k1 * c2) & 0xFFFFFFFF
        h1 ^= k1
        h1 = _rotl32(h1, 13)
        h1 = (h1 * 5 + 0xE6546B64) & 0xFFFFFFFF
    tail = data[nblocks * 4:]
    k1 = 0
    if len(tail) == 3:
        k1 ^= tail[2] << 16
    if len(tail) >= 2:
        k1 ^= tail[1] << 8
    if len(tail) >= 1:
        k1 ^= tail[0]
        k1 = (k1 * c1) & 0xFFFFFFFF
        k1 = _rotl32(k1, 15)
        k1 = (k1 * c2) & 0xFFFFFFFF
        h1 ^= k1
    h1 ^= length
    h1 = _fmix(h1)
    return h1 - 0x100000000 if h1 >= 0x80000000 else h1


class PostboxEncoder:
    def __init__(self):
        self._buf = bytearray()

    def _key(self, key: str):
        kb = key.encode("utf-8")
        if len(kb) > 127:
            raise ValueError("postbox key too long: %r" % key)
        self._buf.append(len(kb))
        self._buf += kb

    def encode_int32(self, key, value):
        self._key(key)
        self._buf.append(T_INT32)
        self._buf += struct.pack("<i", value)
        return self

    def encode_int64(self, key, value):
        self._key(key)
        self._buf.append(T_INT64)
        self._buf += struct.pack("<q", value)
        return self

    def encode_bool(self, key, value):
        self._key(key)
        self._buf.append(T_BOOL)
        self._buf.append(1 if value else 0)
        return self

    def encode_double(self, key, value):
        self._key(key)
        self._buf.append(T_DOUBLE)
        self._buf += struct.pack("<d", value)
        return self

    def encode_string(self, key, value):
        self._key(key)
        self._buf.append(T_STRING)
        sb = value.encode("utf-8")
        self._buf += struct.pack("<i", len(sb)) + sb
        return self

    def encode_bytes(self, key, value):
        self._key(key)
        self._buf.append(T_BYTES)
        self._buf += struct.pack("<i", len(value)) + bytes(value)
        return self

    def encode_nil(self, key):
        self._key(key)
        self._buf.append(T_NIL)
        return self

    def encode_int32_array(self, key, values):
        self._key(key)
        self._buf.append(T_INT32_ARRAY)
        self._buf += struct.pack("<i", len(values))
        for v in values:
            self._buf += struct.pack("<i", v)
        return self

    def encode_int64_array(self, key, values):
        self._key(key)
        self._buf.append(T_INT64_ARRAY)
        self._buf += struct.pack("<i", len(values))
        for v in values:
            self._buf += struct.pack("<q", v)
        return self

    def encode_object_array(self, key, items):
        """``items`` is a list of ``(classname, inner_bytes)`` tuples. Encodes a
        PostboxCoding object array (ValueType 8); an empty list -> count 0."""
        self._key(key)
        self._buf.append(T_OBJECT_ARRAY)
        self._buf += struct.pack("<i", len(items))
        for classname, inner in items:
            self._buf += struct.pack("<i", murmur_hash32(classname))
            self._buf += struct.pack("<i", len(inner))
            self._buf += inner
        return self

    def encode_object(self, key, classname: str, inner: bytes):
        """Encode a nested PostboxCoding object whose own field-bytes are
        ``inner`` and whose Swift type name is ``classname``."""
        self._key(key)
        self._buf.append(T_OBJECT)
        self._buf += struct.pack("<i", murmur_hash32(classname))
        self._buf += struct.pack("<i", len(inner))
        self._buf += inner
        return self

    def encode_object_raw(self, key, type_hash: int, inner: bytes):
        self._key(key)
        self._buf.append(T_OBJECT)
        self._buf += struct.pack("<i", type_hash)
        self._buf += struct.pack("<i", len(inner))
        self._buf += inner
        return self

    def data(self) -> bytes:
        return bytes(self._buf)


def encode_object_bytes(classname: str, build) -> bytes:
    """Helper: encode a standalone object's body. ``build`` receives a
    PostboxEncoder for the object's fields and returns nothing."""
    enc = PostboxEncoder()
    build(enc)
    return enc.data()
