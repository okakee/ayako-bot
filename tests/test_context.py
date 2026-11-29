from types import SimpleNamespace

from bot.context import (
    HistoryTurn,
    background_lines,
    build_api_messages,
    format_channel_context,
    managed_role_ids_from_message,
    refers_to_picture,
    role_ids_addressing_bot,
    strip_bot_mention,
    trim_history,
)
from bot.ai import explicit_draw_request


def test_strip_bot_mention():
    assert strip_bot_mention("<@123> 明日の天気は？", 123) == "明日の天気は？"
    assert strip_bot_mention("<@!123> ねえ", 123) == "ねえ"
    assert strip_bot_mention("<@99> そのまま", 123) == "<@99> そのまま"


def test_managed_role_mention_counts_as_the_bot_and_is_stripped():
    content = "<@&555> 今日の夜ご飯"
    assert role_ids_addressing_bot(content, bot_id=42, self_role_id=555) == [555]
    assert role_ids_addressing_bot(content, bot_id=42, self_role_id=None, mentioned_roles=[(555, 42)]) == [555]
    assert strip_bot_mention(content, 42, [555]) == "今日の夜ご飯"
    assert strip_bot_mention("<@42> <@&555> 続き", 42, [555]) == "続き"


def test_other_role_mentions_are_left_alone():
    content = "<@&777> みんなで"
    assert role_ids_addressing_bot(content, bot_id=42, self_role_id=555, mentioned_roles=[(777, None)]) == []
    assert role_ids_addressing_bot(content, bot_id=42, mentioned_roles=[(777, 99)]) == []
    assert strip_bot_mention(content, 42, []) == content


def test_message_helper_uses_self_role_or_role_tag():
    via_self_role = SimpleNamespace(
        content="<@&555> 聞こえる？",
        guild=SimpleNamespace(self_role=SimpleNamespace(id=555)),
        role_mentions=[],
    )
    via_tag = SimpleNamespace(
        content="<@&555> 聞こえる？",
        guild=SimpleNamespace(self_role=None),
        role_mentions=[SimpleNamespace(id=555, tags=SimpleNamespace(bot_id=42))],
    )
    someone_else = SimpleNamespace(
        content="<@&777> 聞こえる？",
        guild=SimpleNamespace(self_role=SimpleNamespace(id=555)),
        role_mentions=[SimpleNamespace(id=777, tags=SimpleNamespace(bot_id=99))],
    )
    assert managed_role_ids_from_message(via_self_role, 42) == [555]
    assert managed_role_ids_from_message(via_tag, 42) == [555]
    assert managed_role_ids_from_message(someone_else, 42) == []


def test_trim_history_by_count_and_chars():
    turns = [HistoryTurn("user", "あ" * 10, "花") for _ in range(5)]
    assert len(trim_history(turns, max_messages=2, max_chars=1000)) == 2
    assert trim_history(turns, max_messages=5, max_chars=25) == turns[-2:]
    assert trim_history(turns, max_messages=0, max_chars=100) == []


def test_build_api_messages_includes_context_and_names():
    history = [
        HistoryTurn("user", "前の質問", "花"),
        HistoryTurn("assistant", "前の答え", None),
    ]
    context = format_channel_context([("太郎", "今夜ひま？")])
    messages = build_api_messages(
        system_prompt="人格",
        history=history,
        channel_context=context,
        author_name="花\n子",
        user_text="今の質問",
    )
    assert messages[0]["role"] == "system"
    assert messages[0]["content"].startswith("人格\n")
    assert "今調べる" in messages[0]["content"]
    assert "あとで" in messages[0]["content"]
    assert messages[1]["content"] == "花: 前の質問"
    assert messages[2] == {"role": "assistant", "content": "前の答え"}
    assert "直近のチャンネルの会話" in messages[3]["content"]
    assert "太郎: 今夜ひま？" in messages[3]["content"]
    assert messages[3]["content"].endswith("花 子: 今の質問")
    assert "関係なければ無視" in messages[3]["content"]


def test_background_includes_the_reply_and_skips_saved_history():
    lines = [
        (5, "花", "上のやつ何の写真かわかる？"),
        (4, "あやこ", "前の答え"),
        (3, "花", "前の質問"),
        (2, "太郎", "これ何の写真かわかる？"),
        (1, "花", "とても長い" * 80),
    ]
    history = [HistoryTurn("assistant", "前の答え", None), HistoryTurn("user", "前の質問", "花")]
    kept = background_lines(lines, history=history, reply_id=2, limit=4, max_chars=80, per_line=20)
    texts = [text for _name, text in kept]
    assert "前の答え" not in texts
    assert "前の質問" not in texts
    assert any("これ何の写真" in text for text in texts)
    assert kept[-1][1].startswith("上のやつ") or any("上の" in text for text in texts)
    assert sum(len(text) for _name, text in kept) <= 80
    assert refers_to_picture("上のやつ何の写真かわかる？")
    assert refers_to_picture("さっきの話")
    assert not explicit_draw_request("上のやつ何の写真かわかる？")
    assert not explicit_draw_request("すごいね")
