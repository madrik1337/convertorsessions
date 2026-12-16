"""Full Telegram-iOS account container builder (and reader).

Produces, offline, the minimal set of files the official app needs to recognize
ONE authorized account. Reconstructed from Telegram-iOS source (Postbox,
TelegramCore AccountManager, MtProtoKit) — see :mod:`tgsessionconv.telegram_ios`
and the README for citations.

Output layout (``root`` = what becomes ``<AppGroupContainer>/telegram-data``)::

    root/
        .tempkey                                  48 bytes (32 key + 16 salt)
        account-<uint64 recordId>/postbox/db_sqlite   SQLCipher v4 (key=.tempkey)
            t0  (key INTEGER): row key 2  -> PostboxEncoder(AuthorizedAccountState)
            t1  (key BLOB):    "persistent:datacenterAuthInfoById"
                               -> NSKeyedArchiver({NSNumber(dc): MTDatacenterAuthInfo})
            __meta_fulltext_tables (name INTEGER);  PRAGMA user_version = 4
        accounts-metadata/atomic-state            plaintext JSON (records + currentRecordId)

The authorization decision reads exactly two rows: the postbox State (t0) must
decode to ``AuthorizedAccountState`` (Account.swift) and the auth key comes from
the keychain row (t1) via MTContext. The accounts-metadata ``atomic-state`` JSON
makes the account enumerable.

Requires a SQLCipher provider (see :mod:`tgsessionconv.sqlcipher_db`).
"""

from __future__ import annotations

import json
import os
import plistlib
import struct

from . import sqlcipher_db
from .model import TelegramSession
from .postbox import PostboxEncoder
from .telegram_ios import build_auth_info_archive, generate_tempkey

CLOUD_USER_NAMESPACE = 0          # Namespaces.Peer.CloudUser
METADATA_TABLE = "t0"             # MetadataTable.tableSpec(0)
KEYCHAIN_TABLE = "t1"             # KeychainTable.tableSpec(1)
METADATA_STATE_KEY = 2           # MetadataKey.State
KEYCHAIN_ENTRY_KEY = "persistent:datacenterAuthInfoById"
AUTHORIZED_ACCOUNT_STATE = "AuthorizedAccountState"


# --------------------------------------------------------------------------
# PeerId.toInt64  (Postbox/Sources/Peer.swift)
# --------------------------------------------------------------------------
def peer_id_to_int64(user_id, namespace: int = CLOUD_USER_NAMESPACE) -> int:
    if not user_id:
        return 0
    if user_id < 0:
        data = struct.unpack("<I", struct.pack("<i", user_id))[0]
    else:
        data = user_id & 0xFFFFFFFFFFFFFFFF
    id_low = data & 0xFFFFFFFF
    id_high = (data >> 32) & 0xFFFFFFFF
    out = ((namespace & 0x7) << 32) | (id_high << 35) | id_low
    return out - 0x10000000000000000 if out >= 0x8000000000000000 else out


def build_authorized_account_state(session: TelegramSession) -> bytes:
    """The ``t0`` State value: a root PostboxEncoder object ``"_"`` wrapping an
    ``AuthorizedAccountState`` with the minimal required fields."""
    inner = PostboxEncoder()
    inner.encode_int32("isTestingEnvironment", 1 if session.test_mode else 0)
    inner.encode_int32("masterDatacenterId", session.dc_id)
    inner.encode_int64("peerId", peer_id_to_int64(session.user_id))
    inner.encode_object_array("invalidatedChannels", [])  # always written, empty
    root = PostboxEncoder()
    root.encode_object("_", AUTHORIZED_ACCOUNT_STATE, inner.data())
    return root.data()


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------
def _random_record_id() -> int:
    return int.from_bytes(os.urandom(8), "big") & 0x7FFFFFFFFFFFFFFF


# MetadataTable keys (Postbox/Sources/MetadataTable.swift), stored as raw LE ints.
META_USER_VERSION = 1
META_TRANSACTION_STATE_VERSION = 3
META_MASTER_CLIENT_ID = 4
META_REMOTE_CONTACT_COUNT = 6
POSTBOX_USER_VERSION = 25          # currentUserVersion in Postbox.swift


