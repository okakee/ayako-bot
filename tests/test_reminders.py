from datetime import datetime, timedelta, timezone

from bot.logic.reminders import decision_covers_reminder, in_reminder_window

START = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
LEAD = timedelta(minutes=10)
GRACE = timedelta(minutes=30)


def test_window_edges():
    assert not in_reminder_window(START, START - timedelta(minutes=11), lead=LEAD, grace=GRACE, already_sent=False)
    assert in_reminder_window(START, START - timedelta(minutes=10), lead=LEAD, grace=GRACE, already_sent=False)
    assert in_reminder_window(START, START + timedelta(minutes=30), lead=LEAD, grace=GRACE, already_sent=False)
    assert not in_reminder_window(START, START + timedelta(minutes=31), lead=LEAD, grace=GRACE, already_sent=False)
    assert not in_reminder_window(START, START - timedelta(minutes=5), lead=LEAD, grace=GRACE, already_sent=True)


def test_decision_covers_the_lead_window():
    assert decision_covers_reminder(START, START - timedelta(minutes=10), lead=LEAD)
    assert not decision_covers_reminder(START, START - timedelta(minutes=11), lead=LEAD)
    assert decision_covers_reminder(START, START + timedelta(minutes=5), lead=LEAD)
