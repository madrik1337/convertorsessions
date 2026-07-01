"""AES-256 in IGE mode — the block cipher mode Telegram uses for MTProto and
for Telegram Desktop's local (tdata) storage.

This module is intentionally self-contained. It prefers the well-tested
``cryptography`` package when it is installed (only as a fast AES-ECB block
provider) and otherwise falls back to a compact pure-Python AES-256
implementation, so the converter has **no hard third-party dependency**.

IGE (Infinite Garble Extension) reference, matching OpenSSL's
``AES_ige_encrypt`` which tdesktop/MTProto rely on. The 32-byte IV is split
into two 16-byte halves ``iv1 || iv2``:

    encrypt block i:  c_i = E(p_i ^ iv1) ^ iv2 ; iv1 = c_i ; iv2 = p_i
    decrypt block i:  p_i = D(c_i ^ iv2) ^ iv1 ; iv1 = c_i ; iv2 = p_i

with the initial iv1 = IV[0:16], iv2 = IV[16:32].
"""

from __future__ import annotations

BLOCK = 16


# --------------------------------------------------------------------------
# AES-256 single-block backend
# --------------------------------------------------------------------------
class _EcbBackend:
    """Provides single-block AES-256 encrypt()/decrypt() primitives."""

    def __init__(self, key: bytes):
        if len(key) != 32:
            raise ValueError("AES-256 key must be 32 bytes")
        self._setup(key)

    def _setup(self, key: bytes):  # pragma: no cover - overridden
        raise NotImplementedError

    def encrypt_block(self, block: bytes) -> bytes:  # pragma: no cover
        raise NotImplementedError

    def decrypt_block(self, block: bytes) -> bytes:  # pragma: no cover
        raise NotImplementedError


try:
    from cryptography.hazmat.primitives.ciphers import (
        Cipher,
        algorithms,
        modes,
    )

    class _CryptographyBackend(_EcbBackend):
        def _setup(self, key: bytes):
            cipher = Cipher(algorithms.AES(key), modes.ECB())
            # ECB has no chaining, so a single long-lived encryptor/decryptor
            # processes any number of independent 16-byte blocks correctly.
            self._enc = cipher.encryptor()
            self._dec = cipher.decryptor()

        def encrypt_block(self, block: bytes) -> bytes:
            return self._enc.update(block)

        def decrypt_block(self, block: bytes) -> bytes:
            return self._dec.update(block)

    _DEFAULT_BACKEND = _CryptographyBackend
    HAVE_CRYPTOGRAPHY = True
except Exception:  # pragma: no cover - exercised only without cryptography
    _DEFAULT_BACKEND = None
    HAVE_CRYPTOGRAPHY = False


# --------------------------------------------------------------------------
# Pure-Python AES-256 fallback (zero dependencies)
# --------------------------------------------------------------------------
_SBOX = (
    0x63, 0x7c, 0x77, 0x7b, 0xf2, 0x6b, 0x6f, 0xc5, 0x30, 0x01, 0x67, 0x2b, 0xfe, 0xd7, 0xab, 0x76,
    0xca, 0x82, 0xc9, 0x7d, 0xfa, 0x59, 0x47, 0xf0, 0xad, 0xd4, 0xa2, 0xaf, 0x9c, 0xa4, 0x72, 0xc0,
    0xb7, 0xfd, 0x93, 0x26, 0x36, 0x3f, 0xf7, 0xcc, 0x34, 0xa5, 0xe5, 0xf1, 0x71, 0xd8, 0x31, 0x15,
    0x04, 0xc7, 0x23, 0xc3, 0x18, 0x96, 0x05, 0x9a, 0x07, 0x12, 0x80, 0xe2, 0xeb, 0x27, 0xb2, 0x75,
    0x09, 0x83, 0x2c, 0x1a, 0x1b, 0x6e, 0x5a, 0xa0, 0x52, 0x3b, 0xd6, 0xb3, 0x29, 0xe3, 0x2f, 0x84,
    0x53, 0xd1, 0x00, 0xed, 0x20, 0xfc, 0xb1, 0x5b, 0x6a, 0xcb, 0xbe, 0x39, 0x4a, 0x4c, 0x58, 0xcf,
    0xd0, 0xef, 0xaa, 0xfb, 0x43, 0x4d, 0x33, 0x85, 0x45, 0xf9, 0x02, 0x7f, 0x50, 0x3c, 0x9f, 0xa8,
    0x51, 0xa3, 0x40, 0x8f, 0x92, 0x9d, 0x38, 0xf5, 0xbc, 0xb6, 0xda, 0x21, 0x10, 0xff, 0xf3, 0xd2,
    0xcd, 0x0c, 0x13, 0xec, 0x5f, 0x97, 0x44, 0x17, 0xc4, 0xa7, 0x7e, 0x3d, 0x64, 0x5d, 0x19, 0x73,
    0x60, 0x81, 0x4f, 0xdc, 0x22, 0x2a, 0x90, 0x88, 0x46, 0xee, 0xb8, 0x14, 0xde, 0x5e, 0x0b, 0xdb,
    0xe0, 0x32, 0x3a, 0x0a, 0x49, 0x06, 0x24, 0x5c, 0xc2, 0xd3, 0xac, 0x62, 0x91, 0x95, 0xe4, 0x79,
    0xe7, 0xc8, 0x37, 0x6d, 0x8d, 0xd5, 0x4e, 0xa9, 0x6c, 0x56, 0xf4, 0xea, 0x65, 0x7a, 0xae, 0x08,
    0xba, 0x78, 0x25, 0x2e, 0x1c, 0xa6, 0xb4, 0xc6, 0xe8, 0xdd, 0x74, 0x1f, 0x4b, 0xbd, 0x8b, 0x8a,
    0x70, 0x3e, 0xb5, 0x66, 0x48, 0x03, 0xf6, 0x0e, 0x61, 0x35, 0x57, 0xb9, 0x86, 0xc1, 0x1d, 0x9e,
    0xe1, 0xf8, 0x98, 0x11, 0x69, 0xd9, 0x8e, 0x94, 0x9b, 0x1e, 0x87, 0xe9, 0xce, 0x55, 0x28, 0xdf,
    0x8c, 0xa1, 0x89, 0x0d, 0xbf, 0xe6, 0x42, 0x68, 0x41, 0x99, 0x2d, 0x0f, 0xb0, 0x54, 0xbb, 0x16,
)
_INV_SBOX = [0] * 256
for _i, _v in enumerate(_SBOX):
    _INV_SBOX[_v] = _i
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36, 0x6c, 0xd8, 0xab, 0x4d)