def _write_postbox(db_path: str, key48: bytes, session: TelegramSession):
    state_blob = build_authorized_account_state(session)
    auth_archive = build_auth_info_archive(session)
    master_client_id = struct.unpack("<q", os.urandom(8))[0]
    statements = [
        ("PRAGMA user_version = 4;", ()),
        ("CREATE TABLE __meta_fulltext_tables (name INTEGER);", ()),
        ("CREATE TABLE %s (key INTEGER PRIMARY KEY, value BLOB);" % METADATA_TABLE, ()),
        # Make the postbox look like an existing, current-version account DB so
        # openPostbox treats it as a real v25 postbox (not a fresh one).
        ("INSERT INTO %s (key, value) VALUES (?, ?);" % METADATA_TABLE,
         (META_USER_VERSION, struct.pack("<i", POSTBOX_USER_VERSION))),
        ("INSERT INTO %s (key, value) VALUES (?, ?);" % METADATA_TABLE,
         (METADATA_STATE_KEY, state_blob)),
        ("INSERT INTO %s (key, value) VALUES (?, ?);" % METADATA_TABLE,
         (META_TRANSACTION_STATE_VERSION, struct.pack("<q", 0))),
        ("INSERT INTO %s (key, value) VALUES (?, ?);" % METADATA_TABLE,
         (META_MASTER_CLIENT_ID, struct.pack("<q", master_client_id))),
        ("INSERT INTO %s (key, value) VALUES (?, ?);" % METADATA_TABLE,
         (META_REMOTE_CONTACT_COUNT, struct.pack("<i", 0))),
        ("CREATE TABLE %s (key BLOB PRIMARY KEY, value BLOB);" % KEYCHAIN_TABLE, ()),
        ("INSERT INTO %s (key, value) VALUES (?, ?);" % KEYCHAIN_TABLE,
         (KEYCHAIN_ENTRY_KEY.encode("utf-8"), auth_archive)),
    ]
    if key48 is None:
        # Plaintext postbox (what real devices use with forceEncryptionIfNoSet=false).
        import sqlite3
        if os.path.exists(db_path):
            os.remove(db_path)
        conn = sqlite3.connect(db_path)
        try:
            for sql, params in statements:
                conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()
    else:
        db = sqlcipher_db.SqlCipherDB(db_path, key48)
        for sql, params in statements:
            db.execute(sql, params)
        db.commit()


def build_backup_data(session: TelegramSession) -> str:
    """Serialize the account's ``AccountBackupData`` (the device-independent auth
    material) exactly as Telegram-iOS stores it inside the ``backupData``
    attribute: base64( JSON({masterDatacenterId, peerId, masterDatacenterKey,
    masterDatacenterKeyId}) )."""
    import base64
    from .telegram_ios import auth_key_id_signed
    inner = {
        "masterDatacenterId": session.dc_id,
        "peerId": peer_id_to_int64(session.user_id),
        "masterDatacenterKey": base64.b64encode(session.auth_key).decode("ascii"),
        "masterDatacenterKeyId": auth_key_id_signed(session.auth_key),
    }
    return base64.b64encode(json.dumps(inner).encode("utf-8")).decode("ascii")


