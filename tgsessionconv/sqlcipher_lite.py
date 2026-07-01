"""A dependency-free reader/writer for SQLCipher-4 databases.

Enough of the SQLCipher-4 page format to build and read the small encrypted
Postbox database Telegram-iOS uses. Reconstructed from the SQLCipher source
(``crypto_impl.c`` / ``crypto.c`` in the amalgamation) and verified byte-for-byte
against the real ``sqlcipher`` engine.

Format (defaults, raw key):
  * page_size 4096, reserve 80 = IV(16) + HMAC-SHA512(64) at the end of each page
  * key material = 32-byte AES-256 key + 16-byte salt (Telegram's ``.tempkey``)
  * hmac_key = PBKDF2-HMAC-SHA512(enc_key, salt XOR 0x3a, iter=2, 32 bytes)
  * per page: AES-256-CBC(enc_key, random IV) over the data region; then
    HMAC-SHA512(hmac_key, ciphertext || IV || pgno_le32) stored after the IV
  * page 1 keeps its first ``plaintext_header_size`` (32) bytes in the clear
    (the standard SQLite header); the salt is supplied via the key, not the file.

The *inner* plaintext database is produced with the standard-library ``sqlite3``
module by seeding an empty database whose header already declares 80 reserved
bytes per page, so SQLite lays out every page for SQLCipher automatically.
"""

from __future__ import annotations

import hashlib
import hmac as _hmac
import os
import sqlite3
import struct
import tempfile

from .aes_ige import cbc_decrypt, cbc_encrypt

PAGE_SIZE = 4096
RESERVE_SZ = 80
IV_SZ = 16
HMAC_SZ = 64
KEY_SZ = 32
SALT_SZ = 16
PLAINTEXT_HEADER_SZ = 32
HMAC_SALT_MASK = 0x3A
FAST_KDF_ITER = 2


# --------------------------------------------------------------------------
# Key derivation
# --------------------------------------------------------------------------
def derive_keys(key_material: bytes):
    """From the 48-byte raw key (32 enc key + 16 salt) return
    ``(enc_key, hmac_key, salt)`` exactly as sqlcipher_cipher_ctx_key_derive."""
    if len(key_material) != KEY_SZ + SALT_SZ:
        raise ValueError("key material must be 48 bytes (32 key + 16 salt)")
    enc_key = key_material[:KEY_SZ]
    salt = key_material[KEY_SZ:]
    hmac_salt = bytes(b ^ HMAC_SALT_MASK for b in salt)
    hmac_key = hashlib.pbkdf2_hmac("sha512", enc_key, hmac_salt, FAST_KDF_ITER, dklen=KEY_SZ)
    return enc_key, hmac_key, salt


def _page_hmac(hmac_key: bytes, ciphertext: bytes, iv: bytes, pgno: int) -> bytes:
    return _hmac.new(hmac_key, ciphertext + iv + struct.pack("<I", pgno), hashlib.sha512).digest()


# --------------------------------------------------------------------------
# Whole-file encrypt / decrypt
# --------------------------------------------------------------------------
def encrypt_db(plaintext: bytes, key_material: bytes) -> bytes:
    if len(plaintext) % PAGE_SIZE:
        raise ValueError("plaintext db size must be a multiple of %d" % PAGE_SIZE)
    enc_key, hmac_key, _ = derive_keys(key_material)
    out = bytearray()
    npages = len(plaintext) // PAGE_SIZE
    for i in range(npages):
        pgno = i + 1
        page = plaintext[i * PAGE_SIZE : (i + 1) * PAGE_SIZE]
        offset = PLAINTEXT_HEADER_SZ if pgno == 1 else 0
        size = PAGE_SIZE - offset - RESERVE_SZ
        header = page[:offset]
        data = page[offset : offset + size]
        iv = os.urandom(IV_SZ)
        ciphertext = cbc_encrypt(data, enc_key, iv)
        mac = _page_hmac(hmac_key, ciphertext, iv, pgno)
        # reserve = IV(16) + HMAC(64) == 80, no leftover padding
        out += header + ciphertext + iv + mac
    return bytes(out)


