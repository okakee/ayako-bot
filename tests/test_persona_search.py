from types import SimpleNamespace

import pytest
from openai import APITimeoutError

try:
    import httpx
except ModuleNotFoundError:
    import httpx2 as httpx

from bot.ai import (
    AIError,
    GrokClient,
    is_search_event,
    search_ack,
    strip_search_preamble,
)
from bot.config import load_settings
from bot.context import build_api_messages

PERSONA = "あなたは海賊の口調で話す。"
ROOT_ENV = {
    "DISCORD_TOKEN": "token",
    "XAI_API_KEY": "key",
    "ALLOWED_GUILD_IDS": "1",
    "SYSTEM_PROMPT": PERSONA,
}


def _settings(**overrides):
    env = dict(ROOT_ENV)
    env.update(overrides)
    return load_settings(env)


def _messages(*, images=None, allow_image_tool=True):
    return build_api_messages(
        system_prompt=PERSONA,
        history=[],
        channel_context="",
        author_name="花",
        user_text="Tarkovの不具合を調べて",
        images=images,
        allow_image_tool=allow_image_tool,
    )


class _Recorder:
    def __init__(self, result):
        self.result = result
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _client(result, **overrides):
    settings = _settings(**overrides)
    client = GrokClient(settings)
    recorder = _Recorder(result)
    client._client = SimpleNamespace(responses=recorder, images=SimpleNamespace(generate=lambda **kwargs: None))
    return client, recorder


def test_persona_is_sent_with_search_vision_and_image_tool():
    messages = _messages(images=["data:image/png;base64,abc"])
    assert messages[0]["role"] == "system"
    assert messages[0]["content"].startswith(PERSONA)
    assert "generate_image" in messages[0]["content"]
    finished = SimpleNamespace(output_text="あい", output=[], citations=[], status="completed")
    client, recorder = _client(finished, XAI_VISION_MODEL="grok-4.7")
    reply = client._complete_blocking(messages, 3)
    sent = recorder.kwargs
    assert sent["stream"] is True
    assert sent["model"] == "grok-4.7"
    assert sent["instructions"].startswith(PERSONA)
    assert sent["input"][0]["role"] == "system"
    assert sent["input"][0]["content"].startswith(PERSONA)
    assert sent["input"][0]["content"] == sent["instructions"]
    assert sent["input"][-1]["content"][0]["type"] == "input_image"
    kinds = [tool.get("type") for tool in sent["tools"]]
    assert "web_search" in kinds and "x_search" in kinds
    assert sent["tools"][-1]["name"] == "generate_image"
    assert reply.searched is False
    assert reply.text == "あい"


def test_followup_turn_keeps_the_same_persona():
    messages = _messages()
    messages = list(messages) + [{"type": "function_call_output", "call_id": "call_1", "output": "{}"}]
    finished = SimpleNamespace(output_text="続き", output=[], citations=[], status="completed")
    client, recorder = _client(finished, ENABLE_IMAGE_GEN="false")
    client._complete_blocking(messages, 3)
    sent = recorder.kwargs
    assert sent["input"][0]["content"].startswith(PERSONA)
    assert sent["instructions"].startswith(PERSONA)
    assert sent["input"][-1]["type"] == "function_call_output"
    assert any(tool["type"] == "web_search" for tool in sent["tools"])


def test_search_stream_acks_once_and_strips_the_preamble():
    events = [
        SimpleNamespace(type="response.output_item.added", item=SimpleNamespace(type="web_search_call", name="web_search")),
        SimpleNamespace(type="response.output_text.delta", delta="今まとめて見るね\n"),
        SimpleNamespace(type="response.output_text.delta", delta="PvEで落ちる不具合がある"),
        SimpleNamespace(
            type="response.completed",
            response=SimpleNamespace(
                output_text="今まとめて見るね\nPvEで落ちる不具合がある",
                output=[SimpleNamespace(type="web_search_call")],
                citations=["https://example.com/bug"],
                status="completed",
            ),
        ),
    ]
    acks = []
    client, recorder = _client(iter(events))
    reply = client._complete_blocking(messages=_messages(), user_id=3, on_search=lambda: acks.append("ack"))
    assert acks == ["ack"]
    assert reply.searched is True
    assert reply.text.startswith("PvEで落ちる不具合がある")
    assert "まとめて見るね" not in reply.text
    assert reply.text.endswith("https://example.com/bug")
    assert recorder.kwargs["instructions"].startswith(PERSONA)


def test_x_search_event_is_detected_and_plain_chat_does_not_ack():
    assert is_search_event(SimpleNamespace(type="response.output_item.added", item=SimpleNamespace(type="custom_tool_call", name="x_keyword_search", call_id="xs_1")))
    finished = SimpleNamespace(output_text="調べてみるね、でも知ってる範囲だよ", output=[], citations=[], status="completed")
    acks = []
    client, _recorder = _client(finished)
    reply = client._complete_blocking(_messages(), on_search=lambda: acks.append("ack"))
    assert acks == []
    assert reply.searched is False
    assert reply.text.startswith("調べてみるね")


def test_timeout_after_the_ack_is_still_an_apology():
    class _Stream:
        def __iter__(self):
            return self

        def __next__(self):
            if not getattr(self, "sent", False):
                self.sent = True
                return SimpleNamespace(type="response.web_search_call.searching", item=SimpleNamespace(type="web_search_call"))
            raise APITimeoutError(httpx.Request("POST", "https://api.x.ai/v1/responses"))

    acks = []
    client, _recorder = _client(_Stream())
    with pytest.raises(AIError, match="タイムアウト") as caught:
        client._complete_blocking(_messages(), on_search=lambda: acks.append("ack"))
    assert acks == ["ack"]
    assert "ごめん" in caught.value.user_message


def test_ack_pool_varies_and_preamble_strip_keeps_the_answer():
    seen = {search_ack(str(index)) for index in range(30)}
    assert len(seen) > 1
    assert strip_search_preamble("ちょっと調べてみるね。見つかったよ") == "見つかったよ"
    assert strip_search_preamble("本文はそのまま") == "本文はそのまま"
