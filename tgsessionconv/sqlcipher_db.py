"""SQLCipher access layer for building Telegram-iOS account databases.

Telegram-iOS opens its per-account Postbox database as a SQLCipher-4 DB with a
**raw** key (``PRAGMA key = "x'<hex(key||salt)>'"``) and
``cipher_plaintext_header_size = 32``. This module reproduces that.

Backends, in priority order (override with ``$TGSESSIONCONV_SQLCIPHER_BACKEND``
= ``lite`` | ``binding`` | ``cli``):

1. ``lite`` — a dependency-free pure-Python SQLCipher-4 implementation
   (:mod:`tgsessionconv.sqlcipher_lite`), verified against the real engine.
   **This is the default, so iOS output needs no external SQLCipher.**
2. ``binding`` — a Python binding (``sqlcipher3`` / ``pysqlcipher3``) if installed.
3. ``cli`` — a ``sqlcipher`` command-line tool (``$TGSESSIONCONV_SQLCIPHER`` or PATH).
"""

from __future__ import annotations

import os
import shutil
import subprocess

from . import sqlcipher_lite

DEFAULT_PLAINTEXT_HEADER = 32
DEFAULT_COMPATIBILITY = 4
DEFAULT_PAGE_SIZE = 4096


def _find_binding():
    for mod in ("sqlcipher3", "pysqlcipher3.dbapi2"):
        try:
            return __import__(mod, fromlist=["connect"])
        except Exception:
            continue
    return None


def _find_cli():
    env = os.environ.get("TGSESSIONCONV_SQLCIPHER")
    if env and os.path.exists(env):
        return env
    return shutil.which("sqlcipher")


def _backend() -> str:
    choice = os.environ.get("TGSESSIONCONV_SQLCIPHER_BACKEND", "").lower()
    if choice in ("lite", "binding", "cli"):
        return choice
    return "lite"  # the pure-Python path always works and needs no dependency


def available() -> bool:
    return True  # the pure-Python 'lite' backend is always available


def provider_name() -> str:
    b = _backend()
    if b == "binding" and _find_binding() is not None:
        return "python-binding"
    if b == "cli" and _find_cli() is not None:
        return "cli:" + _find_cli()
    return "pure-python (sqlcipher_lite)"


def _hexkey(key48: bytes) -> str:
    if len(key48) != 48:
        raise ValueError("SQLCipher key material must be 48 bytes (32 key + 16 salt)")
    return key48.hex()


def _cipher_pragmas(hexkey: str, plaintext_header: int):
    # Order matches Telegram-iOS: plaintext-header pragmas first, then the raw key.
    return [
        "PRAGMA cipher_default_plaintext_header_size = %d;" % plaintext_header,
        "PRAGMA cipher_plaintext_header_size = %d;" % plaintext_header,
        'PRAGMA key = "x\'%s\'";' % hexkey,
    ]


class SqlCipherDB:
    """Create/populate a SQLCipher database from a list of SQL statements.
    Blob parameters are Python ``bytes`` (rendered as ``x'..'`` literals for the
    CLI backend, bound directly otherwise)."""

    def __init__(self, path, key48, *, plaintext_header=DEFAULT_PLAINTEXT_HEADER,
                 compatibility=DEFAULT_COMPATIBILITY, page_size=DEFAULT_PAGE_SIZE):
        self.path = path
        self.key48 = bytes(key48)
        self.hexkey = _hexkey(key48)
        self.plaintext_header = plaintext_header
        self._statements = []  # list of (sql, params)

    def execute(self, sql, params=()):
        self._statements.append((sql, tuple(params)))

    def commit(self):
        backend = _backend()
        if backend == "binding":
            binding = _find_binding()
            if binding is not None:
                return self._commit_binding(binding)
        if backend == "cli":
            cli = _find_cli()
            if cli is not None:
                return self._commit_cli(cli)
        return self._commit_lite()

    # -- pure-python backend (default) --------------------------------------
    def _commit_lite(self):
        plain = sqlcipher_lite.build_plaintext_db(self._statements)
        enc = sqlcipher_lite.encrypt_db(plain, self.key48)
        with open(self.path, "wb") as f:
            f.write(enc)

    # -- binding backend ----------------------------------------------------
    def _commit_binding(self, binding):
        conn = binding.connect(self.path)
        try:
            cur = conn.cursor()
            for p in _cipher_pragmas(self.hexkey, self.plaintext_header):
                cur.execute(p)
            for sql, params in self._statements:
                cur.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    # -- CLI backend --------------------------------------------------------
    def _commit_cli(self, cli):
        script = ["PRAGMA busy_timeout=2000;"]
        script += _cipher_pragmas(self.hexkey, self.plaintext_header)
        for sql, params in self._statements:
            script.append(_inline(sql, params))
        proc = subprocess.run([cli, self.path], input=("\n".join(script) + "\n").encode(),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if proc.returncode != 0:
            raise RuntimeError("sqlcipher CLI failed: %s" % proc.stdout.decode("utf-8", "replace"))
        return proc.stdout.decode("utf-8", "replace")


def read_rows(path, key48, sql, *, plaintext_header=DEFAULT_PLAINTEXT_HEADER, **_):
    """Open an existing SQLCipher DB and return rows for ``sql``."""
    backend = _backend()
    if backend == "binding":
        binding = _find_binding()
        if binding is not None:
            conn = binding.connect(path)
            try:
                cur = conn.cursor()
                for p in _cipher_pragmas(_hexkey(key48), plaintext_header):
                    cur.execute(p)
                cur.execute(sql)
                return cur.fetchall()
            finally:
                conn.close()
    if backend == "cli":
        cli = _find_cli()
        if cli is not None:
            return _read_rows_cli(cli, path, _hexkey(key48), sql, plaintext_header)
    # pure-python
    with open(path, "rb") as f:
        enc = f.read()
    plain = sqlcipher_lite.decrypt_db(enc, bytes(key48))
    return sqlcipher_lite.read_plaintext_db(plain, sql)


# --------------------------------------------------------------------------
# CLI helpers
# --------------------------------------------------------------------------
_MARK = "@@TGSC_ROWS@@"


def _read_rows_cli(cli, path, hexkey, sql, plaintext_header):
    script = _cipher_pragmas(hexkey, plaintext_header)
    script += [".mode list", ".separator |",
               "SELECT '%s';" % _MARK,
               sql if sql.rstrip().endswith(";") else sql + ";",
               "SELECT '%s';" % _MARK]
    proc = subprocess.run([cli, path], input=("\n".join(script) + "\n").encode(),
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if proc.returncode != 0:
        raise RuntimeError("sqlcipher read failed: %s" % proc.stdout.decode("utf-8", "replace"))
    lines = proc.stdout.decode("utf-8", "replace").splitlines()
    try:
        start = lines.index(_MARK)
        end = lines.index(_MARK, start + 1)
    except ValueError:
        raise RuntimeError("sqlcipher read: marker not found in output")
    return [tuple(line.split("|")) for line in lines[start + 1:end] if line != ""]


def _inline(sql, params):
    if not params:
        return sql if sql.rstrip().endswith(";") else sql + ";"
    out = []
    it = iter(params)
    for ch in sql:
        out.append(_literal(next(it)) if ch == "?" else ch)
    s = "".join(out)
    return s if s.rstrip().endswith(";") else s + ";"


def _literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, (bytes, bytearray)):
        return "x'%s'" % bytes(value).hex()
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return "'%s'" % value.replace("'", "''")
    raise TypeError("cannot inline value of type %r" % type(value))
