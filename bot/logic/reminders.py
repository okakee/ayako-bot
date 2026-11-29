"""When a saved start time should ping people."""

from datetime import datetime, timedelta


def in_reminder_window(
    start: datetime,
    now: datetime,
    *,
    lead: timedelta,
    grace: timedelta,
    already_sent: bool,
) -> bool:
    if already_sent:
        return False
    if start.tzinfo is None or now.tzinfo is None:
        raise ValueError("timezone-aware datetimes required")
    return start - lead <= now <= start + grace


def decision_covers_reminder(start: datetime, now: datetime, *, lead: timedelta) -> bool:
    """A poll confirmed inside the lead window already notified people."""
    if start.tzinfo is None or now.tzinfo is None:
        raise ValueError("timezone-aware datetimes required")
    return now >= start - lead
