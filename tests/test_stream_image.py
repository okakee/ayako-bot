import base64
import logging
from types import SimpleNamespace

import pytest

from bot.ai import AIError, GrokClient, explicit_draw_request
from bot.config import load_settings
from bot.context import HistoryTurn, build_api_messages

PERSONA = "あなたは海賊の口調で話す。"


def _settings():
    return load_settings(
        {
            "DISCORD_TOKEN": "token",
            "XAI_API_KEY": "key",
            "ALLOWED_GUILD_IDS": "1",
            "SYSTEM_PROMPT": PERSONA,
            "ENABLE_IMAGE_GEN": "true",
        }
    )


def _png() -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"drawn"


def _image_result():
    return SimpleNamespace(
        data=[SimpleNamespace(b64_json=base64.b64encode(_png()).decode("ascii"), url=None)],
        respect_moderation=True,
    )


class _Images:
    def __init__(self, result):
        self.result = result
        self.kwargs = None
        self.calls = 0

    def generate(self, **kwargs):
        self.calls += 1
        self.kwargs = kwargs
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _client(events, image_result):
    client = GrokClient(_settings())
    images = _Images(image_result)
    captured = {}

    class _Responses:
        def create(self, **kwargs):
            captured.update(kwargs)
            return iter(events)

    client._client = SimpleNamespace(responses=_Responses(), images=images)
    return client, images, captured


def _function_events(prompt: str, *, text: str = ""):
    arguments = '{"prompt": "' + prompt + '"}'
    events = []
    if text:
        events.append(SimpleNamespace(type="response.output_text.delta", delta=text))
    events.extend(
        [
            SimpleNamespace(
                type="response.output_item.added",
                output_index=1,
                item=SimpleNamespace(
                    type="function_call",
                    id="fc_1",
                    call_id="call_1",
                    name="generate_image",
                    arguments="",
                ),
            ),
            SimpleNamespace(
                type="response.function_call_arguments.delta",
                item_id="fc_1",
                output_index=1,
                delta=arguments[:12],
            ),
            SimpleNamespace(
                type="response.function_call_arguments.delta",
                item_id="fc_1",
                output_index=1,
                delta=arguments[12:],
            ),
            SimpleNamespace(
                type="response.function_call_arguments.done",
                item_id="fc_1",
                output_index=1,
                arguments=arguments,
            ),
            SimpleNamespace(
                type="response.output_item.done",
                output_index=1,
                item=SimpleNamespace(
                    type="function_call",
                    id="fc_1",
                    call_id="call_1",
                    name="generate_image",
                    arguments=arguments,
                ),
            ),
            SimpleNamespace(
                type="response.completed",
                response=SimpleNamespace(
                    output_text=text,
                    output=[
                        SimpleNamespace(
                            type="message",
                            content=[SimpleNamespace(type="output_text", text=text)],
                        )
                    ],
                    citations=[],
                    status="completed",
                ),
            ),
        ]
    )
    return events


def test_streamed_function_call_with_preamble_still_draws(caplog):
    order = []
    events = _function_events("Tarkovのイメージ", text="描くね。")
    client, images, _captured = _client(events, _image_result())

    def on_image():
        order.append("ack")

    images.generate = _ordered_generate(images, order)
    with caplog.at_level(logging.INFO):
        reply = client._complete_blocking([{"role": "user", "content": "描いて"}], 4, on_image=on_image)
    assert order == ["ack", "api"]
    assert images.calls == 1
    assert images.kwargs["prompt"] == "Tarkovのイメージ"
    assert images.kwargs["model"] == "grok-imagine-image-2.0"
    assert reply.image.startswith(b"\x89PNG")
    assert reply.text == "描いたよ。"
    assert "描くね" not in reply.text
    assert any("generate_image を呼びます prompt_len=" in record.message for record in caplog.records)
    assert "Tarkov" not in " ".join(record.message for record in caplog.records)


def test_streamed_function_call_without_text_draws():
    events = _function_events("静かな森")
    client, images, _captured = _client(events, _image_result())
    reply = client._complete_blocking([{"role": "user", "content": "描いて"}], 4)
    assert images.calls == 1
    assert images.kwargs["prompt"] == "静かな森"
    assert reply.image.startswith(b"\x89PNG")
    assert reply.text == "描いたよ。"


