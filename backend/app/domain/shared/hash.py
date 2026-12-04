"""The version hash (packages/shared/src/hash.ts).

Every DesignVersion row is keyed by `canonical_hash(document without versionHash)`,
so this must give exactly the TypeScript result. Two things make that work:
- It hashes `JSON.stringify` output, reproduced by `js_stringify`. Despite the
  name, nothing is sorted: the same document with its keys in another order
  gets a different hash. See PORTING_NOTES.md ("Prompt 3").
- FNV-1a runs over UTF-16 units (JavaScript's charCodeAt), not bytes: "é" is one
  unit, "😀" is two.
"""

from typing import Any

from app.domain.shared.js import js_stringify, utf16_units

_FNV_OFFSET_BASIS = 0x811C9DC5
# The TS code multiplies with shifts: h + (h<<1) + (h<<4) + (h<<7) + (h<<8) + (h<<24),
# which is h × 16777619 (the 32-bit FNV prime), kept to 32 bits by `>>> 0`.
_FNV_PRIME = 0x01000193


def fnv1a(text: str) -> str:
    """32-bit FNV-1a over the string's UTF-16 units, as 8 lowercase hex digits."""
    h = _FNV_OFFSET_BASIS
    for unit in utf16_units(text):
        h = ((h ^ unit) * _FNV_PRIME) & 0xFFFFFFFF
    return f"{h:08x}"


def canonical_hash(value: Any) -> str:
    """fnv1a(JSON.stringify(value)). `value` must be plain JSON data (see js_stringify)."""
    return fnv1a(js_stringify(value))
