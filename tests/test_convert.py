"""End-to-end and unit tests for the converter.

Run with:  python -m pytest tests/ -q
or simply: python tests/test_convert.py
"""

import base64
import json
import os
import sqlite3
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tgsessionconv import pyrogram_session
from tgsessionconv.aes_ige import _self_test as aes_self_test, ige_decrypt, ige_encrypt
from tgsessionconv.crypto import (
    _self_test as crypto_self_test,
    auth_key_id,
    decrypt_local,
    encrypt_local,
)
from tgsessionconv.model import TelegramSession
from tgsessionconv.tdata import read_tdata, write_tdata
from tgsessionconv.tdf import _self_test as tdf_self_test

# Exact kurigram schema (pyrogram/storage/sqlite_storage.py, VERSION 7).
KURIGRAM_SCHEMA = """
CREATE TABLE sessions (
    dc_id INTEGER PRIMARY KEY, server_address TEXT, port INTEGER,
    api_id INTEGER, test_mode INTEGER, auth_key BLOB, date INTEGER NOT NULL,
    user_id INTEGER, is_bot INTEGER);
CREATE TABLE peers (id INTEGER PRIMARY KEY, access_hash INTEGER,
    type INTEGER NOT NULL, phone_number TEXT, last_update_on INTEGER);
CREATE TABLE version (number INTEGER PRIMARY KEY);
"""


def make_pyrogram_sqlite(path, dc_id, auth_key, user_id, api_id=2040, test_mode=0, is_bot=0):
    conn = sqlite3.connect(path)
    conn.executescript(KURIGRAM_SCHEMA)
    addr = "149.154.167.51"
    conn.execute(
        "INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?)",
        (dc_id, addr, 443, api_id, test_mode, auth_key, 0, user_id, is_bot),
    )
    conn.execute("INSERT INTO version VALUES (7)")
    conn.commit()
    conn.close()


def make_string_session(dc_id, auth_key, user_id, api_id=2040, test_mode=False, is_bot=False):
    packed = struct.pack(">BI?256sQ?", dc_id, api_id, test_mode, auth_key, user_id, is_bot)
    return base64.urlsafe_b64encode(packed).decode().rstrip("=")


def test_primitive_self_tests():
    aes_self_test()
    crypto_self_test()
    tdf_self_test()


def test_encrypt_local_roundtrip():
    key = os.urandom(256)
    for body in (b"", b"x", os.urandom(300), bytes(16)):
        assert decrypt_local(encrypt_local(body, key), key) == body


def test_read_pyrogram_sqlite():
    ak = os.urandom(256)
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "acc.session")
        make_pyrogram_sqlite(p, 4, ak, 777000, api_id=12345, test_mode=0, is_bot=0)
        s = pyrogram_session.from_sqlite_file(p)
        assert s.dc_id == 4 and s.auth_key == ak and s.user_id == 777000
        assert s.api_id == 12345 and s.test_mode is False


def test_read_string_session():
    ak = os.urandom(256)
    ss = make_string_session(2, ak, 424242, api_id=99, test_mode=True, is_bot=True)
    s = pyrogram_session.from_string(ss)
    assert s.dc_id == 2 and s.auth_key == ak and s.user_id == 424242
    assert s.test_mode is True and s.is_bot is True and s.api_id == 99


def test_end_to_end_sqlite_to_tdata():
    ak = os.urandom(256)
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "acc.session")
        make_pyrogram_sqlite(p, 5, ak, 100200300)
        s = pyrogram_session.from_sqlite_file(p)
        out = os.path.join(d, "out")
        manifest = write_tdata(s, out, passcode=b"")
        # expected real-world file names
        assert manifest["account_name"] == "D877F783D5D3EF8C"
        assert os.path.exists(os.path.join(out, "tdata", "key_datas"))
        assert os.path.exists(os.path.join(out, "tdata", "D877F783D5D3EF8Cs"))
        assert os.path.exists(os.path.join(out, "tdata", "D877F783D5D3EF8C", "maps"))
        back = read_tdata(manifest["tdata_dir"])
        assert back.auth_key == ak and back.dc_id == 5 and back.user_id == 100200300