def write_ios(session: TelegramSession, out_dir: str, *, record_id: int = None,
              tempkey: bytes = None, encrypt_postbox: bool = False,
              template: str = None, **_) -> dict:
    """Build a Telegram-iOS account container mirroring a real device: a plaintext
    Postbox at ``account-<id>/postbox/db/db_sqlite`` plus, crucially, an
    ``AccountBackupData`` attribute in ``accounts-metadata/atomic-state`` — the
    portable path Telegram-iOS uses to carry an account between installs.

    If ``template`` is a path to a known-good ``telegram-data`` folder, the auth
    is grafted onto that structure instead (most reliable for on-device import).
    Set ``encrypt_postbox=True`` to SQLCipher-encrypt the postbox instead.
    """
    if template:
        return graft_ios(session, out_dir, template)
    os.makedirs(out_dir, exist_ok=True)
    if record_id is None:
        record_id = _random_record_id()
    if tempkey is None:
        tempkey = generate_tempkey()

    uid = record_id & 0xFFFFFFFFFFFFFFFF
    account_dir = os.path.join(out_dir, "account-%d" % uid)
    db_dir = os.path.join(account_dir, "postbox", "db")
    os.makedirs(db_dir, exist_ok=True)

    tempkey_path = os.path.join(out_dir, ".tempkey")
    with open(tempkey_path, "wb") as f:
        f.write(tempkey)

    db_path = os.path.join(db_dir, "db_sqlite")
    _write_postbox(db_path, tempkey if encrypt_postbox else None, session)

    meta_dir = os.path.join(out_dir, "accounts-metadata")
    os.makedirs(meta_dir, exist_ok=True)
    atomic_state = {
        "records": [{
            "id": str(record_id),
            "attributes": [
                {"environment": {"environment": 1 if session.test_mode else 0}},
                {"sortOrder": {"order": 0}},
                {"backupData": {"data": build_backup_data(session)}},
            ],
        }],
        "currentRecordId": str(record_id),
        "accessChallengeData": {},
    }
    atomic_path = os.path.join(meta_dir, "atomic-state")
    with open(atomic_path, "w") as f:
        json.dump(atomic_state, f)

    # The AccountManager's own ValueBox (shared app data / notices) and its guard
    # box. Real devices have these; provide valid empty ones so the app finds a
    # consistent structure instead of a bare atomic-state.
    _write_empty_valuebox(os.path.join(meta_dir, "db", "db_sqlite"))
    _write_empty_valuebox(os.path.join(meta_dir, "guard_db", "db_sqlite"))

    # Empty scaffolding directories the app expects to exist (it fills them).
    for rel in (("account-%d" % uid, "postbox", "media"),
                ("accounts-metadata", "media"),
                ("accounts-metadata", "spotlight"),
                ("temp",)):
        os.makedirs(os.path.join(out_dir, *rel), exist_ok=True)

    return {
        "format": "ios",
        "root": out_dir,
        "record_id": record_id,
        "account_dir": account_dir,
        "db_sqlite": db_path,
        "tempkey": tempkey_path,
        "atomic_state": atomic_path,
        "postbox_encrypted": encrypt_postbox,
        "sqlcipher_provider": sqlcipher_db.provider_name() if encrypt_postbox else "plaintext",
    }


def graft_ios(session: TelegramSession, out_dir: str, template: str) -> dict:
    """Build a container by cloning a known-good ``telegram-data`` (``template``,
    e.g. a real device dump) and injecting this session's auth into it. This
    guarantees an app-valid structure — every table/metadata the UI expects is
    already present — which is the most reliable route for on-device import.

    Note: for a *different* account than the template's, the postbox still holds
    the template account's cached peers/messages until the app re-syncs; the
    authorization itself (auth key, dc, self peer) is replaced.
    """
    import shutil
    import sqlite3

    # template may be the telegram-data dir itself or a parent containing it.
    if not _find_account_dir(template) and os.path.isdir(os.path.join(template, "telegram-data")):
        template = os.path.join(template, "telegram-data")
    account_dir_src = _find_account_dir(template)
    if not account_dir_src:
        raise ValueError("template has no account-* directory: %r" % template)

    if os.path.abspath(out_dir) != os.path.abspath(template):
        if os.path.exists(out_dir):
            shutil.rmtree(out_dir)
        shutil.copytree(template, out_dir, symlinks=True)

    account_dir = _find_account_dir(out_dir)
    db_path = _postbox_db_path(account_dir)
    if not db_path:
        raise ValueError("template account has no postbox db_sqlite")

    state_blob = build_authorized_account_state(session)
    auth_archive = build_auth_info_archive(session)

    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("REPLACE INTO %s (key, value) VALUES (?, ?);" % METADATA_TABLE,
                     (METADATA_STATE_KEY, state_blob))
        conn.execute("REPLACE INTO %s (key, value) VALUES (?, ?);" % KEYCHAIN_TABLE,
                     (KEYCHAIN_ENTRY_KEY.encode("utf-8"), auth_archive))
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    finally:
        conn.close()

    # update atomic-state: swap backupData, keep the record id / structure
    atomic_path = os.path.join(out_dir, "accounts-metadata", "atomic-state")
    if os.path.exists(atomic_path):
        with open(atomic_path) as f:
            atomic = json.load(f)
        for rec in (atomic.get("records") or []):
            attrs = rec.get("attributes", [])
            attrs = [a for a in attrs if not (isinstance(a, dict) and "backupData" in a)]
            attrs.append({"backupData": {"data": build_backup_data(session)}})
            rec["attributes"] = attrs
        with open(atomic_path, "w") as f:
            json.dump(atomic, f)

    return {
        "format": "ios",
        "mode": "graft",
        "root": out_dir,
        "account_dir": account_dir,
        "db_sqlite": db_path,
        "atomic_state": atomic_path,
        "template": template,
    }


