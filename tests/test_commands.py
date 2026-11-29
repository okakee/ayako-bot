import asyncio
from datetime import datetime, timedelta, timezone

from bot.app import build_bot
from bot.cogs.chat import ChatCog
from bot.cogs.recruit import RecruitCog, RecruitView
from bot.cogs.schedule import PollView, ScheduleCog
from bot.config import load_settings
from bot.db import AsyncDatabase, Database
from bot.logic.poll import new_poll, parse_slot_list
from bot.logic.recruit import new_recruitment
from bot.ratelimit import SlidingWindowLimiter


def _command_names(cog_cls) -> set[str]:
    return {command.name for command in cog_cls.__cog_app_commands__}


def test_slash_command_names_are_japanese_where_it_matters():
    assert _command_names(ChatCog) == {"ask", "chat", "reset", "ヘルプ", "画像"}
    assert _command_names(RecruitCog) == {"募集"}
    assert _command_names(ScheduleCog) == {"日程調整", "日程集計", "日程確定"}
    ask = next(command for command in ChatCog.__cog_app_commands__ if command.name == "ask")
    assert any(parameter.name == "質問" for parameter in ask.parameters)


def test_persistent_button_ids():
    view = RecruitView(12)
    assert sorted(child.custom_id for child in view.children) == [
        "recruit:close:12",
        "recruit:join:12",
        "recruit:leave:12",
    ]
    poll_view = PollView(4, [(0, "明日 20:00"), (1, "あさって 21:00")])
    ids = sorted(child.custom_id for child in poll_view.children)
    assert "poll:vote:4:0" in ids
    assert "poll:tally:4" in ids
    assert "poll:confirm:4" in ids


def test_setup_loads_enabled_modules_and_restores_views(tmp_path):
    now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    settings = load_settings(
        {
            "DISCORD_TOKEN": "token",
            "XAI_API_KEY": "key",
            "ALLOWED_GUILD_IDS": "1",
            "ENABLE_RECRUIT": "true",
            "ENABLE_SCHEDULE": "true",
            "DB_PATH": str(tmp_path / "bot.db"),
        }
    )
    db = Database(settings.db_path)
    rec = db.create_recruitment(
        new_recruitment(
            guild_id=1,
            channel_id=2,
            host_id=3,
            host_name="主催",
            game="雑談",
            needed=2,
            start_at=now + timedelta(hours=2),
            now=now,
        )
    )
    slots = parse_slot_list("明日 20:00, あさって 21:00", now=now, tz=timezone.utc)
    poll = db.create_poll(
        new_poll(
            guild_id=1,
            channel_id=2,
            host_id=3,
            title="会議",
            slots=slots,
            create_event=False,
            now=now,
        )
    )
    limiter = SlidingWindowLimiter(user_limit=2, user_window=60, channel_limit=5, channel_window=60)
    bot = build_bot(settings, AsyncDatabase(db), ai=None, limiter=limiter)
    asyncio.run(bot.setup_hook())
    assert bot.get_cog("ChatCog") is not None
    assert bot.get_cog("RecruitCog") is not None
    assert bot.get_cog("ScheduleCog") is not None
    restored = {getattr(view, "recruit_id", None) for view in bot.persistent_views}
    restored.update(getattr(view, "poll_id", None) for view in bot.persistent_views)
    assert rec.id in restored
    assert poll.id in restored
    db.close()
