from bot.context import HistoryTurn, build_api_messages, format_channel_context, strip_bot_mention, trim_history


def test_strip_bot_mention():
    assert strip_bot_mention("<@123> 明日の天気は？", 123) == "明日の天気は？"
    assert strip_bot_mention("<@!123> ねえ", 123) == "ねえ"
    assert strip_bot_mention("<@99> そのまま", 123) == "<@99> そのまま"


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
    assert messages[0] == {"role": "system", "content": "人格"}
    assert messages[1]["content"] == "花: 前の質問"
    assert messages[2] == {"role": "assistant", "content": "前の答え"}
    assert "直近のチャンネルの会話:" in messages[3]["content"]
    assert "太郎: 今夜ひま？" in messages[3]["content"]
    assert messages[3]["content"].endswith("花 子: 今の質問")
