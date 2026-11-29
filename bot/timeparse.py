"""Parse the casual Japanese datetimes people type into slash commands."""

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

_FULLWIDTH = str.maketrans(
    {
        "０": "0",
        "１": "1",
        "２": "2",
        "３": "3",
        "４": "4",
        "５": "5",
        "６": "6",
        "７": "7",
        "８": "8",
        "９": "9",
        "：": ":",
        "／": "/",
        "－": "-",
        "，": ",",
    }
)
_RELATIVE = re.compile(r"^(今日|明日|明後日|あさって)\s*(.+)$")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_DATE = re.compile(
    r"^(?:(\d{4})\s*[年/\-])?\s*(\d{1,2})\s*[月/\-]\s*(\d{1,2})\s*日?\s*(.+)$"
)
_CLOCK = re.compile(r"^(\d{1,2})(?::(\d{1,2})|時(?:(\d{1,2})分)?)$")
_WEEKDAYS = "月火水木金土日"


class TimeParseError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def format_local(value: datetime, tz: ZoneInfo) -> str:
    local = value.astimezone(tz)
    weekday = _WEEKDAYS[local.weekday()]
    return f"{local.year}/{local.month:02d}/{local.day:02d}（{weekday}）{local.hour:02d}:{local.minute:02d}"


def parse_when(text: str, *, now: datetime, tz: ZoneInfo) -> datetime:
    """Return an aware datetime in ``tz``. Rejects times that are not in the future."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=tz)
    else:
        now = now.astimezone(tz)
    raw = text.strip().translate(_FULLWIDTH)
    raw = re.sub(r"\s+", " ", raw)
    if not raw:
        raise TimeParseError("日時を入力してください。例: 明日 21:00")

    relative = _RELATIVE.match(raw)
    if relative:
        return _relative(relative.group(1), relative.group(2), now, tz)

    if _ISO_DATE.match(raw) and (":" in raw or "時" in raw):
        parsed = _from_iso(raw, tz)
        if parsed is not None:
            _ensure_future(parsed, now)
            return parsed

    dated = _DATE.match(raw)
    if dated:
        return _from_date_match(dated, now, tz)

    try:
        hour, minute = _clock(raw)
    except TimeParseError:
        hour = minute = None
    if hour is not None and minute is not None:
        candidate = _make(now.year, now.month, now.day, hour, minute, tz)
        if candidate <= now:
            candidate = candidate + timedelta(days=1)
        return candidate

    raise TimeParseError("日時を読めませんでした。例: 明日 21:00、12/1 20:30、2026-12-01 20:30")


def _relative(word: str, rest: str, now: datetime, tz: ZoneInfo) -> datetime:
    rest = rest.strip().removeprefix("の").strip()
    hour, minute = _clock(rest)
    day = now.date()
    if word == "明日":
        day = day + timedelta(days=1)
    elif word in ("明後日", "あさって"):
        day = day + timedelta(days=2)
    parsed = _make(day.year, day.month, day.day, hour, minute, tz)
    if word == "今日" and parsed <= now:
        raise TimeParseError("今日のその時刻はすでに過ぎています。")
    _ensure_future(parsed, now)
    return parsed


def _from_iso(raw: str, tz: ZoneInfo) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=tz)
    return parsed.astimezone(tz)


def _from_date_match(match: re.Match[str], now: datetime, tz: ZoneInfo) -> datetime:
    year_text, month_text, day_text, clock_text = match.groups()
    hour, minute = _clock(clock_text.strip())
    month = int(month_text)
    day = int(day_text)
    if year_text:
        parsed = _make(int(year_text), month, day, hour, minute, tz)
        _ensure_future(parsed, now)
        return parsed
    parsed = _make(now.year, month, day, hour, minute, tz)
    if parsed <= now:
        parsed = _make(now.year + 1, month, day, hour, minute, tz)
    _ensure_future(parsed, now)
    return parsed


def _clock(text: str) -> tuple[int, int]:
    match = _CLOCK.match(text.strip())
    if match is None:
        raise TimeParseError("時刻の形が正しくありません。例: 21:00、21時30分")
    hour = int(match.group(1))
    minute = int(match.group(2) or match.group(3) or 0)
    if hour > 23 or minute > 59:
        raise TimeParseError("時刻が正しくありません。")
    return hour, minute


def _make(year: int, month: int, day: int, hour: int, minute: int, tz: ZoneInfo) -> datetime:
    try:
        return datetime(year, month, day, hour, minute, tzinfo=tz)
    except ValueError as exc:
        raise TimeParseError("存在しない日付です。") from exc


def _ensure_future(value: datetime, now: datetime) -> None:
    if value <= now:
        raise TimeParseError("その日時はすでに過ぎています。未来の日時を指定してください。")