def _write_empty_valuebox(path: str):
    """A valid, empty plaintext Postbox ValueBox (matches a freshly-created
    SqliteValueBox: PRAGMA user_version=4 + the __meta_fulltext_tables table)."""
    import sqlite3
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        os.remove(path)
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA user_version = 4;")
        conn.execute("CREATE TABLE __meta_fulltext_tables (name INTEGER);")
        conn.commit()
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Reading (verification / inspection)
# --------------------------------------------------------------------------
def _unarchive_auth_info(blob: bytes):
    """Walk the NSKeyedArchiver graph -> {dc_id: auth_key_bytes}."""
    pl = plistlib.loads(blob)
    objs = pl["$objects"]
    root = objs[pl["$top"]["root"].data]
    result = {}
    for k_uid, v_uid in zip(root["NS.keys"], root["NS.objects"]):
        dc = objs[k_uid.data]
        info = objs[v_uid.data]
        auth_key = objs[info["authKey"].data]
        result[int(dc)] = bytes(auth_key)
    return result


def peer_id_to_user_id(peer_int64: int):
    """Reverse of :func:`peer_id_to_int64` -> ``(namespace, id)``."""
    data = peer_int64 & 0xFFFFFFFFFFFFFFFF
    legacy_ns = (data >> 32) & 0xFFFFFFFF
    id_low = data & 0xFFFFFFFF
    if legacy_ns == 0x7FFFFFFF and id_low == 0:
        return (0x7FFFFFFF, 0)
    namespace = (data >> 32) & 0x7
    offset_id_high = (data >> 35) & 0xFFFFFFFF
    if offset_id_high == 0 and namespace == 3:
        return (namespace, struct.unpack("<i", struct.pack("<I", id_low))[0])
    return (namespace, (offset_id_high << 32) | id_low)


def read_backup_data(root: str):
    """Read the account's ``AccountBackupData`` from ``accounts-metadata/
    atomic-state`` — the device-independent auth material. Returns a dict or
    ``None``. This is how Telegram-iOS itself carries an account between
    installs, so it is the most reliable thing to read.

    ``root`` may also be the path to an ``atomic-state`` file itself."""
    if os.path.isfile(root):
        atomic_path = root
    else:
        atomic_path = os.path.join(root, "accounts-metadata", "atomic-state")
    if not os.path.exists(atomic_path):
        return None
    with open(atomic_path) as f:
        atomic = json.load(f)
    return _backup_from_atomic(atomic)


def _backup_from_atomic(atomic):
    if not isinstance(atomic, dict):
        raise ValueError("invalid atomic-state object")
    records = atomic.get("records", [])
    if isinstance(records, dict):
        records = list(records.values())
    if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
        raise ValueError("invalid atomic-state records")
    current = str(atomic.get("currentRecordId", ""))
    chosen = None
    for rec in records:
        if str(rec.get("id")) == current:
            chosen = rec
            break
    chosen = chosen or (records[0] if records else None)
    if not chosen:
        return None
    attributes = chosen.get("attributes", [])
    if not isinstance(attributes, list):
        raise ValueError("invalid atomic-state attributes")
    for attr in attributes:
        if isinstance(attr, dict) and "backupData" in attr:
            import base64
            backup = attr["backupData"]
            if not isinstance(backup, dict) or not isinstance(backup.get("data"), str):
                raise ValueError("invalid atomic-state backupData.data")
            data = json.loads(base64.b64decode(backup["data"], validate=True))
            if not isinstance(data, dict):
                raise ValueError("invalid atomic-state backupData payload")
            return data
    return None


def _session_from_backup(bd: dict) -> TelegramSession:
    import base64
    try:
        auth_key = base64.b64decode(bd["masterDatacenterKey"], validate=True)
        dc_id = int(bd["masterDatacenterId"])
        user_id = None
        if "peerId" in bd:
            _, user_id = peer_id_to_user_id(int(bd["peerId"]))
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("invalid account fields in atomic-state backupData") from exc
    return TelegramSession(dc_id=dc_id, auth_key=auth_key, user_id=user_id)


