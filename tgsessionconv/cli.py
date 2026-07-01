"""Command-line interface for the session converter.

Examples
--------
Inspect a Pyrogram session::

    python -m tgsessionconv inspect my_account.session

Convert a Pyrogram session file to a tdata folder::

    python -m tgsessionconv to-tdata my_account.session -o ./out

Convert a string session, protecting tdata with a local passcode::

    python -m tgsessionconv to-tdata "BQ...string..." -o ./out --passcode 1234

Verify a tdata folder round-trips back to the same auth key::

    python -m tgsessionconv verify-tdata ./out/tdata
"""

from __future__ import annotations

import argparse
import sys

from . import pyrogram_session
from .model import TelegramSession
from .tdata import DEFAULT_APP_VERSION, read_tdata, write_tdata


def _load_source(source: str) -> TelegramSession:
    # Accept ANY supported input (pyrogram/telethon/tdata/ios/string), autodetected.
    from . import formats
    return formats.read_auto(source)


def cmd_inspect(args) -> int:
    session = _load_source(args.source)
    print(session.summary())
    addr, port = session.server_address()
    print("server: %s:%d  (%s)" % (addr, port, "test" if session.test_mode else "production"))
    return 0


def cmd_to_tdata(args) -> int:
    session = _load_source(args.source)
    print("[*] loaded session: %s" % session.summary())
    manifest = write_tdata(
        session,
        args.output,
        passcode=(args.passcode or "").encode("utf-8"),
        version=args.app_version,
    )
    print("[+] wrote tdata to: %s" % manifest["tdata_dir"])
    print("    key file : %s" % manifest["key_file"])
    print("    mtp file : %s" % manifest["mtp_file"])
    print("    map file : %s" % manifest["map_file"])
    print("    account  : %s  (app version %d, passcode=%s)" % (
        manifest["account_name"], manifest["app_version"], manifest["has_passcode"]))
    if args.verify:
        back = read_tdata(manifest["tdata_dir"], passcode=(args.passcode or "").encode("utf-8"))
        ok = back.auth_key == session.auth_key and back.dc_id == session.dc_id
        print("[%s] verify: re-read auth_key %s" % ("+" if ok else "!", "matches" if ok else "MISMATCH"))
        if not ok:
            return 2
    print("\nNext: copy the whole 'tdata' folder into your Telegram Desktop "
          "working directory (replace the existing one) and start Telegram Desktop.")
    return 0


def cmd_verify_tdata(args) -> int:
    session = read_tdata(args.tdata, passcode=(args.passcode or "").encode("utf-8"))
    print("[+] tdata decrypted OK: %s" % session.summary())
    return 0


def cmd_convert(args) -> int:
    from . import formats
    res = formats.convert(
        args.input,
        args.output,
        from_fmt=args.from_fmt,
        to_fmt=args.to_fmt,
        passcode=(args.passcode or "").encode("utf-8"),
        out_passcode=(args.out_passcode or "").encode("utf-8"),
        api_id=args.api_id,
        user_id=args.user_id,
    )
    print("[*] %s -> %s" % (res["from"], res["to"]))
    print("    %s" % res["session"].summary())
    if "string" in res:
        print("    %s" % res["string"])
    print("[+] wrote %s" % res.get("path", res.get("tdata_dir", args.output)))
    return 0


def cmd_list_formats(args) -> int:
    from . import formats
    for f in formats.ALL_FORMATS:
        print(f)
    return 0


