"""Telegram local-storage crypto primitives.

Direct, byte-for-byte ports of the relevant tdesktop functions:

  * ``prepareAES_oldmtp``  -> Telegram/SourceFiles/mtproto/mtproto_auth_key.cpp
  * ``aesEncryptLocal`` / ``aesDecryptLocal`` (both use ``send = false``)
  * ``PrepareEncrypted`` / ``DecryptLocal``
        -> Telegram/SourceFiles/storage/details/storage_file_utilities.cpp
  * ``CreateLocalKey`` (modern, PBKDF2-HMAC-SHA512)

These reimplement the logic from scratch; no third-party Telegram code or
dependency is imported.
"""

from __future__ import annotations

import hashlib
import os
import struct

from .aes_ige import ige_decrypt, ige_encrypt

LOCAL_ENCRYPT_SALT_SIZE = 32          # config.h: LocalEncryptSaltSize
STRONG_ITERATIONS_COUNT = 100_000     # storage_file_utilities.cpp: kStrongIterationsCount
AUTH_KEY_SIZE = 256                   # MTP::AuthKey::kSize


def sha1(data: bytes) -> bytes:
    return hashlib.sha1(data).digest()


def sha512(*parts: bytes) -> bytes:
    h = hashlib.sha512()
    for p in parts:
        h.update(p)
    return h.digest()


def auth_key_id(auth_key: bytes) -> int:
    """Lower 64 bits of SHA1(authKey), little-endian (AuthKey::countKeyId)."""
    if len(auth_key) != AUTH_KEY_SIZE:
        raise ValueError("auth_key must be 256 bytes")
    return struct.unpack_from("<Q", sha1(auth_key), 12)[0]


def prepare_aes_oldmtp(auth_key: bytes, msg_key: bytes, send: bool):
    """Derive (aes_key[32], aes_iv[32]) from a 256-byte key and 16-byte msg_key.

    Port of MTP::AuthKey::prepareAES_oldmtp. For local storage tdesktop always
    calls this with ``send = false`` (x = 8).
    """
    if len(auth_key) != AUTH_KEY_SIZE:
        raise ValueError("auth_key must be 256 bytes")
    if len(msg_key) != 16:
        raise ValueError("msg_key must be 16 bytes")
    x = 0 if send else 8
    k = auth_key

    sha1_a = sha1(msg_key + k[x : x + 32])
    sha1_b = sha1(k[32 + x : 32 + x + 16] + msg_key + k[48 + x : 48 + x + 16])
    sha1_c = sha1(k[64 + x : 64 + x + 32] + msg_key)
    sha1_d = sha1(msg_key + k[96 + x : 96 + x + 32])

    aes_key = sha1_a[0:8] + sha1_b[8:20] + sha1_c[4:16]
    aes_iv = sha1_a[8:20] + sha1_b[0:8] + sha1_c[16:20] + sha1_d[0:8]
    return aes_key, aes_iv


def aes_encrypt_local(data: bytes, auth_key: bytes, key128: bytes) -> bytes:
    aes_key, aes_iv = prepare_aes_oldmtp(auth_key, key128, send=False)
    return ige_encrypt(data, aes_key, aes_iv)


def aes_decrypt_local(data: bytes, auth_key: bytes, key128: bytes) -> bytes:
    aes_key, aes_iv = prepare_aes_oldmtp(auth_key, key128, send=False)
    return ige_decrypt(data, aes_key, aes_iv)


def create_local_key(passcode: bytes, salt: bytes) -> bytes:
    """Modern CreateLocalKey: returns the 256-byte local AES key.

    hash = SHA512(salt + passcode + salt)
    iterations = 1 if passcode is empty else 100000
    key = PBKDF2-HMAC-SHA512(hash, salt, iterations, dklen=256)
    """
    h = sha512(salt, passcode, salt)
    iterations = 1 if len(passcode) == 0 else STRONG_ITERATIONS_COUNT
    return hashlib.pbkdf2_hmac("sha512", h, salt, iterations, dklen=AUTH_KEY_SIZE)


def encrypt_local(plain_body: bytes, local_key: bytes) -> bytes:
    """Port of PrepareEncrypted(EncryptedDescriptor, key).

    ``plain_body`` is the serialized payload WITHOUT the leading 4-byte length
    field (i.e. exactly what an EncryptedDescriptor stream would contain).
    The 4-byte little-endian length prefix is added here, the buffer is padded
    to a 16-byte boundary with random bytes (only when not already aligned),
    msgKey = SHA1(buffer)[:16] and the result is ``msgKey || AES-IGE(buffer)``.
    """
    body = b"\x00\x00\x00\x00" + plain_body  # reserve the uint32 size field
    size = len(body)
    full_size = size
    if full_size & 0x0F:
        pad = 0x10 - (full_size & 0x0F)
        body = body + os.urandom(pad)
        full_size += pad
    body = struct.pack("<I", size) + body[4:]  # write the real size, LE
    msg_key = sha1(body)[:16]
    encrypted = aes_encrypt_local(body, local_key, msg_key)
    return msg_key + encrypted


def decrypt_local(encrypted: bytes, local_key: bytes) -> bytes:
    """Port of DecryptLocal. Returns the payload WITHOUT the 4-byte length
    prefix (mirrors ``encrypt_local``)."""
    if len(encrypted) <= 16 or (len(encrypted) & 0x0F):
        raise ValueError("bad encrypted part size: %d" % len(encrypted))
    msg_key = encrypted[:16]
    decrypted = aes_decrypt_local(encrypted[16:], local_key, msg_key)
    if sha1(decrypted)[:16] != msg_key:
        raise ValueError("bad decrypt key, data not decrypted - incorrect password?")
    (data_len,) = struct.unpack_from("<I", decrypted, 0)
    full_len = len(encrypted) - 16
    if data_len > len(decrypted) or data_len <= full_len - 16 or data_len < 4:
        raise ValueError("bad decrypted part size: %d" % data_len)
    return decrypted[4:data_len]


def _self_test() -> None:
    key = os.urandom(256)
    for body in (b"", b"hello", os.urandom(256), os.urandom(255), bytes(12)):
        assert decrypt_local(encrypt_local(body, key), key) == body, body
    # key id matches a hand-computed SHA1 slice
    assert auth_key_id(key) == struct.unpack_from("<Q", sha1(key), 12)[0]


if __name__ == "__main__":
    _self_test()
    print("crypto self-test OK")