def test_search_and_image_in_one_stream():
    arguments = '{"prompt": "tarkov scene"}'
    events = [
        SimpleNamespace(
            type="response.output_item.added",
            item=SimpleNamespace(type="web_search_call", name="web_search"),
        ),
        SimpleNamespace(type="response.output_text.delta", delta="今まとめて見るね\n"),
        SimpleNamespace(type="response.output_text.delta", delta="最近の不具合はこれ。"),
        SimpleNamespace(
            type="response.output_item.added",
            output_index=2,
            item=SimpleNamespace(type="function_call", id="fc_9", call_id="call_9", name="generate_image", arguments=""),
        ),
        SimpleNamespace(
            type="response.function_call_arguments.done",
            item_id="fc_9",
            output_index=2,
            arguments=arguments,
        ),
        SimpleNamespace(
            type="response.completed",
            response=SimpleNamespace(
                output_text="今まとめて見るね\n最近の不具合はこれ。",
                output=[SimpleNamespace(type="web_search_call")],
                citations=["https://example.com/bug"],
                status="completed",
            ),
        ),
    ]
    notes = []
    client, images, _captured = _client(events, _image_result())
    reply = client._complete_blocking(
        [{"role": "user", "content": "調べて描いて"}],
        4,
        on_search=lambda: notes.append("search"),
        on_image=lambda: notes.append("image"),
    )
    assert notes == ["image", "search"]
    assert images.calls == 1
    assert images.kwargs["prompt"] == "tarkov scene"
    assert reply.searched is True
    assert reply.image.startswith(b"\x89PNG")
    assert reply.text.startswith("最近の不具合はこれ。")
    assert "まとめて見るね" not in reply.text
    assert "https://example.com/bug" in reply.text


def test_image_tool_failure_is_logged_and_not_silent(caplog):
    events = _function_events("猫")
    client, _images, _captured = _client(events, RuntimeError("upstream broke"))
    with caplog.at_level(logging.ERROR):
        with pytest.raises(AIError, match="ごめん") as caught:
            client._complete_blocking([{"role": "user", "content": "描いて"}], 4)
    assert "描くね" not in caught.value.user_message
    assert any(record.exc_info for record in caplog.records)
    assert any("generate_image" in record.message for record in caplog.records)


def test_promise_without_a_function_call_is_not_the_only_reply():
    events = [
        SimpleNamespace(type="response.output_text.delta", delta="描きますね。"),
        SimpleNamespace(
            type="response.completed",
            response=SimpleNamespace(output_text="描きますね。", output=[], citations=[], status="completed"),
        ),
    ]
    client, images, _captured = _client(events, _image_result())
    notes = []
    reply = client._complete_blocking(
        [{"role": "user", "content": "こんにちは"}],
        4,
        on_image=lambda: notes.append("image"),
    )
    assert images.calls == 0
    assert notes == []
    assert reply.image is None
    assert reply.text == "描きますね。"


def test_draw_request_without_a_function_call_still_generates(caplog):
    events = [
        SimpleNamespace(type="response.output_text.delta", delta="描きますね。"),
        SimpleNamespace(
            type="response.completed",
            response=SimpleNamespace(output_text="描きますね。", output=[], citations=[], status="completed"),
        ),
    ]
    client, images, captured = _client(events, _image_result())
    with caplog.at_level(logging.INFO):
        reply = client._complete_blocking(
            [{"role": "user", "content": "花: Tarkovのイメージを描いて"}],
            4,
        )
    assert images.calls == 1
    assert images.kwargs["prompt"] == "Tarkovのイメージを描いて"
    assert reply.image.startswith(b"\x89PNG")
    assert reply.text == "描いたよ。"
    assert "描きますね" not in reply.text
    joined = " ".join(record.message for record in caplog.records)
    assert "Responses tools: web_search,x_search,generate_image" in joined
    assert "Responses events:" in joined
    assert "Responses output:" in joined
    assert "generate_image" in (captured.get("tools") or [{}])[-1].get("name", "")


def test_function_call_only_on_response_completed_is_drawn():
    events = [
        SimpleNamespace(type="response.output_text.delta", delta="描きますね。"),
        SimpleNamespace(
            type="response.completed",
            response=SimpleNamespace(
                output_text="描きますね。",
                output=[
                    SimpleNamespace(
                        type="message",
                        content=[SimpleNamespace(type="output_text", text="描きますね。")],
                    ),
                    SimpleNamespace(
                        type="function_call",
                        name="generate_image",
                        call_id="call_done",
                        id="fc_done",
                        arguments='{"prompt": "completed only"}',
                    ),
                ],
                citations=[],
                status="completed",
            ),
        ),
    ]
    client, images, _captured = _client(events, _image_result())
    reply = client._complete_blocking([{"role": "user", "content": "描いて"}], 4)
    assert images.kwargs["prompt"] == "completed only"
    assert reply.image.startswith(b"\x89PNG")


