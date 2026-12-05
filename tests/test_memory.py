import asyncio

from bot.ai import explicit_draw_request
from bot.config import load_settings
from bot.context import build_api_messages
from bot.db import Database
from bot.memory import (
    MemoryFact,
    MemoryPlan,
    cap_memory_facts,
    extraction_prompt,
    forget_reply,
    format_memory_background,
    list_reply,
    memories_matching,
    memory_log_line,
    parse_memory_command,
    parse_memory_response,
    plan_changes,
    schedule_background,
)


def _env(**overrides):
    env = {
        "DISCORD_TOKEN": "token",
        "XAI_API_KEY": "key",
        "ALLOWED_GUILD_IDS": "10",
    }
    env.update(overrides)
    return env


def test_parse_accepts_json_and_drops_secrets():
    raw = """```json
    {"add":["将棋が趣味","パスワードは hunter2"],"update":[{"id":3,"fact":"Valorantが一番好き"}],"remove":[9,"x"]}
    ```"""
    plan = parse_memory_response(raw)
    assert plan.add == ("将棋が趣味",)
    assert plan.update == ((3, "Valorantが一番好き"),)
    assert plan.remove == (9,)
    assert plan.skipped_sensitive == 1
    assert parse_memory_response("これはJSONではない").add == ()
    phone = parse_memory_response('{"add":["電話番号は09012345678"],"update":[],"remove":[]}')
    assert phone.add == ()
    assert phone.skipped_sensitive == 1


def test_plan_updates_and_does_not_duplicate():
    existing = [
        MemoryFact(1, 1, 10, "Apexが好き"),
        MemoryFact(2, 1, 10, "北海道に住んでいる"),
    ]
    proposed = parse_memory_response(
        '{"add":["Apexが好き","将棋が趣味"],"update":[{"id":1,"fact":"Valorantが一番好き"},{"id":99,"fact":"無関係"}],"remove":[2,404]}'
    )
    plan = plan_changes(existing, proposed)
    assert plan.add == ("将棋が趣味",)
    assert plan.update == ((1, "Valorantが一番好き"),)
    assert plan.remove == (2,)
    again = plan_changes(
        [MemoryFact(1, 1, 10, "Valorantが一番好き"), MemoryFact(3, 1, 10, "将棋が趣味")],
        MemoryPlan(add=("将棋が趣味です",)),
    )
    assert again.add == ()


