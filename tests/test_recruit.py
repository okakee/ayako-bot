from datetime import datetime, timedelta, timezone

import pytest

from bot.logic.errors import ActionError
from bot.logic.recruit import (
    CLOSED,
    OPEN,
    close_recruitment,
    join_recruitment,
    leave_recruitment,
    new_recruitment,
    recruitment_embed,
    recruitment_reminder_text,
    status_label,
)
from bot.text import discord_len

TZ_NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def _recruit(**overrides):
    values = dict(
        guild_id=1,
        channel_id=2,
        host_id=10,
        host_name="主催者",
        game="勉強会",
        needed=3,
        start_at=TZ_NOW + timedelta(hours=2),
        notes="ノート持参",
        now=TZ_NOW,
    )
    values.update(overrides)
    return new_recruitment(**values)


def test_host_is_counted_and_last_join_closes():
    rec = _recruit(needed=2)
    assert rec.status == OPEN
    assert rec.participants[0].user_id == 10
    notice = join_recruitment(rec, 11, "花")
    assert "締め切り" in notice
    assert rec.status == CLOSED
    assert status_label(rec) == "締め切り（満員）"
    with pytest.raises(ActionError) as caught:
        join_recruitment(rec, 12, "次")
    assert caught.value.code == "closed"


def test_duplicate_join_and_leave():
    rec = _recruit()
    join_recruitment(rec, 11, "花")
    with pytest.raises(ActionError) as caught:
        join_recruitment(rec, 11, "花")
    assert caught.value.code == "duplicate"
    assert leave_recruitment(rec, 11) == "参加を取り消しました。"
    with pytest.raises(ActionError) as missing:
        leave_recruitment(rec, 11)
    assert missing.value.code == "missing"


def test_only_host_or_manager_can_close():
    rec = _recruit()
    with pytest.raises(ActionError) as caught:
        close_recruitment(rec, user_id=99, is_manager=False)
    assert caught.value.code == "forbidden"
    assert rec.status == OPEN
    assert "締め切り" in close_recruitment(rec, user_id=99, is_manager=True)
    assert rec.status == CLOSED
    with pytest.raises(ActionError):
        leave_recruitment(rec, 10)


def test_validation():
    with pytest.raises(ActionError):
        _recruit(needed=1)
    with pytest.raises(ActionError):
        _recruit(game="  ")
    with pytest.raises(ActionError):
        _recruit(start_at=TZ_NOW - timedelta(minutes=1))


def test_embed_and_reminder_stay_within_discord_limits():
    rec = _recruit(needed=30)
    for index in range(29):
        join_recruitment(rec, 100 + index, "名前" * 20)
    data = recruitment_embed(rec, timezone.utc)
    assert discord_len(data["title"]) <= 256
    for field in data["fields"]:
        assert 1 <= discord_len(field["name"]) <= 256
        assert 1 <= discord_len(field["value"]) <= 1024
    assert "（主催）" in data["fields"][-1]["value"]
    rec.message_id = 50
    text = recruitment_reminder_text(rec, timezone.utc)
    assert "勉強会" in text
    assert "<@10>" in text
    assert "/channels/1/2/50" in text