def _text_only(text: str):
    return [
        SimpleNamespace(type="response.output_text.delta", delta=text),
        SimpleNamespace(
            type="response.completed",
            response=SimpleNamespace(
                output_text=text,
                output=[SimpleNamespace(type="message", content=[SimpleNamespace(type="output_text", text=text)])],
                citations=[],
                status="completed",
            ),
        ),
    ]


def _after_a_draw(current: str):
    return build_api_messages(
        system_prompt="あなたはあやこ。絵は頼まれたときだけ。",
        history=[
            HistoryTurn("user", "Tarkovのイメージを描いて", "花"),
            HistoryTurn("assistant", "描いたよ。", None),
        ],
        channel_context="直近のチャンネルの会話:\n- 花: Tarkovのイメージを描いて",
        author_name="花",
        user_text=current,
        allow_image_tool=False,
    )


def test_capabilities_question_does_not_draw_after_a_previous_image():
    message = "あなたができることを教えて"
    assert not explicit_draw_request(message)
    events = _text_only("メンションで話せるよ。")
    client, images, captured = _client(events, _image_result())
    notes = []
    reply = client._complete_blocking(
        _after_a_draw(message),
        4,
        on_image=lambda: notes.append("image"),
        on_search=lambda: notes.append("search"),
        user_text=message,
    )
    assert images.calls == 0
    assert notes == []
    assert reply.image is None
    assert reply.text == "メンションで話せるよ。"
    assert all(tool.get("name") != "generate_image" for tool in captured.get("tools") or [])
    assert "generate_image" not in captured.get("instructions", "")


def test_praise_after_a_drawing_does_not_draw_again():
    message = "すごいね"
    assert not explicit_draw_request(message)
    events = [
        SimpleNamespace(type="response.output_text.delta", delta="ありがとう。"),
        SimpleNamespace(
            type="response.output_item.done",
            output_index=1,
            item=SimpleNamespace(
                type="function_call",
                id="fc_x",
                call_id="call_x",
                name="generate_image",
                arguments='{"prompt": "night city すごいね"}',
            ),
        ),
        SimpleNamespace(
            type="response.completed",
            response=SimpleNamespace(
                output_text="ありがとう。",
                output=[
                    SimpleNamespace(
                        type="function_call",
                        name="generate_image",
                        call_id="call_x",
                        arguments='{"prompt": "night city すごいね"}',
                    )
                ],
                citations=[],
                status="completed",
            ),
        ),
    ]
    client, images, captured = _client(events, _image_result())
    notes = []
    reply = client._complete_blocking(
        _after_a_draw(message),
        4,
        on_image=lambda: notes.append("image"),
        user_text=message,
    )
    assert images.calls == 0
    assert notes == []
    assert reply.image is None
    assert reply.text == "ありがとう。"
    assert all(tool.get("name") != "generate_image" for tool in captured["tools"])


def test_explicit_phrases_still_draw_and_vision_alone_does_not():
    assert explicit_draw_request("Tarkovのイメージを描いて")
    assert explicit_draw_request("画像を作って")
    assert explicit_draw_request("画像を生成して")
    assert explicit_draw_request("イラストにして")
    assert explicit_draw_request("この写真を編集して")
    assert not explicit_draw_request("あなたができることを教えて")
    assert not explicit_draw_request("すごいね")
    assert not explicit_draw_request("この画像なに？")
    assert not explicit_draw_request("絵を見て")
    events = _text_only("猫だね。")
    client, images, captured = _client(events, _image_result())
    reply = client._complete_blocking(
        [
            {
                "role": "user",
                "content": [
                    {"type": "input_image", "image_url": "data:image/png;base64,abc"},
                    {"type": "input_text", "text": "花: この画像なに？"},
                ],
            }
        ],
        4,
        on_image=lambda: (_ for _ in ()).throw(AssertionError("ack")),
        user_text="この画像なに？",
    )
    assert images.calls == 0
    assert reply.image is None
    assert reply.text == "猫だね。"
    assert all(tool.get("name") != "generate_image" for tool in captured.get("tools") or [])


def _ordered_generate(images: _Images, order: list[str]):
    original = images.generate

    def generate(**kwargs):
        order.append("api")
        return original(**kwargs)

    return generate