def test_end_to_end_with_passcode():
    ak = os.urandom(256)
    with tempfile.TemporaryDirectory() as d:
        s = TelegramSession(dc_id=1, auth_key=ak, user_id=555)
        out = os.path.join(d, "out")
        write_tdata(s, out, passcode=b"s3cret")
        tdata = os.path.join(out, "tdata")
        back = read_tdata(tdata, passcode=b"s3cret")
        assert back.auth_key == ak
        # wrong passcode -> failure
        try:
            read_tdata(tdata, passcode=b"nope")
            raise AssertionError("wrong passcode accepted")
        except ValueError:
            pass


def test_ios_auth_info_archive_structure():
    import plistlib
    from tgsessionconv.telegram_ios import build_auth_info_archive, auth_key_id_signed
    ak = os.urandom(256)
    s = TelegramSession(dc_id=4, auth_key=ak, user_id=123456789)
    blob = build_auth_info_archive(s)
    pl = plistlib.loads(blob)
    assert pl["$archiver"] == "NSKeyedArchiver"
    objs = pl["$objects"]
    # find the MTDatacenterAuthInfo object and its class descriptor
    info = next(o for o in objs if isinstance(o, dict) and "authKeyId" in o)
    assert info["authKeyId"] == auth_key_id_signed(ak)        # inline int64
    assert info["validUntilTimestamp"] == 2147483647          # inline int32
    # authKey is a UID reference to the raw 256-byte NSData
    key_obj = objs[info["authKey"].data]
    assert key_obj == ak
    # the dc id (4) is present as a bare-int object (dictionary key)
    assert 4 in objs
    classnames = {o.get("$classname") for o in objs if isinstance(o, dict) and "$classname" in o}
    assert "MTDatacenterAuthInfo" in classnames and "NSMutableDictionary" in classnames


def test_ios_partial_export(tmp_path=None):
    import tempfile, json
    from tgsessionconv.telegram_ios import export_ios_partial
    ak = os.urandom(256)
    s = TelegramSession(dc_id=2, auth_key=ak, user_id=777000)
    with tempfile.TemporaryDirectory() as d:
        res = export_ios_partial(s, d)
        assert os.path.exists(res["paths"]["auth_info_archive"])
        assert os.path.getsize(res["paths"]["tempkey"]) == 48
        assert os.path.getsize(res["paths"]["auth_key"]) == 256
        manifest = json.load(open(res["paths"]["manifest"]))
        assert manifest["account_directory"] == "account-777000"
        assert manifest["dc_id"] == 2


def test_telethon_roundtrips():
    from tgsessionconv import telethon_session as t
    ak = os.urandom(256)
    s = TelegramSession(dc_id=4, auth_key=ak, user_id=None)
    # string round-trip
    back = t.from_string(t.to_string(s))
    assert back.auth_key == ak and back.dc_id == 4
    # sqlite round-trip
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "t.session")
        t.to_sqlite_file(s, p)
        assert t.is_telethon_sqlite(p)
        back = t.from_sqlite_file(p)
        assert back.auth_key == ak and back.dc_id == 4


# exported by real mtcute 0.32 (writeStringSession): dc 4 + separate media dc,
# user 6123456789, auth key = bytes(range(256)).
MTCUTE_REFERENCE_STRING = (
    "AwUAAAAXAgQADjE0OS4xNTQuMTY3LjkxALsBAAAXAgQCDzE0OS4xNTQuMTY0LjI1MLsBAAAVifxs"
    "AQAAADeXebz-AAEAAAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8gISIjJCUmJygpKiss"
    "LS4vMDEyMzQ1Njc4OTo7PD0-P0BBQkNERUZHSElKS0xNTk9QUVJTVFVWV1hZWltcXV5fYGFiY2Rl"
    "ZmdoaWprbG1ub3BxcnN0dXZ3eHl6e3x9fn-AgYKDhIWGh4iJiouMjY6PkJGSk5SVlpeYmZqbnJ2e"
    "n6ChoqOkpaanqKmqq6ytrq-wsbKztLW2t7i5uru8vb6_wMHCw8TFxsfIycrLzM3Oz9DR0tPU1dbX"
    "2Nna29zd3t_g4eLj5OXm5-jp6uvs7e7v8PHy8_T19vf4-fr7_P3-_w"
)