def test_memories_are_isolated_by_guild_and_user(tmp_path):
    path = tmp_path / "bot.db"
    first = Database(str(path))
    first._conn.execute("DROP TABLE memories")
    first.close()

    db = Database(str(path))
    tables = {row[0] for row in db._conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "memories" in tables
    db.apply_memory_plan(1, 10, MemoryPlan(add=("Apexが好き",)), max_facts=30)
    db.apply_memory_plan(1, 11, MemoryPlan(add=("麻雀が好き",)), max_facts=30)
    db.apply_memory_plan(2, 10, MemoryPlan(add=("別のサーバーの話",)), max_facts=30)
    stored = db.list_memories(1, 10)
    assert [item.fact for item in stored] == ["Apexが好き"]
    revised = plan_changes(stored, MemoryPlan(update=((stored[0].id, "Valorantが一番好き"),)))
    added, removed = db.apply_memory_plan(1, 10, revised, max_facts=30)
    assert (added, removed) == (0, 0)
    assert [item.fact for item in db.list_memories(1, 10)] == ["Valorantが一番好き"]
    duplicate = plan_changes(db.list_memories(1, 10), MemoryPlan(add=("Valorantが一番好き", "将棋が趣味")))
    added, _removed = db.apply_memory_plan(1, 10, duplicate, max_facts=30)
    assert added == 1
    assert [item.fact for item in db.list_memories(1, 11)] == ["麻雀が好き"]
    assert [item.fact for item in db.list_memories(2, 10)] == ["別のサーバーの話"]
    assert db.delete_memories(1, 10, [item.id for item in memories_matching(db.list_memories(1, 10), "将棋")]) == 1
    assert db.delete_all_memories(1, 10) == 1
    assert db.list_memories(1, 10) == []
    assert db.list_memories(1, 11)
    db.close()

    again = Database(str(path))
    assert [item.fact for item in again.list_memories(1, 11)] == ["麻雀が好き"]
    again.close()


def test_recall_goes_to_the_instructions_for_this_speaker_only():
    memory = format_memory_background(["Apexが好き"])
    messages = build_api_messages(
        system_prompt="人格",
        history=[],
        channel_context="",
        author_name="花",
        user_text="すごいね",
        user_memory=memory,
    )
    assert "Apexが好き" in messages[0]["content"]
    assert "データベース" in messages[0]["content"]
    assert "Apex" not in messages[-1]["content"]
    assert messages[-1]["content"].endswith("花: すごいね")
    other = build_api_messages(
        system_prompt="人格",
        history=[],
        channel_context="",
        author_name="太郎",
        user_text="すごいね",
    )
    assert "Apex" not in other[0]["content"]
    drawn = format_memory_background(["絵を描いてほしい人"])
    with_draw = build_api_messages(
        system_prompt="人格",
        history=[],
        channel_context="",
        author_name="花",
        user_text="すごいね",
        user_memory=drawn,
    )
    assert "絵を描いて" in with_draw[0]["content"]
    assert "絵を描いて" not in with_draw[-1]["content"]
    assert not explicit_draw_request("すごいね")
    assert cap_memory_facts(["あ" * 10, "い" * 10, "う" * 10], max_facts=2, max_chars=25) == ["あ" * 10, "い" * 10]


def test_memory_commands_list_and_forget():
    assert parse_memory_command("何を覚えてる？").kind == "list"
    assert parse_memory_command("全部忘れて").kind == "forget_all"
    forget = parse_memory_command("Apexは忘れて")
    assert forget.kind == "forget"
    assert forget.query == "Apex"
    assert parse_memory_command("Apexのことは忘れてください").query == "Apex"
    assert parse_memory_command("絵を描いて") is None
    assert parse_memory_command("すごいね") is None
    assert parse_memory_command("今日の夜ご飯は何") is None
    facts = [
        MemoryFact(5, 1, 10, "Valorantが一番好き"),
        MemoryFact(4, 1, 10, "将棋が趣味"),
    ]
    assert [item.id for item in memories_matching(facts, "将棋")] == [4]
    assert [item.id for item in memories_matching(facts, "2")] == [4]
    assert "1. Valorantが一番好き" in list_reply([item.fact for item in facts])
    assert list_reply([]) == "覚えていることは、今のところありません。"
    assert forget_reply(1, all_of_them=False) == "そのことは忘れました。"
    assert forget_reply(2, all_of_them=True) == "覚えていることを全部忘れました。"
    assert forget_reply(0, all_of_them=False) == "それに近い記憶は見つかりませんでした。"
    line = memory_log_line(1, 2, 42)
    assert line == "memory: +1 / -2 (user=42)"
    assert "hunter2" not in line
    prompt = extraction_prompt(
        author_name="花",
        user_text="将棋が趣味なんだ",
        reply_text="将棋が好きなんですね。",
        recent=[("太郎", "今からApex")],
        existing=facts,
    )
    assert "花" in prompt
    assert "他の人" in prompt
    assert "パスワード" in prompt
    assert "将棋が趣味" in prompt
    disabled = load_settings(_env(MEMORY_ENABLED="false", MEMORY_MODEL="grok-4.7"))
    assert disabled.memory_enabled is False
    assert disabled.memory_model == "grok-4.7"


def test_background_extract_does_not_block_the_caller():
    async def scenario():
        started = asyncio.Event()

        async def slow():
            started.set()
            await asyncio.sleep(0.05)

        task = schedule_background(slow())
        assert not task.done()
        await started.wait()
        await task

        async def boom():
            raise RuntimeError("token-should-not-surface")

        failed = schedule_background(boom())
        await asyncio.sleep(0.01)
        assert failed.done()

    asyncio.run(scenario())
