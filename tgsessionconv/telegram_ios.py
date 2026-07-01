"""Telegram-iOS account artifacts.

Research summary (citations are to TelegramMessenger/Telegram-iOS @ master):

* The legacy ``MTFileBasedKeychain`` is now an empty stub — MtProtoKit no longer
  writes its own ``.keychain`` file. ``MTContext`` persists the whole
  datacenter→authInfo map through an abstract ``MTKeychain`` whose concrete impl
  (TelegramCore ``Network.swift`` ``Keychain``) routes into the **per-account
  encrypted Postbox database**.
* On disk:
    <rootPath>/account-<uint64 id>/postbox/db_sqlite     (SQLCipher-encrypted)
    <rootPath>/accounts-metadata/db/db_sqlite            (plaintext index)
    <rootPath>/.tempkey                                  (48 bytes = 32 key + 16 salt)
  where ``rootPath = <appGroupContainer>/telegram-data``.
* The Postbox cipher key is the plaintext ``.tempkey`` (BuildConfig
  ``deviceSpecificEncryptionParameters``); the Secure-Enclave path is commented
  out — so it is **NOT** device-bound and offline construction is feasible.
* Inside the account Postbox, the auth key lives in the ``KeychainTable`` row
  ``"persistent:datacenterAuthInfoById"`` as ``NSKeyedArchiver`` of
  ``{ NSNumber(dcId) : MTDatacenterAuthInfo }`` (MTContext.m:762), plus an
  ``AuthorizedAccountState(masterDatacenterId:, peerId:)``.
* ``authKeyId`` = last 8 bytes of ``SHA1(authKey)`` read as little-endian int64
  (MTDatacenterAuthMessageService.m:692-695).

This module produces the **device-independent, fully-specified** building blocks:
the exact ``NSKeyedArchiver`` blob, the auth-key id, the ``.tempkey`` and the
account directory name. It does NOT (yet) assemble the SQLCipher Postbox /
accounts-metadata databases — that step needs a SQLCipher binding and is best
validated on-device; see ``export_ios_partial`` and the README.
"""

from __future__ import annotations

import json
import os
import struct

from .crypto import sha1
from .model import TelegramSession
from .nskeyedarchiver import NSArray, NSData, NSDictionary, NSObject, archive

KEYCHAIN_ENTRY_KEY = "persistent:datacenterAuthInfoById"
AUTH_INFO_SELECTOR_PERSISTENT = 0
INT32_MAX = 2147483647


def auth_key_id_signed(auth_key: bytes) -> int:
    """authKeyId as a signed int64 (the bit pattern stored by Telegram-iOS).

    = last 8 bytes of SHA1(authKey) interpreted as little-endian int64.
    """
    if len(auth_key) != 256:
        raise ValueError("auth_key must be 256 bytes")
    return struct.unpack("<q", sha1(auth_key)[-8:])[0]


def account_directory_name(account_id: int) -> str:
    """``account-<uint64 id>`` (Account.swift accountRecordIdPathName)."""
    return "account-%d" % (account_id & 0xFFFFFFFFFFFFFFFF)


def generate_tempkey() -> bytes:
    """48-byte plaintext Postbox cipher material (32-byte key + 16-byte salt)."""
    return os.urandom(48)


def build_datacenter_auth_info_node(session: TelegramSession) -> NSObject:
    return NSObject(
        classname="MTDatacenterAuthInfo",
        classes=("MTDatacenterAuthInfo", "NSObject"),
        fields={
            "authKey": NSData(session.auth_key),
            "authKeyId": auth_key_id_signed(session.auth_key),  # encodeInt64
            "validUntilTimestamp": INT32_MAX,                   # encodeInt32
            "saltSet": NSArray([]),                             # empty -> filled after sync
            "authKeyAttributes": NSDictionary([]),              # empty dict
        },
    )


def build_auth_info_archive(session: TelegramSession) -> bytes:
    """The exact value stored at keychain key ``persistent:datacenterAuthInfoById``:
    ``NSKeyedArchiver`` of ``{ NSNumber(dcId) : MTDatacenterAuthInfo }``.

    For the persistent selector the map key equals the datacenter id
    (``authInfoMapKey = (selector<<32)|dc`` with ``selector == 0``).
    """
    dc_key = (AUTH_INFO_SELECTOR_PERSISTENT << 32) | session.dc_id
    root = NSDictionary(
        items=[(dc_key, build_datacenter_auth_info_node(session))],
        classname="NSMutableDictionary",
        classes=("NSMutableDictionary", "NSDictionary", "NSObject"),
    )
    return archive(root)


def export_ios_partial(session: TelegramSession, out_dir: str, account_id: int = None) -> dict:
    """Emit the device-independent iOS artifacts plus a manifest describing the
    full target layout and the remaining (SQLCipher Postbox) assembly step.

    This is intentionally a PARTIAL export: the pieces written here are exact and
    verifiable; turning them into an importable account additionally requires
    writing the SQLCipher ``db_sqlite`` databases, which needs a SQLCipher
    binding and on-device validation.
    """
    if account_id is None:
        account_id = session.user_id or 0
    os.makedirs(out_dir, exist_ok=True)

    archive_blob = build_auth_info_archive(session)
    tempkey = generate_tempkey()
    acc_dir = account_directory_name(account_id)

    paths = {
        "auth_info_archive": os.path.join(out_dir, "persistent_datacenterAuthInfoById.plist"),
        "tempkey": os.path.join(out_dir, "tempkey.bin"),
        "auth_key": os.path.join(out_dir, "auth_key.bin"),
        "manifest": os.path.join(out_dir, "manifest.json"),
    }
    with open(paths["auth_info_archive"], "wb") as f:
        f.write(archive_blob)
    with open(paths["tempkey"], "wb") as f:
        f.write(tempkey)
    with open(paths["auth_key"], "wb") as f:
        f.write(session.auth_key)

    manifest = {
        "status": "PARTIAL - device-independent artifacts only",
        "dc_id": session.dc_id,
        "user_id": session.user_id,
        "auth_key_id_signed": auth_key_id_signed(session.auth_key),
        "account_directory": acc_dir,
        "keychain_entry_key": KEYCHAIN_ENTRY_KEY,
        "target_layout": {
            "root_path": "<appGroupContainer>/telegram-data",
            "account_postbox": "<root>/%s/postbox/db_sqlite (SQLCipher; key+salt = .tempkey)" % acc_dir,
            "accounts_metadata": "<root>/accounts-metadata/db/db_sqlite (plaintext SQLite, AccountManager record)",
            "tempkey_file": "<root>/.tempkey (the 48 bytes emitted here)",
        },
        "remaining_steps": [
            "Create the SQLCipher account DB with PRAGMA key=x'<hex(tempkey)>' and "
            "PRAGMA cipher_plaintext_header_size=32.",
            "Insert KeychainTable (table id 1) row: key=ValueBoxKey('%s'), "
            "value=<persistent_datacenterAuthInfoById.plist>." % KEYCHAIN_ENTRY_KEY,
            "Insert a serialized AuthorizedAccountState(masterDatacenterId=%d, peerId=%s) "
            "into the postbox metadata." % (session.dc_id, session.user_id),
            "Register the account in accounts-metadata so AccountManager enumerates it.",
        ],
    }
    with open(paths["manifest"], "w") as f:
        json.dump(manifest, f, indent=2)

    return {"paths": paths, "manifest": manifest, "archive_size": len(archive_blob)}
