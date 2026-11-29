from datetime import datetime, timedelta, timezone

import pytest

from bot.db import KEEP_TURNS, Database
from bot.logic.errors import ActionError
from bot.logic.poll import confirm_poll, new_poll, parse_slot_list, toggle_vote
from bot.logic.recruit import join_recruitment, new_recruitment

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def _recruit(start: datetime):
    return new_recruitment(
        guild_id=1,
        channel_id=2,
        host_id=10,
        host_name="主催",
        game="雑談",
        needed=3,
        start_at=start,
        now=start - timedelta(hours=1),
    )


def test_memory_is_per_user_and_survives_reopen(tmp_path):
    path = tmp_path / "bot.db"
    db = Database(str(path))
    db.add_exchange(5, 1, "花", "質問", "答え")
    db.add_exchange(5, 2, "太郎", "別", "別の答え")
    assert db.clear_user(5, 1) == 2
    assert db.get_turns(5, 1, limit=10) == []
    assert len(db.get_turns(5, 2, limit=10)) == 2
    db.close()

    again = Database(str(path))
    turns = again.get_turns(5, 2, limit=10)
    assert [turn.content for turn in turns] == ["別", "別の答え"]
    assert again.clear_channel(5) == 2
    again.close()


def test_exchange_prune_keeps_the_newest_rows():
    db = Database(":memory:")
    for index in range(KEEP_TURNS):
        db.add_exchange(1, 1, "花", f"user-{index}", f"bot-{index}")
    turns = db.get_turns(1, 1, limit=500)
    assert len(turns) == KEEP_TURNS
    assert turns[-1].content == f"bot-{KEEP_TURNS - 1}"
    db.close()


def test_recruitment_roundtrip_and_due_query():
    db = Database(":memory:")
    soon = _recruit(NOW + timedelta(minutes=5))
    later = _recruit(NOW + timedelta(hours=3))
    soon = db.create_recruitment(soon)
    later = db.create_recruitment(later)
    due = db.list_due_recruitments(NOW, timedelta(minutes=10), timedelta(minutes=30))
    assert [item.id for item in due] == [soon.id]
    updated, notice = db.mutate_recruitment(soon.id, lambda rec: join_recruitment(rec, 11, "花"))
    assert notice == "参加しました。"
    assert [person.user_id for person in db.get_recruitment(soon.id).participants] == [10, 11]
    with pytest.raises(ActionError):
        db.mutate_recruitment(soon.id, lambda rec: join_recruitment(rec, 11, "花"))
    assert len(db.get_recruitment(soon.id).participants) == 2
    db.mark_recruitment_reminded(soon.id)
    assert db.list_due_recruitments(NOW, timedelta(minutes=10), timedelta(minutes=30)) == []
    assert updated.id == soon.id
    assert [item.id for item in db.list_open_recruitments()] == [soon.id, later.id]
    db.close()


def test_poll_confirm_is_what_the_reminder_query_sees():
    db = Database(":memory:")
    slots = parse_slot_list("明日 20:00, あさって 21:00", now=NOW, tz=timezone.utc)
    poll = new_poll(
        guild_id=1,
        channel_id=8,
        host_id=10,
        title="会議",
        slots=slots,
        create_event=False,
        now=NOW,
    )
    poll = db.create_poll(poll)
    db.mutate_poll(poll.id, lambda item: toggle_vote(item, 0, 11, "花"))
    assert db.latest_open_poll(1, 8).id == poll.id
    db.mutate_poll(poll.id, lambda item: confirm_poll(item, user_id=10, is_manager=False, slot_index=0))
    confirmed = db.get_poll(poll.id)
    assert confirmed.status == "confirmed"
    assert confirmed.votes_for(0)[0].display_name == "花"
    start = confirmed.slots[0].start_at
    due = db.list_due_polls(start - timedelta(minutes=5), timedelta(minutes=10), timedelta(minutes=30))
    assert [item.id for item in due] == [poll.id]
    db.mark_poll_reminded(poll.id)
    assert db.list_due_polls(start - timedelta(minutes=5), timedelta(minutes=10), timedelta(minutes=30)) == []
    assert db.list_open_polls() == []
    db.close()
