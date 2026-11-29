from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from bot.clock import dump_dt, load_dt
from bot.timeparse import TimeParseError, format_local, parse_when

TZ = ZoneInfo("Asia/Tokyo")
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=TZ)


def _parse(text: str, now: datetime = NOW) -> datetime:
    return parse_when(text, now=now, tz=TZ)


def test_relative_and_clock_times():
    assert _parse("21:00") == datetime(2026, 11, 29, 21, 0, tzinfo=TZ)
    assert _parse("11:00") == datetime(2026, 11, 30, 11, 0, tzinfo=TZ)
    assert _parse("明日 21:00") == datetime(2026, 11, 30, 21, 0, tzinfo=TZ)
    assert _parse("明日の21時30分") == datetime(2026, 11, 30, 21, 30, tzinfo=TZ)
    assert _parse("あさって 9:00") == datetime(2026, 12, 1, 9, 0, tzinfo=TZ)
    assert _parse("今日 21時") == datetime(2026, 11, 29, 21, 0, tzinfo=TZ)


def test_fullwidth_digits_and_space():
    assert _parse("明日　２１：００") == datetime(2026, 11, 30, 21, 0, tzinfo=TZ)


def test_calendar_dates_and_year_rollover():
    assert _parse("2026-12-01 20:30") == datetime(2026, 12, 1, 20, 30, tzinfo=TZ)
    assert _parse("2026/12/01 20:30") == datetime(2026, 12, 1, 20, 30, tzinfo=TZ)
    assert _parse("12/1 20:30") == datetime(2026, 12, 1, 20, 30, tzinfo=TZ)
    assert _parse("12月1日20時30分") == datetime(2026, 12, 1, 20, 30, tzinfo=TZ)
    new_year = datetime(2026, 12, 31, 15, 0, tzinfo=TZ)
    assert _parse("1/2 10:00", now=new_year) == datetime(2027, 1, 2, 10, 0, tzinfo=TZ)


def test_iso_offset_is_the_same_instant_in_tokyo():
    parsed = _parse("2026-12-01T00:00:00+00:00")
    assert parsed == datetime(2026, 12, 1, 9, 0, tzinfo=TZ)
    assert format_local(parsed, TZ) == "2026/12/01（火）09:00"


def test_past_times_are_rejected():
    with pytest.raises(TimeParseError, match="過ぎ"):
        _parse("今日 8:00")
    with pytest.raises(TimeParseError, match="過ぎ"):
        _parse("2020-01-01 10:00")
    with pytest.raises(TimeParseError):
        _parse("昨日 21:00")
    with pytest.raises(TimeParseError):
        _parse("")
    with pytest.raises(TimeParseError):
        _parse("2/31 10:00")


def test_clock_roundtrip_is_utc():
    parsed = _parse("明日 21:00")
    restored = load_dt(dump_dt(parsed))
    assert restored == parsed
    assert dump_dt(parsed).endswith("Z")
