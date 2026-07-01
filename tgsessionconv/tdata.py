"""Write (and read back) a Telegram Desktop ``tdata`` folder.

Reconstructed from:
  * storage_domain.cpp       (the ``key_data`` domain file / multi-account list)
  * storage_account.cpp      (``writeMtpData``, ``writeMap``, data-name hashing)
  * main_account.cpp         (``serializeMtpAuthorization``, ``ComposeDataString``)

Resulting on-disk layout for a single account (default ``data_name='data'``,
``index=0`` -> hashed name ``D877F783D5D3EF8C``)::

    tdata/
        key_datas                  # salt + passcode-wrapped local key + account list
        D877F783D5D3EF8Cs          # MTP authorization (the auth_key lives here)
        D877F783D5D3EF8C/
            maps                   # account map (empty but well-formed)
"""

from __future__ import annotations

import hashlib
import os
import struct
from typing import List

from .crypto import create_local_key, decrypt_local, encrypt_local
from .model import TelegramSession
from .qt import QDataStreamReader, QDataStreamWriter
from .tdf import DEFAULT_APP_VERSION, build_tdf, parse_tdf

DBI_MTP_AUTHORIZATION = 0x4B          # storage_settings_scheme.h
KWIDE_IDS_TAG = 0xFFFFFFFFFFFFFFFF    # main_account.cpp: kWideIdsTag = ~uint64(0)
SALT_SIZE = 32
LOCAL_KEY_SIZE = 256


# --------------------------------------------------------------------------
# Name hashing (storage_account.cpp / details::ToFilePart)
# --------------------------------------------------------------------------
def compute_data_name_key(data_name: str) -> int:
    digest = hashlib.md5(data_name.encode("utf-8")).digest()
    return struct.unpack_from("<Q", digest, 0)[0]


def to_file_part(val: int) -> str:
    out = []
    for _ in range(16):
        v = val & 0x0F
        out.append(chr(ord("0") + v) if v < 0x0A else chr(ord("A") + (v - 0x0A)))
        val >>= 4
    return "".join(out)


def compose_data_string(data_name: str, index: int) -> str:
    result = data_name.replace("#", "")
    if index > 0:
        result += "#" + str(index + 1)
    return result


def account_file_part(data_name: str, index: int) -> str:
    return to_file_part(compute_data_name_key(compose_data_string(data_name, index)))


# --------------------------------------------------------------------------
# Serialization of the MTP authorization blob (main_account.cpp)
# --------------------------------------------------------------------------
def serialize_mtp_authorization(session: TelegramSession, main_dc_id: int) -> bytes:
    w = QDataStreamWriter()
    w.write_uint64(KWIDE_IDS_TAG)
    w.write_uint64(session.user_id or 0)
    w.write_int32(main_dc_id)
    # keys
    w.write_int32(1)
    w.write_int32(main_dc_id)
    w.write_raw(session.auth_key)  # 256 raw bytes (AuthKey::write -> writeRawData)
    # keysToDestroy
    w.write_int32(0)
    return w.data()


# --------------------------------------------------------------------------
# File builders
# --------------------------------------------------------------------------
def build_key_data_file(
    local_key: bytes,
    passcode: bytes,
    account_indexes: List[int],
    active_index: int,
    version: int,
) -> bytes:
    salt = os.urandom(SALT_SIZE)
    passcode_key = create_local_key(passcode, salt)
    passcode_key_encrypted = encrypt_local(local_key, passcode_key)

    info = QDataStreamWriter()
    info.write_int32(len(account_indexes))
    for idx in account_indexes:
        info.write_int32(idx)
    info.write_int32(active_index)
    info_encrypted = encrypt_local(info.data(), local_key)

    return build_tdf([salt, passcode_key_encrypted, info_encrypted], version)


def build_mtp_data_file(session: TelegramSession, local_key: bytes, version: int) -> bytes:
    serialized = serialize_mtp_authorization(session, session.dc_id)
    content = QDataStreamWriter()
    content.write_uint32(DBI_MTP_AUTHORIZATION)
    content.write_bytearray(serialized)
    encrypted = encrypt_local(content.data(), local_key)
    return build_tdf([encrypted], version)


def build_map_file(local_key: bytes, version: int) -> bytes:
    # Two legacy (null) byte arrays, then an encrypted but empty map body.
    encrypted_map = encrypt_local(b"", local_key)
    return build_tdf([None, None, encrypted_map], version)


