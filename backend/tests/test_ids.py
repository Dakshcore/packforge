"""Ids and timestamps filled in by the application (app/db/ids.py)."""

import re
from datetime import UTC, datetime

from app.db.ids import cuid, utc_now_ms

# Prisma's cuid(): "c", then 24 lowercase base-36 characters.
CUID = re.compile(r"^c[0-9a-z]{24}$")


def test_cuid_has_prismas_format() -> None:
    for _ in range(1000):
        assert CUID.match(cuid())


def test_cuids_do_not_repeat() -> None:
    ids = [cuid() for _ in range(20_000)]
    assert len(set(ids)) == len(ids)


def test_later_cuids_sort_after_earlier_ones_across_milliseconds() -> None:
    first = cuid()
    start = datetime.now(UTC)
    while datetime.now(UTC) == start:
        pass  # wait for the clock to move
    later = cuid()
    assert later[1:9] >= first[1:9]  # the time part


def test_utc_now_ms_is_naive_utc_cut_to_milliseconds() -> None:
    now = utc_now_ms()
    assert now.tzinfo is None
    assert now.microsecond % 1000 == 0
    assert abs((datetime.now(UTC).replace(tzinfo=None) - now).total_seconds()) < 5