def _xtime(a: int) -> int:
    a <<= 1
    if a & 0x100:
        a ^= 0x11b
    return a & 0xff


def _mul(a: int, b: int) -> int:
    res = 0
    for _ in range(8):
        if b & 1:
            res ^= a
        b >>= 1
        a = _xtime(a)
    return res


class _PyAesBackend(_EcbBackend):
    def _setup(self, key: bytes):
        self._rk = self._expand_key(key)

    @staticmethod
    def _expand_key(key: bytes):
        nk, nr = 8, 14
        w = [list(key[4 * i : 4 * i + 4]) for i in range(nk)]
        for i in range(nk, 4 * (nr + 1)):
            temp = list(w[i - 1])
            if i % nk == 0:
                temp = temp[1:] + temp[:1]
                temp = [_SBOX[b] for b in temp]
                temp[0] ^= _RCON[i // nk - 1]
            elif i % nk == 4:
                temp = [_SBOX[b] for b in temp]
            w.append([w[i - nk][j] ^ temp[j] for j in range(4)])
        # Flatten into 15 round keys of 16 bytes each.
        return [bytes(b for word in w[4 * r : 4 * r + 4] for b in word) for r in range(nr + 1)]

    def encrypt_block(self, block: bytes) -> bytes:
        s = list(block)
        rk = self._rk
        s = [s[i] ^ rk[0][i] for i in range(16)]
        for rnd in range(1, 14):
            s = self._sub_shift_mix(s)
            s = [s[i] ^ rk[rnd][i] for i in range(16)]
        # final round (no MixColumns)
        s = [_SBOX[b] for b in s]
        s = self._shift_rows(s)
        s = [s[i] ^ rk[14][i] for i in range(16)]
        return bytes(s)

    def decrypt_block(self, block: bytes) -> bytes:
        s = list(block)
        rk = self._rk
        s = [s[i] ^ rk[14][i] for i in range(16)]
        for rnd in range(13, 0, -1):
            s = self._inv_shift_rows(s)
            s = [_INV_SBOX[b] for b in s]
            s = [s[i] ^ rk[rnd][i] for i in range(16)]
            s = self._inv_mix_columns(s)
        s = self._inv_shift_rows(s)
        s = [_INV_SBOX[b] for b in s]
        s = [s[i] ^ rk[0][i] for i in range(16)]
        return bytes(s)

    @staticmethod
    def _shift_rows(s):
        return [
            s[0], s[5], s[10], s[15],
            s[4], s[9], s[14], s[3],
            s[8], s[13], s[2], s[7],
            s[12], s[1], s[6], s[11],
        ]

    @staticmethod
    def _inv_shift_rows(s):
        return [
            s[0], s[13], s[10], s[7],
            s[4], s[1], s[14], s[11],
            s[8], s[5], s[2], s[15],
            s[12], s[9], s[6], s[3],
        ]

    def _sub_shift_mix(self, s):
        s = [_SBOX[b] for b in s]
        s = self._shift_rows(s)
        out = [0] * 16
        for c in range(4):
            col = s[4 * c : 4 * c + 4]
            out[4 * c + 0] = _xtime(col[0]) ^ (_xtime(col[1]) ^ col[1]) ^ col[2] ^ col[3]
            out[4 * c + 1] = col[0] ^ _xtime(col[1]) ^ (_xtime(col[2]) ^ col[2]) ^ col[3]
            out[4 * c + 2] = col[0] ^ col[1] ^ _xtime(col[2]) ^ (_xtime(col[3]) ^ col[3])
            out[4 * c + 3] = (_xtime(col[0]) ^ col[0]) ^ col[1] ^ col[2] ^ _xtime(col[3])
        return out

    @staticmethod
    def _inv_mix_columns(s):
        out = [0] * 16
        for c in range(4):
            col = s[4 * c : 4 * c + 4]
            out[4 * c + 0] = _mul(col[0], 14) ^ _mul(col[1], 11) ^ _mul(col[2], 13) ^ _mul(col[3], 9)
            out[4 * c + 1] = _mul(col[0], 9) ^ _mul(col[1], 14) ^ _mul(col[2], 11) ^ _mul(col[3], 13)
            out[4 * c + 2] = _mul(col[0], 13) ^ _mul(col[1], 9) ^ _mul(col[2], 14) ^ _mul(col[3], 11)
            out[4 * c + 3] = _mul(col[0], 11) ^ _mul(col[1], 13) ^ _mul(col[2], 9) ^ _mul(col[3], 14)
        return out


if _DEFAULT_BACKEND is None:
    _DEFAULT_BACKEND = _PyAesBackend


# --------------------------------------------------------------------------
# Public IGE API
# --------------------------------------------------------------------------
def _xor(a: bytes, b: bytes) -> bytes:
    return bytes(x ^ y for x, y in zip(a, b))


def ige_encrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    if len(data) % BLOCK:
        raise ValueError("IGE data length must be a multiple of 16")
    if len(iv) != 32:
        raise ValueError("IGE iv must be 32 bytes")
    cipher = _DEFAULT_BACKEND(key)
    iv1, iv2 = iv[:BLOCK], iv[BLOCK:]
    out = bytearray()
    for i in range(0, len(data), BLOCK):
        p = data[i : i + BLOCK]
        c = _xor(cipher.encrypt_block(_xor(p, iv1)), iv2)
        out += c
        iv1, iv2 = c, p
    return bytes(out)


def ige_decrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    if len(data) % BLOCK:
        raise ValueError("IGE data length must be a multiple of 16")
    if len(iv) != 32:
        raise ValueError("IGE iv must be 32 bytes")
    cipher = _DEFAULT_BACKEND(key)
    iv1, iv2 = iv[:BLOCK], iv[BLOCK:]
    out = bytearray()
    for i in range(0, len(data), BLOCK):
        c = data[i : i + BLOCK]
        p = _xor(cipher.decrypt_block(_xor(c, iv2)), iv1)
        out += p
        iv1, iv2 = c, p
    return bytes(out)


def cbc_encrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    if len(data) % BLOCK:
        raise ValueError("CBC data length must be a multiple of 16")
    if len(iv) != BLOCK:
        raise ValueError("CBC iv must be 16 bytes")
    cipher = _DEFAULT_BACKEND(key)
    prev = iv
    out = bytearray()
    for i in range(0, len(data), BLOCK):
        prev = cipher.encrypt_block(_xor(data[i : i + BLOCK], prev))
        out += prev
    return bytes(out)


def cbc_decrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    if len(data) % BLOCK:
        raise ValueError("CBC data length must be a multiple of 16")
    if len(iv) != BLOCK:
        raise ValueError("CBC iv must be 16 bytes")
    cipher = _DEFAULT_BACKEND(key)
    prev = iv
    out = bytearray()
    for i in range(0, len(data), BLOCK):
        block = data[i : i + BLOCK]
        out += _xor(cipher.decrypt_block(block), prev)
        prev = block
    return bytes(out)


def _self_test() -> None:
    """NIST AES-256 ECB known-answer vector + IGE round-trip sanity check."""
    key = bytes.fromhex(
        "603deb1015ca71be2b73aef0857d7781"
        "1f352c073b6108d72d9810a30914dff4"
    )
    pt = bytes.fromhex("6bc1bee22e409f96e93d7e117393172a")
    expected = bytes.fromhex("f3eed1bdb5d2a03c064b5a7e3db181f8")
    got = _DEFAULT_BACKEND(key).encrypt_block(pt)
    assert got == expected, f"AES-256 KAT failed: {got.hex()}"
    assert _DEFAULT_BACKEND(key).decrypt_block(expected) == pt, "AES-256 decrypt KAT failed"
    iv = bytes(range(32))
    blob = bytes(range(48))
    assert ige_decrypt(ige_encrypt(blob, key, iv), key, iv) == blob, "IGE round-trip failed"
    assert cbc_decrypt(cbc_encrypt(blob, key, iv[:16]), key, iv[:16]) == blob, "CBC round-trip failed"


if __name__ == "__main__":
    _self_test()
    print("aes_ige self-test OK (backend: %s)" % ("cryptography" if HAVE_CRYPTOGRAPHY else "pure-python"))
