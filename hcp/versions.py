"""Version numbers and version ranges.

Package and module versions are strict ``MAJOR.MINOR.PATCH`` integers.
Protocol versions are ``MAJOR.MINOR``.

A range is a space-separated list of comparators that must all hold::

    ">=1.0.0 <2.0.0"   "1.2.3"   "=1.2.3"   "*"

Anything that does not parse is an error: callers treat errors as
incompatible (fail-closed).
"""

from __future__ import annotations

import re

_SEMVER = re.compile(r"^(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})$")
_PROTO = re.compile(r"^(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})$")
_COMPARATOR = re.compile(r"^(>=|<=|>|<|=)?(.+)$")


class VersionError(ValueError):
    pass


def parse_version(text: str) -> tuple[int, int, int]:
    if not isinstance(text, str):
        raise VersionError(f"version must be a string: {text!r}")
    m = _SEMVER.match(text.strip())
    if not m:
        raise VersionError(f"invalid version (expected MAJOR.MINOR.PATCH): {text!r}")
    return tuple(int(g) for g in m.groups())  # type: ignore[return-value]


def is_version(text: str) -> bool:
    try:
        parse_version(text)
        return True
    except VersionError:
        return False


def parse_protocol(text: str) -> tuple[int, int]:
    if not isinstance(text, str):
        raise VersionError(f"protocol version must be a string: {text!r}")
    m = _PROTO.match(text.strip())
    if not m:
        raise VersionError(f"invalid protocol version (expected MAJOR.MINOR): {text!r}")
    return int(m.group(1)), int(m.group(2))


def parse_range(text: str) -> list[tuple[str, tuple[int, int, int]]]:
    if not isinstance(text, str) or not text.strip():
        raise VersionError(f"invalid version range: {text!r}")
    text = text.strip()
    if text == "*":
        return []
    out = []
    for part in text.split():
        m = _COMPARATOR.match(part)
        if not m:
            raise VersionError(f"invalid comparator {part!r} in range {text!r}")
        op = m.group(1) or "="
        out.append((op, parse_version(m.group(2))))
    return out


def satisfies(version: str, range_text: str) -> bool:
    """True when ``version`` is inside ``range_text``. Raises on bad input."""
    v = parse_version(version)
    for op, bound in parse_range(range_text):
        if op == "=" and not v == bound:
            return False
        if op == ">=" and not v >= bound:
            return False
        if op == ">" and not v > bound:
            return False
        if op == "<=" and not v <= bound:
            return False
        if op == "<" and not v < bound:
            return False
    return True


def is_range(text: str) -> bool:
    try:
        parse_range(text)
        return True
    except VersionError:
        return False


def compare(a: str, b: str) -> int:
    va, vb = parse_version(a), parse_version(b)
    return (va > vb) - (va < vb)
