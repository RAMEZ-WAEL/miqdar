"""Deterministic serialisation and digests for payloads and issued snapshots."""
from __future__ import annotations

from decimal import Decimal
import hashlib
import json


def _plain(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, float):
        raise TypeError("floats are not canonical, pass Decimal or str")
    if hasattr(value, "isoformat"):
        return value.isoformat()
    raise TypeError(f"cannot serialise {type(value).__name__}")


def dumps(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False, default=_plain)


def _no_floats(value):
    if isinstance(value, float):
        raise TypeError("floats are not canonical, pass Decimal or str")
    if isinstance(value, dict):
        for item in value.values():
            _no_floats(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _no_floats(item)


def digest(payload):
    _no_floats(payload)
    return hashlib.sha256(dumps(payload).encode("utf-8")).hexdigest()


def digest_bytes(content):
    return hashlib.sha256(content).hexdigest()