def cmd_to_ios(args) -> int:
    from . import ios_postbox
    session = _load_source(args.source)
    print("[*] loaded session: %s" % session.summary())
    if args.partial:
        from .telegram_ios import export_ios_partial
        res = export_ios_partial(session, args.output)
        print("[+] wrote partial Telegram-iOS artifacts to: %s" % args.output)
        for name, path in res["paths"].items():
            print("    %-20s %s" % (name, path))
        return 0
    manifest = ios_postbox.write_ios(session, args.output,
                                     encrypt_postbox=getattr(args, "encrypt_postbox", False),
                                     template=getattr(args, "template", None))
    if manifest.get("mode") == "graft":
        print("[+] grafted auth onto template structure: %s" % manifest["root"])
        print("    account dir  : %s" % manifest["account_dir"])
        print("    template     : %s" % manifest["template"])
        print("\nCopy the whole folder into the app group container as 'telegram-data'.")
        return 0
    print("[+] wrote full Telegram-iOS account container to: %s" % manifest["root"])
    print("    account dir   : %s" % manifest["account_dir"])
    print("    postbox db    : %s" % manifest["db_sqlite"])
    print("    .tempkey      : %s" % manifest["tempkey"])
    print("    atomic-state  : %s" % manifest["atomic_state"])
    print("    sqlcipher     : %s" % manifest["sqlcipher_provider"])
    print("\nCopy the whole folder into the app group container as 'telegram-data' "
          "(e.g. <container>/telegram-data). Note: end-to-end import must be "
          "validated on a device — see the README.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="tgsessionconv",
        description="Convert Pyrogram/Kurigram sessions to Telegram Desktop tdata.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    pi = sub.add_parser("inspect", help="print the fields of a session")
    pi.add_argument("source", help="path to a .session file or a string session")
    pi.set_defaults(func=cmd_inspect)

    pt = sub.add_parser("to-tdata", help="convert a session to a tdata folder")
    pt.add_argument("source", help="path to a .session file or a string session")
    pt.add_argument("-o", "--output", default="./out", help="output directory (a 'tdata' folder is created inside)")
    pt.add_argument("--passcode", default="", help="local passcode to protect the tdata (optional)")
    pt.add_argument("--app-version", type=int, default=DEFAULT_APP_VERSION,
                    help="tdesktop AppVersion to stamp (default %(default)s)")
    pt.add_argument("--no-verify", dest="verify", action="store_false", help="skip the read-back verification")
    pt.set_defaults(func=cmd_to_tdata, verify=True)

    pv = sub.add_parser("verify-tdata", help="decrypt a tdata folder and print its session")
    pv.add_argument("tdata", help="path to a tdata folder")
    pv.add_argument("--passcode", default="", help="local passcode if the tdata is protected")
    pv.set_defaults(func=cmd_verify_tdata)

    pio = sub.add_parser("to-ios", help="build a Telegram-iOS account container (needs SQLCipher)")
    pio.add_argument("source", help="path to a .session file or a string session")
    pio.add_argument("-o", "--output", default="./out-ios", help="output directory (the 'telegram-data' root)")
    pio.add_argument("--partial", action="store_true",
                     help="emit only the device-independent artifacts (no SQLCipher DB)")
    pio.add_argument("--encrypt-postbox", action="store_true",
                     help="SQLCipher-encrypt the postbox with the generated .tempkey "
                          "(default: plaintext, as real devices use)")
    pio.add_argument("--template", default=None,
                     help="graft the auth onto a known-good telegram-data folder "
                          "(most reliable for on-device import)")
    pio.set_defaults(func=cmd_to_ios)

    pc = sub.add_parser("convert", help="convert any session to any format (auto-detects input)")
    pc.add_argument("input", help="input session (file, folder, or string)")
    pc.add_argument("output", help="output path/folder")
    pc.add_argument("--from", dest="from_fmt", default="auto",
                    help="input format (default: auto-detect)")
    pc.add_argument("--to", dest="to_fmt", required=True,
                    help="output format: " + ", ".join(__import__("tgsessionconv.formats", fromlist=["ALL_FORMATS"]).ALL_FORMATS))
    pc.add_argument("--passcode", default="", help="passcode for the INPUT (tdata)")
    pc.add_argument("--out-passcode", default="", help="passcode for the OUTPUT (tdata)")
    pc.add_argument("--api-id", type=int, default=None, help="api_id to embed (pyrogram outputs)")
    pc.add_argument("--user-id", type=int, default=None, help="override/supply the user id")
    pc.set_defaults(func=cmd_convert)

    sub.add_parser("formats", help="list supported format ids").set_defaults(func=cmd_list_formats)

    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:  # surface a clean error, not a traceback
        print("error: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
