import pytest

from bot.text import cap_chunks, clip_units, discord_len, split_discord_message, take_prefix


def test_take_prefix_counts_emoji_as_two_units():
    text = "😀あ"
    assert take_prefix(text, 2) == "😀"
    assert take_prefix(text, 1) == ""
    assert take_prefix(text, 3) == text


def test_short_message_stays_one_chunk():
    assert split_discord_message("こんにちは") == ["こんにちは"]
    assert split_discord_message("") == []
    assert split_discord_message("   ") == []


def test_crlf_is_normalized():
    assert split_discord_message("あ\r\nい") == ["あ\nい"]


def test_exact_limit_is_not_split():
    text = "あ" * 80
    assert split_discord_message(text, limit=80) == [text]


def test_long_text_stays_within_limit_and_prefers_a_period():
    text = "あ" * 30 + "。" + "い" * 80
    parts = split_discord_message(text, limit=50)
    assert len(parts) >= 2
    assert all(discord_len(part) <= 50 for part in parts)
    assert parts[0].endswith("。")
    assert "".join(parts) == text


def test_hard_split_covers_the_whole_ascii_string():
    text = "a" * 2001
    parts = split_discord_message(text, limit=2000)
    assert [discord_len(part) for part in parts] == [2000, 1]
    assert "".join(parts) == text


def test_code_fence_is_rewrapped_when_split():
    body = "\n".join(f"print({i})" for i in range(40))
    text = f"前置き\n```python\n{body}\n```\nあと"
    parts = split_discord_message(text, limit=80)
    assert len(parts) >= 2
    assert all(discord_len(part) <= 80 for part in parts)
    assert "print(0)" in parts[0]
    assert "あと" in parts[-1]
    for part in parts:
        fences = [line for line in part.split("\n") if line.startswith("```")]
        assert len(fences) % 2 == 0
        assert any(line.startswith("```python") for line in fences)


def test_unclosed_fence_is_closed_on_each_chunk():
    text = "```js\n" + ("const x = 1;\n" * 30)
    parts = split_discord_message(text, limit=70)
    assert all(discord_len(part) <= 70 for part in parts)
    assert all(part.startswith("```js\n") and "```" in part[3:] for part in parts)


def test_emoji_chunks_respect_utf16_limit():
    text = "😀" * 120
    parts = split_discord_message(text, limit=50)
    assert all(discord_len(part) <= 50 for part in parts)
    assert "".join(parts) == text


def test_cap_chunks_adds_a_japanese_note():
    chunks = ["a" * 100 for _ in range(6)]
    capped = cap_chunks(chunks, max_chunks=3, limit=120)
    assert len(capped) == 3
    assert "続き" in capped[-1]
    assert all(discord_len(part) <= 120 for part in capped)


def test_clip_units():
    assert clip_units("あいう", 2) == "あ…"
    assert clip_units("abc", 10) == "abc"


def test_limit_must_be_sane():
    with pytest.raises(ValueError):
        split_discord_message("hello", limit=10)
