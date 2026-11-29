import pytest

from bot.ai import AIError, finalize_answer


def test_empty_answer_is_japanese():
    with pytest.raises(AIError) as caught:
        finalize_answer("  \n", "stop")
    assert "空" in caught.value.user_message


def test_truncated_answer_asks_for_a_continuation():
    text = finalize_answer("こんにちは", "length")
    assert text.startswith("こんにちは")
    assert "続き" in text


def test_normal_answer_is_unchanged():
    assert finalize_answer("  そのまま  ", "stop") == "そのまま"
