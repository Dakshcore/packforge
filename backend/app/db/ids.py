"""Values the application fills in itself, as Prisma's client does for the TS API.

- `cuid()`: ids. The `id` columns have no database default; Prisma generates a
  cuid (version 1) in the application, so the Python models must too.
- `utc_now_ms()`: timestamps. The columns are TIMESTAMP(3) *without* a time
  zone, and Prisma reads and writes them as UTC. Their database default,
  CURRENT_TIMESTAMP, uses the database session's time zone instead (a Postgres
  set to Asia/Kolkata would store Indian time), so the models always fill
  timestamps from Python, in UTC.
"""

import itertools
import os
import secrets
import socket
import time
from datetime import UTC, datetime

_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"
_BLOCK = 36**4


def _base36(number: int) -> str:
    digits = ""
    while True:
        number, digit = divmod(number, 36)
        digits = _ALPHABET[digit] + digits
        if number == 0:
            return digits


def _pad(text: str, width: int) -> str:
    """Keep the last `width` characters, left-padding with zeros."""
    return text.rjust(width, "0")[-width:]


# A per-process tag: two characters from the process id, two from the host name.
_FINGERPRINT = _pad(_base36(os.getpid()), 2) + _pad(
    _base36(sum(map(ord, socket.gethostname())) + len(socket.gethostname()) + 36), 2
)
_counter = itertools.count(secrets.randbelow(_BLOCK))


def cuid() -> str:
    """A collision-resistant id in the same format as Prisma's cuid(): 25 characters.

    "c" + time in milliseconds (8) + counter (4) + process tag (4) + random (8),
    all lowercase base 36, e.g. "cmi8k2w3e0000ab12x9y8z7wq". Ids made later sort
    after earlier ones, roughly.
    """
    timestamp = _base36(int(time.time() * 1000))
    count = _pad(_base36(next(_counter) % _BLOCK), 4)
    random_part = _pad(_base36(secrets.randbelow(_BLOCK)), 4) + _pad(_base36(secrets.randbelow(_BLOCK)), 4)
    return "c" + timestamp + count + _FINGERPRINT + random_part


def utc_now_ms() -> datetime:
    """Now, in UTC, without a time zone, cut to milliseconds (what TIMESTAMP(3) stores)."""
    now = datetime.now(UTC).replace(tzinfo=None)
    return now.replace(microsecond=now.microsecond // 1000 * 1000)