# --------------------------------------------------------------------------
# Top-level writer
# --------------------------------------------------------------------------
def _write_file(path: str, content: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(content)


def write_tdata(
    session: TelegramSession,
    out_dir: str,
    *,
    passcode: bytes = b"",
    data_name: str = "data",
    index: int = 0,
    version: int = DEFAULT_APP_VERSION,
    local_key: bytes = None,
) -> dict:
    """Materialize a ``tdata`` folder under ``out_dir`` and return a manifest."""
    if isinstance(passcode, str):
        passcode = passcode.encode("utf-8")
    tdata = os.path.join(out_dir, "tdata")
    if local_key is None:
        local_key = os.urandom(LOCAL_KEY_SIZE)

    # 1) domain key file (key_<dataName> + 's' postfix)  -> "key_datas"
    key_file = build_key_data_file(local_key, passcode, [index], index, version)
    key_path = os.path.join(tdata, "key_" + data_name + "s")
    _write_file(key_path, key_file)

    # 2) MTP authorization file: tdata/<hex>s
    hexname = account_file_part(data_name, index)
    mtp_path = os.path.join(tdata, hexname + "s")
    _write_file(mtp_path, build_mtp_data_file(session, local_key, version))

    # 3) account map: tdata/<hex>/maps
    map_path = os.path.join(tdata, hexname, "maps")
    _write_file(map_path, build_map_file(local_key, version))

    return {
        "tdata_dir": tdata,
        "key_file": key_path,
        "mtp_file": mtp_path,
        "map_file": map_path,
        "account_name": hexname,
        "app_version": version,
        "has_passcode": bool(passcode),
    }


# --------------------------------------------------------------------------
# Reader (round-trip verification / inspection)
# --------------------------------------------------------------------------
def read_tdata(
    tdata_dir: str,
    *,
    passcode: bytes = b"",
    data_name: str = "data",
    index: int = 0,
) -> TelegramSession:
    if isinstance(passcode, str):
        passcode = passcode.encode("utf-8")

    # key file -> local key + account list
    key_path = _resolve(os.path.join(tdata_dir, "key_" + data_name))
    with open(key_path, "rb") as f:
        _, reader = parse_tdf(f.read())
    salt = reader.read_bytearray()
    key_encrypted = reader.read_bytearray()
    info_encrypted = reader.read_bytearray()

    passcode_key = create_local_key(passcode, salt)
    local_key = decrypt_local(key_encrypted, passcode_key)
    if len(local_key) != LOCAL_KEY_SIZE:
        raise ValueError("decoded local key has wrong size: %d" % len(local_key))

    info = QDataStreamReader(decrypt_local(info_encrypted, local_key))
    count = info.read_int32()
    indexes = [info.read_int32() for _ in range(count)]
    _ = info.read_int32()  # active index
    if index not in indexes:
        raise ValueError("account index %d not present in %r" % (index, indexes))

    # MTP file -> auth key
    hexname = account_file_part(data_name, index)
    mtp_path = _resolve(os.path.join(tdata_dir, hexname))
    with open(mtp_path, "rb") as f:
        _, mtp_reader = parse_tdf(f.read())
    encrypted = mtp_reader.read_bytearray()
    content = QDataStreamReader(decrypt_local(encrypted, local_key))
    block_id = content.read_uint32()
    if block_id != DBI_MTP_AUTHORIZATION:
        raise ValueError("unexpected block id 0x%x" % block_id)
    serialized = content.read_bytearray()

    s = QDataStreamReader(serialized)
    tag = s.read_uint64()
    if tag == KWIDE_IDS_TAG:
        user_id = s.read_uint64()
        main_dc_id = s.read_int32()
    else:
        # legacy: tag was actually (userId<<32 | mainDcId)
        user_id = tag >> 32
        main_dc_id = tag & 0xFFFFFFFF
    keys_count = s.read_int32()
    auth_key = None
    for _ in range(keys_count):
        dc = s.read_int32()
        data = s.read_raw(256)
        if dc == main_dc_id:
            auth_key = data
    if auth_key is None:
        raise ValueError("no auth key for main dc %d" % main_dc_id)

    return TelegramSession(dc_id=main_dc_id, auth_key=auth_key, user_id=user_id)


def _resolve(base: str) -> str:
    for postfix in ("s", "0", "1"):
        candidate = base + postfix
        if os.path.exists(candidate):
            return candidate
    raise FileNotFoundError(base + "{s,0,1}")