def test_mtcute_roundtrips():
    from tgsessionconv import formats, mtcute_session as m
    s = m.from_string(MTCUTE_REFERENCE_STRING)
    assert s.dc_id == 4 and s.user_id == 6123456789 and s.is_bot is False
    assert s.auth_key == bytes(range(256)) and s.test_mode is False
    assert formats.detect(MTCUTE_REFERENCE_STRING) == "mtcute-string"

    for src in (
        TelegramSession(dc_id=5, auth_key=os.urandom(256), user_id=5123456789, is_bot=True),
        TelegramSession(dc_id=2, auth_key=os.urandom(256), test_mode=True),
    ):
        back = m.from_string(m.to_string(src))
        assert (back.dc_id, back.auth_key, back.user_id, back.is_bot, back.test_mode) == \
            (src.dc_id, src.auth_key, src.user_id, src.is_bot, src.test_mode)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "client.session")
            m.to_sqlite_file(src, p)
            assert formats.detect(p) == "mtcute"
            back = m.from_sqlite_file(p)
            assert (back.dc_id, back.auth_key, back.user_id, back.is_bot, back.test_mode) == \
                (src.dc_id, src.auth_key, src.user_id, src.is_bot, src.test_mode)

    # a pyrogram string for dc 3 also starts with byte 0x03 and must not be taken for mtcute
    pyro = make_string_session(3, os.urandom(256), 777)
    assert formats.detect(pyro) == "pyrogram-string"


def test_all_pairwise_conversions():
    from tgsessionconv import formats
    ak = os.urandom(256)
    base = TelegramSession(dc_id=2, auth_key=ak, user_id=777, api_id=42)
    with tempfile.TemporaryDirectory() as d:
        for sf in formats.ALL_FORMATS:
            sp = os.path.join(d, sf)
            formats.write(sf, base, sp)
            assert formats.detect(sp) == sf
            for tf in formats.ALL_FORMATS:
                dest = os.path.join(d, sf + "-to-" + tf)
                formats.convert(sp, dest, to_fmt=tf)
                assert formats.detect(dest) == tf, (sf, tf)
                back = formats.read_auto(dest)
                assert (back.auth_key, back.dc_id) == (ak, 2), (sf, tf)
                if not (sf.startswith("telethon") or tf.startswith("telethon")):
                    assert back.user_id == base.user_id, (sf, tf)


def test_atomic_session_outputs():
    from unittest.mock import patch
    from tgsessionconv import formats
    session = TelegramSession(dc_id=2, auth_key=os.urandom(256), user_id=777)
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "existing.session")
        for fmt in formats.FILE_FORMATS + formats.STRING_FORMATS:
            with open(path, "wb") as f:
                f.write(b"original")
            failures = ["os.replace"]
            if fmt in formats.FILE_FORMATS:
                failures.append("sqlite3.connect")
            for failure in failures:
                with patch(failure, side_effect=OSError("write failed")):
                    try:
                        formats.write(fmt, session, path)
                    except OSError:
                        pass
                    else:
                        raise AssertionError("write unexpectedly succeeded")
                with open(path, "rb") as f:
                    assert f.read() == b"original"
                assert os.listdir(d) == ["existing.session"]
            formats.write(fmt, session, path)
            assert formats.read_auto(path).auth_key == session.auth_key


def test_sqlite_sidecar_blocks_replacement():
    from tgsessionconv import formats
    session = TelegramSession(dc_id=2, auth_key=os.urandom(256))
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "existing.session")
        formats.write("mtcute", session, path)
        with open(path, "rb") as f:
            original = f.read()
        with open(path + "-wal", "wb") as f:
            f.write(b"pending")
        try:
            formats.write("mtcute", session, path)
        except OSError as exc:
            assert "sidecar" in str(exc)
        else:
            raise AssertionError("database with WAL was overwritten")
        with open(path, "rb") as f:
            assert f.read() == original


def test_auth_key_id_matches_known():
    # auth_key of all 0xAA -> known low-64 of SHA1
    ak = b"\xaa" * 256
    import hashlib
    expected = struct.unpack_from("<Q", hashlib.sha1(ak).digest(), 12)[0]
    assert auth_key_id(ak) == expected


