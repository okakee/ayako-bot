import logging
from types import SimpleNamespace

from bot.ai import GrokClient, append_citations, explicit_draw_request, is_look_promise
from bot.config import load_settings
from bot.vision import ImageCandidate, prepare_batch, worth_reading


def _settings():
    return load_settings(
        {
            "DISCORD_TOKEN": "token",
            "XAI_API_KEY": "key",
            "ALLOWED_GUILD_IDS": "1",
        }
    )


class _Images:
    def generate(self, **kwargs):
        raise AssertionError(kwargs)


def _client(responses):
    client = GrokClient(_settings())
    client._client = SimpleNamespace(responses=responses, images=_Images())
    return client


def test_octet_stream_jpeg_is_kept_for_vision():
    jpeg = b"\xff\xd8\xff" + b"gold"
    assert worth_reading("photo", "application/octet-stream")
    assert not worth_reading("notes.txt", "text/plain")
    batch = prepare_batch([ImageCandidate("photo", "application/octet-stream", jpeg)])
    assert batch.accepted == 1
    assert batch.data_urls[0].startswith("data:image/jpeg;base64,")


def test_image_question_is_answered_from_the_photo_without_search(caplog):
    image = {
        "role": "user",
        "content": [
            {"type": "input_image", "image_url": "data:image/jpeg;base64,abc"},
            {"type": "input_text", "text": "花: この画像はなにかわかる？"},
        ],
    }
    calls = []

    class _Responses:
        def create(self, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                return iter(
                    [
                        SimpleNamespace(type="response.output_text.delta", delta="写真に写っているものを確認しますね。"),
                        SimpleNamespace(
                            type="response.completed",
                            response=SimpleNamespace(
                                output_text="写真に写っているものを確認しますね。",
                                output=[SimpleNamespace(type="reasoning"), SimpleNamespace(type="message")],
                                citations=[],
                                status="completed",
                            ),
                        ),
                    ]
                )
            assert "web_search" not in [tool.get("type") for tool in kwargs.get("tools") or []]
            return SimpleNamespace(
                output_text="金色と黒のミニベロです。",
                output=[],
                citations=[],
                status="completed",
            )

    client = _client(_Responses())
    notes = []
    with caplog.at_level(logging.INFO):
        reply = client._complete_blocking(
            [image],
            4,
            on_search=lambda: notes.append("search"),
            user_text="この画像はなにかわかる？",
        )
    assert notes == []
    assert reply.text == "金色と黒のミニベロです。"
    assert "確認しますね" not in reply.text
    assert "web_search" not in [tool.get("type") for tool in calls[0].get("tools") or []]
    assert any("Responses follow-up" in record.message for record in caplog.records)


def test_custom_tool_call_does_not_drop_the_answer_or_draw():
    events = [
        SimpleNamespace(
            type="response.output_item.added",
            item=SimpleNamespace(type="custom_tool_call", name="x_keyword_search", call_id="xs_1"),
        ),
        SimpleNamespace(type="response.output_text.delta", delta="投稿では黒金のミニベロと言われています。"),
        SimpleNamespace(
            type="response.completed",
            response=SimpleNamespace(
                output_text="投稿では黒金のミニベロと言われています。",
                output=[
                    SimpleNamespace(type="custom_tool_call", name="x_keyword_search", call_id="xs_1"),
                    SimpleNamespace(
                        type="message",
                        content=[SimpleNamespace(type="output_text", text="投稿では黒金のミニベロと言われています。")],
                    ),
                ],
                citations=["https://x.com/rider/status/99"],
                status="completed",
            ),
        ),
    ]

    class _Responses:
        def create(self, **kwargs):
            return iter(events)

    client = _client(_Responses())
    reply = client._complete_blocking(
        [{"role": "user", "content": "調べて"}],
        4,
        on_image=lambda: (_ for _ in ()).throw(AssertionError("draw")),
    )
    assert reply.image is None
    assert "ミニベロ" in reply.text
    assert "https://x.com/i/status/99" in reply.text


def test_empty_after_preamble_strip_posts_a_fallback(caplog):
    events = [
        SimpleNamespace(type="response.web_search_call.searching"),
        SimpleNamespace(type="response.output_text.delta", delta="少し調べてみますね。"),
        SimpleNamespace(
            type="response.completed",
            response=SimpleNamespace(
                output_text="少し調べてみますね。",
                output=[SimpleNamespace(type="web_search_call"), SimpleNamespace(type="message")],
                citations=[],
                status="completed",
            ),
        ),
    ]

    class _Responses:
        def create(self, **kwargs):
            return iter(events)

    client = _client(_Responses())
    with caplog.at_level(logging.WARNING):
        reply = client._complete_blocking([{"role": "user", "content": "調べて"}], 4)
    assert "まとめられませんでした" in reply.text
    assert any("reason=preamble-strip" in record.message for record in caplog.records)


def test_one_source_list_and_the_same_x_post_is_one_link():
    text = append_citations(
        "結果です。\n\n出典:\nhttps://x.com/i/status/42\nhttps://example.com/a",
        [
            "https://x.com/rider/status/42",
            "https://example.com/a",
            "https://example.com/b",
            "https://example.com/c",
            "https://example.com/d",
            "https://example.com/e",
            "https://example.com/f",
        ],
    )
    assert text.count("出典:") == 1
    assert text.count("status/42") == 1
    assert "https://x.com/i/status/42" in text
    assert text.count("https://") <= 5
    assert not explicit_draw_request("この画像はなにかわかる？")
    assert is_look_promise("写真に写っているものを確認しますね。")


def test_ack_defaults_are_polite_and_overridable():
    from bot.ai import image_ack, search_ack

    assert search_ack("seed").endswith("。") or "ます" in search_ack("seed")
    assert "ます" in image_ack("seed") or image_ack("seed").endswith("。")
    settings = load_settings(
        {
            "DISCORD_TOKEN": "token",
            "XAI_API_KEY": "key",
            "ALLOWED_GUILD_IDS": "1",
            "ACK_SEARCH": "調べますわ。|確認しますわ。",
            "ACK_IMAGE": "描きますわ。",
        }
    )
    assert search_ack("a", settings.search_acks) in {"調べますわ。", "確認しますわ。"}
    assert image_ack("a", settings.image_acks) == "描きますわ。"