def _find_account_dir(root: str):
    for n in os.listdir(root):
        p = os.path.join(root, n)
        if n.startswith("account-") and os.path.isdir(os.path.join(p, "postbox")):
            return p
    return None


def _postbox_db_path(account_dir: str):
    # Real devices nest the ValueBox as postbox/db/db_sqlite; our writer may use
    # postbox/db_sqlite. Accept either.
    for rel in (("postbox", "db", "db_sqlite"), ("postbox", "db_sqlite")):
        p = os.path.join(account_dir, *rel)
        if os.path.exists(p):
            return p
    return None


def read_ios(root: str, *, tempkey: bytes = None) -> TelegramSession:
    # 1) Preferred: the portable AccountBackupData in atomic-state.
    bd = read_backup_data(root)
    if bd and bd.get("masterDatacenterKey"):
        return _session_from_backup(bd)
    if os.path.isfile(root):
        raise ValueError("no backupData auth key in atomic-state file %r" % root)

    # 2) Fallback: read the auth key from the account postbox keychain.
    account_dir = _find_account_dir(root)
    if not account_dir:
        raise ValueError("no account-* directory found in %r" % root)
    db_path = _postbox_db_path(account_dir)
    if not db_path:
        raise ValueError("no postbox db_sqlite found under %r" % account_dir)

    if tempkey is None:
        tk_path = os.path.join(root, ".tempkey")
        tempkey = open(tk_path, "rb").read() if os.path.exists(tk_path) else None

    keychain_row = _read_keychain_row(db_path, tempkey)
    if keychain_row is None:
        raise ValueError("could not read auth info from postbox keychain")
    auth_by_dc = _unarchive_auth_info(keychain_row)
    dc_id = next(iter(auth_by_dc))
    return TelegramSession(dc_id=dc_id, auth_key=auth_by_dc[dc_id], user_id=None)


def _read_keychain_row(db_path: str, tempkey):
    key_hex = KEYCHAIN_ENTRY_KEY.encode("utf-8").hex()
    query = "SELECT hex(value) FROM %s WHERE key = x'%s'" % (KEYCHAIN_TABLE, key_hex)
    header = open(db_path, "rb").read(21)
    is_plaintext = header[:16] == b"SQLite format 3\x00" and header[20] == 0
    if is_plaintext:
        import sqlite3
        uri = "file:%s?mode=ro" % os.path.abspath(db_path)
        conn = sqlite3.connect(uri, uri=True)
        try:
            r = conn.execute(query).fetchone()
        finally:
            conn.close()
        return bytes.fromhex(r[0]) if r else None
    if tempkey is None:
        raise ValueError("encrypted postbox but no .tempkey available")
    rows = sqlcipher_db.read_rows(db_path, tempkey, query)
    return bytes.fromhex(rows[0][0]) if rows else None


def _parse_state_dc_peer(blob: bytes, default_dc: int):
    """Minimal walk of the AuthorizedAccountState root object to read
    masterDatacenterId and peerId (best-effort; used only for verification)."""
    # blob = 01 '_' 05 <typeHash:4> <len:4> <inner>
    pos = 0
    klen = blob[pos]; pos += 1 + klen
    assert blob[pos] == 5  # Object
    pos += 1 + 4
    inner_len = struct.unpack_from("<i", blob, pos)[0]; pos += 4
    inner = blob[pos:pos + inner_len]
    dc, peer = default_dc, None
    i = 0
    while i < len(inner):
        kl = inner[i]; i += 1
        name = inner[i:i + kl].decode("utf-8", "replace"); i += kl
        t = inner[i]; i += 1
        if t == 0:  # Int32
            val = struct.unpack_from("<i", inner, i)[0]; i += 4
            if name == "masterDatacenterId":
                dc = val
        elif t == 1:  # Int64
            val = struct.unpack_from("<q", inner, i)[0]; i += 8
            if name == "peerId":
                peer = val & 0xFFFFFFFFFF  # low bits ~ user id for cloud users
        elif t == 8:  # ObjectArray
            count = struct.unpack_from("<i", inner, i)[0]; i += 4
            for _ in range(count):
                i += 4  # typehash
                ln = struct.unpack_from("<i", inner, i)[0]; i += 4 + ln
        elif t == 11:  # Nil
            pass
        else:
            break
    return dc, peer
