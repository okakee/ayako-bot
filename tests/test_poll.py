from datetime import datetime, timedelta, timezone

import pytest

from bot.logic.errors import ActionError
from bot.logic.poll import (
    CONFIRMED,
    confirm_poll,
    new_poll,
    parse_slot_list,
    poll_decision_text,
    poll_embed,
    poll_tally_message,
    toggle_vote,
)
from bot.text import discord_len

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def _poll():
    slots = parse_slot_list("明日 20:00, あさって 21:00, 12/3 19:00", now=NOW, tz=timezone.utc)
    return new_poll(
        guild_id=1,
        channel_id=2,
        host_id=10,
        title="打ち合わせ",
        slots=slots,
        create_event=True,
        now=NOW,
    )


def test_parse_slots_requires_two_and_accepts_japanese_commas():
    slots = parse_slot_list("明日 20:00、あさって 21時", now=NOW, tz=timezone.utc)
    assert [slot.label for slot in slots] == ["明日 20:00", "あさって 21時"]
    with pytest.raises(ActionError):
        parse_slot_list("明日 20:00", now=NOW, tz=timezone.utc)
    with pytest.raises(ActionError):
        parse_slot_list("昨日 20:00, 明日 21:00", now=NOW, tz=timezone.utc)


def test_toggle_and_tally():
    poll = _poll()
    assert toggle_vote(poll, 0, 11, "花") == "投票しました。"
    assert toggle_vote(poll, 1, 11, "花") == "投票しました。"
    assert toggle_vote(poll, 0, 11, "花") == "投票を取り消しました。"
    assert len(poll.votes_for(0)) == 0
    assert len(poll.votes_for(1)) == 1
    text = poll_tally_message(poll, timezone.utc)
    assert "打ち合わせ" in text
    assert "1人" in text


def test_confirm_permissions_and_decision_mentions_host():
    poll = _poll()
    toggle_vote(poll, 1, 11, "花")
    with pytest.raises(ActionError) as forbidden:
        confirm_poll(poll, user_id=11, is_manager=False, slot_index=1)
    assert forbidden.value.code == "forbidden"
    label = confirm_poll(poll, user_id=10, is_manager=False, slot_index=1)
    assert label == "あさって 21:00"
    assert poll.status == CONFIRMED
    with pytest.raises(ActionError) as closed:
        toggle_vote(poll, 1, 12, "次")
    assert closed.value.code == "closed"
    poll.message_id = 9
    text = poll_decision_text(poll, timezone.utc, extra="Discordのイベントも作りました。")
    assert "<@11>" in text
    assert "<@10>" in text
    assert "イベントも作りました" in text
    data = poll_embed(poll, timezone.utc)
    assert data["description"].startswith("確定:")
    assert all(1 <= discord_len(field["value"]) <= 1024 for field in data["fields"])