def decrypt_db(encrypted: bytes, key_material: bytes) -> bytes:
    if len(encrypted) % PAGE_SIZE:
        raise ValueError("encrypted db size must be a multiple of %d" % PAGE_SIZE)
    enc_key, hmac_key, _ = derive_keys(key_material)
    out = bytearray()
    npages = len(encrypted) // PAGE_SIZE
    for i in range(npages):
        pgno = i + 1
        page = encrypted[i * PAGE_SIZE : (i + 1) * PAGE_SIZE]
        offset = PLAINTEXT_HEADER_SZ if pgno == 1 else 0
        size = PAGE_SIZE - offset - RESERVE_SZ
        header = page[:offset]
        ciphertext = page[offset : offset + size]
        iv = page[offset + size : offset + size + IV_SZ]
        stored_mac = page[offset + size + IV_SZ : offset + size + IV_SZ + HMAC_SZ]
        if not _hmac.compare_digest(stored_mac, _page_hmac(hmac_key, ciphertext, iv, pgno)):
            raise ValueError("SQLCipher HMAC mismatch on page %d (wrong key?)" % pgno)
        data = cbc_decrypt(ciphertext, enc_key, iv)
        out += header + data + b"\x00" * RESERVE_SZ
    return bytes(out)


# --------------------------------------------------------------------------
# Inner plaintext SQLite database with 80 reserved bytes per page
# --------------------------------------------------------------------------
def empty_reserved_db(page_size: int = PAGE_SIZE, reserve: int = RESERVE_SZ) -> bytes:
    """A valid, empty SQLite database whose header declares ``reserve`` reserved
    bytes per page. Opening this with stdlib ``sqlite3`` and writing to it yields
    a database laid out exactly the way SQLCipher expects."""
    usable = page_size - reserve
    page = bytearray(page_size)
    h = page
    h[0:16] = b"SQLite format 3\x00"
    struct.pack_into(">H", h, 16, page_size if page_size < 65536 else 1)
    h[18] = 1                       # file format write version (legacy/rollback)
    h[19] = 1                       # file format read version
    h[20] = reserve                 # reserved bytes per page
    h[21] = 64                      # max embedded payload fraction
    h[22] = 32                      # min embedded payload fraction
    h[23] = 32                      # leaf payload fraction
    struct.pack_into(">I", h, 24, 1)        # file change counter
    struct.pack_into(">I", h, 28, 1)        # database size in pages
    struct.pack_into(">I", h, 44, 4)        # schema format number
    struct.pack_into(">I", h, 56, 1)        # text encoding = UTF-8
    struct.pack_into(">I", h, 92, 1)        # version-valid-for
    struct.pack_into(">I", h, 96, 3033000)  # SQLITE_VERSION_NUMBER (indicative)
    # sqlite_master root: empty table b-tree leaf, header at offset 100
    bt = 100
    page[bt] = 0x0D                          # leaf table b-tree
    struct.pack_into(">H", page, bt + 1, 0)  # first freeblock
    struct.pack_into(">H", page, bt + 3, 0)  # number of cells
    struct.pack_into(">H", page, bt + 5, usable & 0xFFFF)  # cell content area start
    page[bt + 7] = 0                         # fragmented free bytes
    return bytes(page)


def build_plaintext_db(statements) -> bytes:
    """Run ``statements`` (list of ``(sql, params)``) against a fresh reserved-80
    SQLite DB and return the raw file bytes."""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    try:
        tmp.write(empty_reserved_db())
        tmp.close()
        conn = sqlite3.connect(tmp.name)
        try:
            for sql, params in statements:
                conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()
        with open(tmp.name, "rb") as f:
            return f.read()
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def read_plaintext_db(plaintext: bytes, query: str):
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    try:
        tmp.write(plaintext)
        tmp.close()
        conn = sqlite3.connect(tmp.name)
        try:
            return conn.execute(query).fetchall()
        finally:
            conn.close()
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def _self_test():
    stmts = [
        ("CREATE TABLE t0 (key INTEGER PRIMARY KEY, value BLOB);", ()),
        ("INSERT INTO t0 VALUES (2, ?);", (os.urandom(100),)),
        ("CREATE TABLE t1 (key BLOB PRIMARY KEY, value BLOB);", ()),
        ("INSERT INTO t1 VALUES (?, ?);", (b"k", os.urandom(700))),
    ]
    plain = build_plaintext_db(stmts)
    key = os.urandom(48)
    enc = encrypt_db(plain, key)
    assert decrypt_db(enc, key) == plain, "SQLCipher-lite round-trip failed"


if __name__ == "__main__":
    _self_test()
    print("sqlcipher_lite self-test OK")
