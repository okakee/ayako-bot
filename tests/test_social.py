import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import discord

from bot.ai import explicit_draw_request
from bot.config import load_settings
from bot.context import build_api_messages
from bot.invite import ADD_REACTIONS, SEND_MESSAGES_IN_THREADS, USE_EXTERNAL_EMOJIS, USE_EXTERNAL_STICKERS
from bot.messaging import add_reaction
from bot.social import (
    channel_for_history,
    configure_intents,
    format_member_background,
    format_presence_background,
    intent_log_line,
    is_direct_question,
    privileged_intent_message,
    reaction_fallback,
    reaction_for,
    social_background,
    thread_background,
)


def _env(**overrides):
    env = {"DISCORD_TOKEN": "token", "XAI_API_KEY": "key", "ALLOWED_GUILD_IDS": "10"}
    env.update(overrides)
    return env


def _author():
    return SimpleNamespace(
        display_name="花",
        roles=[SimpleNamespace(name="@everyone"), SimpleNamespace(name="常連")],
        joined_at=datetime(2024, 4, 1, tzinfo=timezone.utc),
        activities=[
            SimpleNamespace(type=SimpleNamespace(name="playing"), name="Apex", state="", details="", title=""),
            SimpleNamespace(type=SimpleNamespace(name="custom"), name="Custom Status", state="おやすみ", details="", title=""),
        ],
    )


def _guild():
    return SimpleNamespace(
        emojis=[
            SimpleNamespace(name="wave", id=5, animated=False, available=True),
            SimpleNamespace(name="old", id=6, animated=False, available=False),
        ],
        stickers=[SimpleNamespace(name="ねこ")],
        members=[
            SimpleNamespace(
                display_name="太郎",
                activities=[SimpleNamespace(type=SimpleNamespace(name="playing"), name="Valorant", state="", details="", title="")],
            )
        ],
    )


def _thread():
    return SimpleNamespace(
        id=9,
        is_thread=True,
        name="相談",
        type_name="private",
        parent=SimpleNamespace(id=3, name="一般"),
    )


def test_privileged_intents_stay_off_until_requested():
    settings = load_settings(_env())
    intents = discord.Intents.default()
    configure_intents(intents, members=settings.discord_members_intent, presences=settings.discord_presence_intent)
    assert intents.message_content is True
    assert intents.members is False
    assert intents.presences is False
    assert "members=off" in intent_log_line(members=False, presences=False, reactions=True, custom_emoji=True)
    on = load_settings(_env(DISCORD_MEMBERS_INTENT="true", DISCORD_PRESENCE_INTENT="true"))
    configure_intents(intents, members=on.discord_members_intent, presences=on.discord_presence_intent)
    assert intents.members is True
    assert intents.presences is True
    refused = privileged_intent_message(members=True, presences=True)
    assert "Server Members Intent" in refused
    assert "Presence Intent" in refused
    assert "Message Content Intent" in refused
    plain = privileged_intent_message(members=False, presences=False)
    assert "Server Members Intent と Presence Intent は" in plain
    assert "DISCORD_MEMBERS_INTENT" in plain


def test_member_and_presence_context_is_only_the_speaker():
    text = social_background(
        members_enabled=True,
        presence_enabled=True,
        emoji_enabled=True,
        author=_author(),
        guild=_guild(),
        channel=_thread(),
        stickers=None,
    )
    assert "花さん" in text
    assert "常連" in text
    assert "読み上げない" in text
    assert "2024-04-01" in text
    assert "Apex をプレイ中" in text
    assert "おやすみ" in text
    assert "他の人の状態には触れない" in text
    assert "太郎" not in text
    assert "Valorant" not in text
    assert "<:wave:5>" in text
    assert "old" not in text
    assert "ねこ" in text
    assert "非公開スレッド" in text
    assert "一般" in text
    assert "親チャンネルには書かない" in text
    quiet = social_background(
        members_enabled=False,
        presence_enabled=False,
        emoji_enabled=False,
        author=_author(),
        guild=_guild(),
        channel=_thread(),
        stickers=[SimpleNamespace(name="ねこ")],
    )
    assert "常連" not in quiet
    assert "Apex" not in quiet
    assert "wave" not in quiet
    assert "スタンプ: ねこ" in quiet
    assert "スレッド" in quiet
    assert format_member_background(display_name="", roles=[], joined_on="") == ""
    assert format_presence_background([]) == ""
    parent = _thread().parent
    assert channel_for_history(_thread()) is not parent
    assert channel_for_history(_thread()).id == 9
    assert "スレッド「相談」" in thread_background(name="相談", parent_name="一般", private=False)


def test_social_context_does_not_turn_chat_into_a_draw_request():
    messages = build_api_messages(
        system_prompt="人格",
        history=[],
        channel_context="",
        author_name="花",
        user_text="すごいね",
        social_context=format_member_background(display_name="花", roles=["絵を描いて係"], joined_on=""),
    )
    assert "絵を描いて係" in messages[0]["content"]
    assert "絵を描いて" not in messages[-1]["content"]
    assert messages[-1]["content"].endswith("花: すごいね")
    assert not explicit_draw_request("すごいね")


def test_reactions_stay_conservative():
    thanks = reaction_for("ありがとう！")
    assert thanks is not None and thanks.only and thanks.emoji == "❤️"
    assert reaction_for("笑").emoji == "😂"
    assert reaction_for("いいね").only is True
    assert reaction_for("thanks") is not None and reaction_for("thanks").only
    assert reaction_for("ありがとう、これは何？") is None
    assert reaction_for("これは何") is None
    assert is_direct_question("いつ来る？")
    assert reaction_for("絵を描いて") is None
    assert reaction_for("今日の夜ご飯なにがいい？") is None
    praise = [reaction_for(text) for text in ("すごい", "かわいいね", "最高", "神", "好き")]
    alongside = [plan for plan in praise if plan is not None]
    assert alongside
    assert all(plan.only is False for plan in alongside)
    assert any(plan is None for plan in praise)
    assert reaction_fallback("❤️") == "どういたしまして。"
    assert reaction_fallback("😂") == "ふふ。"
    assert ADD_REACTIONS == 1 << 6
    assert USE_EXTERNAL_EMOJIS == 1 << 18
    assert USE_EXTERNAL_STICKERS == 1 << 37
    assert SEND_MESSAGES_IN_THREADS == 1 << 38


def test_missing_reaction_permission_falls_back():
    async def scenario():
        class Okay:
            def __init__(self):
                self.emoji = None

            async def add_reaction(self, emoji):
                self.emoji = emoji

        class Denied:
            async def add_reaction(self, emoji):
                raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "missing")

        okay = Okay()
        assert await add_reaction(okay, "👍") is True
        assert okay.emoji == "👍"
        assert await add_reaction(Denied(), "👍") is False

    asyncio.run(scenario())
