"""A minimal, dependency-free ``NSKeyedArchiver`` (binary plist) writer.

Telegram-iOS stores its MTProto auth info as the value produced by
``NSKeyedArchiver.archivedData(withRootObject:requiringSecureCoding:false)``
(TelegramCore ``Network.swift`` ``Keychain.setObject``). To build that value off
a Mac we need to emit Apple's keyed-archive container format.

The encoding rules were confirmed empirically against Foundation
(``NSKeyedArchiver`` on macOS, inspected with ``plutil``):

* the archive is a binary plist ``{$version, $archiver, $top, $objects}``;
* ``$objects[0]`` is the literal string ``"$null"``; every other value is an
  object referenced elsewhere by a ``CF$UID``;
* inside a **collection** (NSArray/NSDictionary) every member — including
  numbers — is a ``CF$UID`` reference to a bare plist scalar in ``$objects``;
* inside a **custom NSCoding object**, scalars written with
  ``encodeInt32/encodeInt64/encodeBool/encodeDouble`` are stored *inline* in the
  object's dict (e.g. ``"authKeyId" => 1234...``), while ``encodeObject:`` values
  (data, strings, arrays, dicts) are ``CF$UID`` references;
* ``NSString`` is a bare plist string, ``NSData`` a bare plist ``data``;
* a ``$class`` descriptor is ``{$classname, $classes}``.

Both encodings were confirmed against Foundation's ``NSKeyedArchiver`` output.

We only need a valid, *decodable* archive (not byte-identical to Apple's), so
classes and equal scalars are deduplicated but object ordering is our own.
"""

from __future__ import annotations

import plistlib
from dataclasses import dataclass, field
from plistlib import UID
from typing import Dict, List, Tuple


@dataclass
class NSData:
    value: bytes


@dataclass
class NSArray:
    elements: list
    classname: str = "NSArray"
    classes: Tuple[str, ...] = ("NSArray", "NSObject")


@dataclass
class NSDictionary:
    items: List[Tuple[object, object]]  # list of (key, value) nodes
    classname: str = "NSDictionary"
    classes: Tuple[str, ...] = ("NSDictionary", "NSObject")


@dataclass
class NSObject:
    classname: str
    classes: Tuple[str, ...]
    fields: Dict[str, object] = field(default_factory=dict)


class _Archiver:
    def __init__(self):
        self.objects: list = ["$null"]
        self._strings: Dict[str, UID] = {}
        self._ints: Dict[int, UID] = {}
        self._classes: Dict[str, UID] = {}

    def _append(self, obj) -> UID:
        uid = UID(len(self.objects))
        self.objects.append(obj)
        return uid

    def _reserve(self) -> int:
        idx = len(self.objects)
        self.objects.append(None)
        return idx

    def _class(self, name: str, classes: Tuple[str, ...]) -> UID:
        if name in self._classes:
            return self._classes[name]
        uid = self._append({"$classname": name, "$classes": list(classes)})
        self._classes[name] = uid
        return uid

    def encode(self, node) -> UID:
        if isinstance(node, str):
            if node not in self._strings:
                self._strings[node] = self._append(node)
            return self._strings[node]
        if isinstance(node, bool):  # before int (bool is an int subclass)
            return self._append(node)
        if isinstance(node, int):
            if node not in self._ints:
                self._ints[node] = self._append(node)
            return self._ints[node]
        if isinstance(node, NSData):
            return self._append(node.value)
        if isinstance(node, (bytes, bytearray)):
            return self._append(bytes(node))
        if isinstance(node, NSArray):
            idx = self._reserve()
            cls = self._class(node.classname, node.classes)
            objs = [self.encode(e) for e in node.elements]
            self.objects[idx] = {"$class": cls, "NS.objects": objs}
            return UID(idx)
        if isinstance(node, NSDictionary):
            idx = self._reserve()
            cls = self._class(node.classname, node.classes)
            keys = [self.encode(k) for k, _ in node.items]
            vals = [self.encode(v) for _, v in node.items]
            self.objects[idx] = {"$class": cls, "NS.keys": keys, "NS.objects": vals}
            return UID(idx)
        if isinstance(node, NSObject):
            idx = self._reserve()
            cls = self._class(node.classname, node.classes)
            encoded = {"$class": cls}
            for key, value in node.fields.items():
                # encodeInt*/encodeBool/encodeDouble store the scalar INLINE;
                # encodeObject: (data/string/array/dict/object) stores a CF$UID.
                if isinstance(value, (bool, int, float)):
                    encoded[key] = value
                else:
                    encoded[key] = self.encode(value)
            self.objects[idx] = encoded
            return UID(idx)
        raise TypeError("cannot archive node of type %r" % type(node))


def archive(root) -> bytes:
    arc = _Archiver()
    root_uid = arc.encode(root)
    plist = {
        "$version": 100000,
        "$archiver": "NSKeyedArchiver",
        "$top": {"root": root_uid},
        "$objects": arc.objects,
    }
    return plistlib.dumps(plist, fmt=plistlib.FMT_BINARY)