def test_postbox_murmur_and_state_layout():
    from tgsessionconv.postbox import murmur_hash32
    from tgsessionconv import ios_postbox as ip
    # murmur matches the C reference value
    assert murmur_hash32("AuthorizedAccountState") == 1601241862
    assert murmur_hash32("AccountRecord") == -1601243955
    # peer id for a sub-2^32 user equals the user id
    assert ip.peer_id_to_int64(123456789) == 123456789
    # state blob has the documented framing
    s = TelegramSession(dc_id=4, auth_key=os.urandom(256), user_id=123456789)
    blob = ip.build_authorized_account_state(s)
    assert blob[:3].hex() == "015f05"          # key "_" + Object tag
    assert blob[3:7].hex() == "0603715f"       # murmur(AuthorizedAccountState) LE


def test_sqlcipher_lite_roundtrip():
    from tgsessionconv import sqlcipher_lite as sl
    stmts = [
        ("CREATE TABLE t0 (key INTEGER PRIMARY KEY, value BLOB);", ()),
        ("INSERT INTO t0 VALUES (2, ?);", (os.urandom(50),)),
        ("CREATE TABLE t1 (key BLOB PRIMARY KEY, value BLOB);", ()),
        ("INSERT INTO t1 VALUES (?, ?);", (b"k", os.urandom(900))),
    ]
    plain = sl.build_plaintext_db(stmts)
    assert len(plain) % 4096 == 0 and plain[20] == 80  # reserved-bytes header
    key = os.urandom(48)
    enc = sl.encrypt_db(plain, key)
    assert enc[:16] == b"SQLite format 3\x00"          # plaintext header preserved
    assert sl.decrypt_db(enc, key) == plain
    # wrong key -> HMAC failure
    try:
        sl.decrypt_db(enc, os.urandom(48))
        raise AssertionError("wrong key accepted")
    except ValueError:
        pass


def test_ios_full_roundtrip():
    import tempfile, json
    from tgsessionconv import ios_postbox as ip
    ak = os.urandom(256)
    s = TelegramSession(dc_id=2, auth_key=ak, user_id=424242)
    with tempfile.TemporaryDirectory() as d:
        manifest = ip.write_ios(s, d)
        atomic = json.load(open(manifest["atomic_state"]))
        assert atomic["currentRecordId"] == str(manifest["record_id"])
        assert os.path.basename(manifest["account_dir"]) == "account-%d" % (
            manifest["record_id"] & 0xFFFFFFFFFFFFFFFF)
        # portable AccountBackupData is present and carries the auth key
        bd = ip.read_backup_data(d)
        assert bd["masterDatacenterId"] == 2
        import base64
        assert base64.b64decode(bd["masterDatacenterKey"]) == ak
        # postbox is at postbox/db/db_sqlite
        assert manifest["db_sqlite"].endswith(os.path.join("postbox", "db", "db_sqlite"))
        back = ip.read_ios(d)
        assert back.auth_key == ak and back.dc_id == 2 and back.user_id == 424242


def test_ios_graft_onto_template():
    import tempfile
    from tgsessionconv import ios_postbox as ip
    # build a "template" container for account A, then graft account B onto it
    ak_a, ak_b = os.urandom(256), os.urandom(256)
    a = TelegramSession(dc_id=1, auth_key=ak_a, user_id=111)
    b = TelegramSession(dc_id=5, auth_key=ak_b, user_id=999)
    with tempfile.TemporaryDirectory() as d:
        template = os.path.join(d, "template")
        ip.write_ios(a, template)
        out = os.path.join(d, "grafted")
        m = ip.write_ios(b, out, template=template)
        assert m["mode"] == "graft"
        back = ip.read_ios(out)
        assert back.auth_key == ak_b and back.dc_id == 5 and back.user_id == 999
        # original template untouched
        assert ip.read_ios(template).auth_key == ak_a


def test_ios_peerid_high_bits():
    # Synthetic cloud user ID with bits above the low 32 bits.
    from tgsessionconv.ios_postbox import peer_id_to_int64, peer_id_to_user_id
    assert peer_id_to_int64((2 << 32) + 42) == (2 << 35) + 42
    assert peer_id_to_user_id((2 << 35) + 42) == (0, (2 << 32) + 42)
    # small ids are identity for cloud users
    assert peer_id_to_int64(424242) == 424242


def test_ios_encrypted_postbox_option():
    import tempfile
    from tgsessionconv import ios_postbox as ip
    ak = os.urandom(256)
    s = TelegramSession(dc_id=5, auth_key=ak, user_id=12345)
    with tempfile.TemporaryDirectory() as d:
        ip.write_ios(s, d, encrypt_postbox=True)
        back = ip.read_ios(d)  # reads backupData, but exercise keychain too:
        assert back.auth_key == ak
        # force the postbox keychain path by stripping atomic-state backupData
        import json, os as _os
        ap = _os.path.join(d, "accounts-metadata", "atomic-state")
        st = json.load(open(ap))
        st["records"][0]["attributes"] = []
        json.dump(st, open(ap, "w"))
        back2 = ip.read_ios(d)
        assert back2.auth_key == ak and back2.dc_id == 5


def test_standalone_atomic_state_file():
    import shutil
    from tgsessionconv import formats
    from tgsessionconv import ios_postbox as ip
    ak = os.urandom(256)
    s = TelegramSession(dc_id=2, auth_key=ak, user_id=123456)
    with tempfile.TemporaryDirectory() as d:
        manifest = ip.write_ios(s, os.path.join(d, "ios"))
        standalone = os.path.join(d, "atomic-state")
        shutil.copyfile(manifest["atomic_state"], standalone)
        assert formats.detect(standalone) == "ios"
        back = formats.read_auto(standalone)
        assert back.auth_key == ak and back.dc_id == 2 and back.user_id == 123456
        for fmt in ("mtcute", "mtcute-string"):
            dest = os.path.join(d, fmt)
            formats.convert(standalone, dest, to_fmt=fmt)
            assert formats.read_auto(dest).auth_key == ak
        with open(standalone) as f:
            state = json.load(f)
        state["records"] = {state["currentRecordId"]: state["records"][0]}
        with open(standalone, "w") as f:
            json.dump(state, f)
        assert formats.read_auto(standalone).auth_key == ak


def test_invalid_atomic_state():
    from tgsessionconv import formats
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "input.json")
        for records in ([], {}, [1], [{"id": "1"}], [{"attributes": None}],
                        [{"attributes": [{"backupData": {}}]}]):
            with open(path, "w") as f:
                json.dump({"records": records}, f)
            for read in (formats.detect, lambda path: formats.read("ios", path)):
                try:
                    read(path)
                except ValueError:
                    continue
                raise AssertionError("invalid records accepted")


def test_invalid_pyrogram_string():
    for value in ("AAAA", "!" * 351, "!" * 356, "A" * 355 + "="):
        try:
            pyrogram_session.from_string(value)
        except ValueError as e:
            assert "Pyrogram string session" in str(e)
        else:
            raise AssertionError("invalid string accepted")


def test_sqlcipher_lite_matches_real_engine():
    # Cross-check the pure-Python writer against a real 'sqlcipher' CLI when one
    # is available (set $TGSESSIONCONV_SQLCIPHER). Skipped otherwise.
    import shutil
    cli = os.environ.get("TGSESSIONCONV_SQLCIPHER") or shutil.which("sqlcipher")
    if not cli or not os.path.exists(cli):
        print("   (skipped: no real sqlcipher CLI)")
        return
    import subprocess, tempfile
    from tgsessionconv import sqlcipher_lite as sl
    val = os.urandom(600)
    key = os.urandom(48)
    plain = sl.build_plaintext_db([
        ("CREATE TABLE t1 (key BLOB PRIMARY KEY, value BLOB);", ()),
        ("INSERT INTO t1 VALUES (?, ?);", (b"kc", val)),
    ])
    d = tempfile.mkdtemp()
    dbp = os.path.join(d, "db_sqlite")
    with open(dbp, "wb") as f:
        f.write(sl.encrypt_db(plain, key))
    script = (
        'PRAGMA key="x\'%s\'";\n'
        "PRAGMA cipher_plaintext_header_size=32;\n"
        ".mode list\nSELECT hex(value) FROM t1;\n" % key.hex()
    )
    out = subprocess.run([cli, dbp], input=script.encode(),
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout.decode()
    assert val.hex() in out.lower(), "real sqlcipher could not read pure-python DB"


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("ok  -", fn.__name__)
    print("\n%d tests passed" % len(fns))


if __name__ == "__main__":
    _run_all()
