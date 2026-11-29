import asyncio
import base64
import io
from types import SimpleNamespace

import discord
import pytest
from PIL import Image

from bot.ai import AIError, GrokClient, request_tools
from bot.cogs.chat import ChatCog
from bot.config import load_settings
from bot.context import build_api_messages
from bot.messaging import deliver_channel
from bot.quota import DailyCap
from bot.vision import (
    ImageCandidate,
    ImageSkip,
    fetch_https_image,
    memory_user_text,
    prepare_batch,
)

ROOT_ENV = {
    "DISCORD_TOKEN": "token",
    "XAI_API_KEY": "key",
    "ALLOWED_GUILD_IDS": "1",
}


def _settings(**overrides):
    env = dict(ROOT_ENV)
    env.update(overrides)
    return load_settings(env)


def _png(payload: bytes = b"pixels") -> bytes:
    return b"\x89PNG\r\n\x1a\n" + payload


def _gif() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), (10, 20, 30)).save(buffer, format="GIF")
    return buffer.getvalue()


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


def _client(settings, image_result) -> tuple[GrokClient, _Images]:
    client = GrokClient(settings)
    images = _Images(image_result)
    client._client = SimpleNamespace(images=images, responses=SimpleNamespace(create=lambda **kwargs: None))
    return client, images


def test_prepare_batch_keeps_images_and_skips_other_files():
    gif = _gif()
    batch = prepare_batch(
        [
            ImageCandidate("shot.png", "image/png", _png()),
            ImageCandidate("notes.txt", "text/plain", b"hello"),
            ImageCandidate("anim.gif", "image/gif", gif),
            ImageCandidate("huge.jpg", "image/jpeg", b"\xff\xd8\xff" + b"x" * (8 * 1024 * 1024)),
        ]
    )
    assert batch.accepted == 2
    assert batch.skipped_non_image == 1
    assert batch.unreadable == 1
    assert batch.data_urls[0].startswith("data:image/png;base64,")
    assert batch.data_urls[1].startswith("data:image/png;base64,")
    assert batch.placeholder == "[画像2枚]"


def test_prepare_batch_caps_at_four_images():
    candidates = [ImageCandidate(f"{index}.png", "image/png", _png(bytes([index]))) for index in range(6)]
    batch = prepare_batch(candidates)
    assert batch.accepted == 4
    assert batch.truncated is True
    assert memory_user_text("これ何？", batch.accepted) == "これ何？\n[画像4枚]"
    assert "base64" not in memory_user_text("これ何？", batch.accepted)


def test_remote_images_must_be_https():
    with pytest.raises(ImageSkip):
        fetch_https_image("http://example.com/a.png")


def test_image_input_uses_grok_and_keeps_search_tools():
    settings = _settings(XAI_VISION_MODEL="grok-4.7")
    data_url = prepare_batch([ImageCandidate("a.png", "image/png", _png())]).data_urls[0]
    messages = build_api_messages(
        system_prompt="人格",
        history=[],
        channel_context="",
        author_name="花",
            user_text="これ何？",
            images=[data_url],
            allow_image_tool=False,
        )
    content = messages[-1]["content"]
    assert content[0] == {"type": "input_image", "image_url": data_url}
    assert content[-1]["type"] == "input_text"
    assert "これ何？" in content[-1]["text"]
    assert "generate_image" not in messages[0]["content"]
    captured = {}

    class _Responses:
        def create(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(output_text="猫が写っている", output=[], citations=[], status="completed")

    client = GrokClient(settings)
    client._client = SimpleNamespace(responses=_Responses(), images=_Images(None))
    reply = client._complete_blocking(messages, 7)
    assert captured["model"] == "grok-4.7"
    kinds = [tool.get("type") for tool in captured["tools"]]
    assert kinds[:2] == ["web_search", "x_search"]
    assert all(tool.get("name") != "generate_image" for tool in captured["tools"])
    assert reply.image is None
    assert reply.text.startswith("猫が写っている")
    assert "base64" not in reply.text


def test_image_generation_posts_bytes_and_enforces_the_daily_cap():
    png = _png()
    encoded = base64.b64encode(png).decode("ascii")
    settings = _settings(IMAGE_GEN_DAILY_LIMIT="1")
    client, images = _client(
        settings,
        SimpleNamespace(data=[SimpleNamespace(b64_json=encoded, url=None)], respect_moderation=True),
    )
    data, filename = client.generate_image_blocking("白い猫", 4)
    assert data.startswith(b"\x89PNG")
    assert filename == "ayako.png"
    assert images.kwargs["model"] == "grok-imagine-image-2.0"
    assert images.kwargs["prompt"] == "白い猫"
    assert images.kwargs["response_format"] == "b64_json"
    assert images.kwargs["extra_body"]["resolution"] == "1k"
    assert images.kwargs["extra_body"]["quality"] == "low"
    with pytest.raises(AIError, match="今日の絵"):
        client.generate_image_blocking("もう一枚", 4)
    assert images.calls == 1


def test_moderation_refusal_does_not_return_an_image():
    settings = _settings()
    client, _images = _client(settings, SimpleNamespace(respect_moderation=False, data=[]))
    with pytest.raises(AIError, match="描けない"):
        client.generate_image_blocking("だめな絵", 3)


def test_image_flag_off_omits_the_tool_and_skips_the_api():
    settings = _settings(ENABLE_IMAGE_GEN="false")
    assert all(tool.get("name") != "generate_image" for tool in request_tools(settings))
    client, images = _client(settings, SimpleNamespace())
    with pytest.raises(AIError, match="オフ"):
        client.generate_image_blocking("猫", 1)
    assert images.calls == 0


def test_model_tool_call_generates_one_image():
    png = _png(b"drawn")
    settings = _settings()
    response = SimpleNamespace(
        output_text="",
        output=[
            SimpleNamespace(
                type="function_call",
                name="generate_image",
                arguments='{"prompt":"窓辺の猫"}',
            )
        ],
        citations=[],
        status="completed",
    )
    client = GrokClient(settings)
    images = _Images(SimpleNamespace(data=[SimpleNamespace(b64_json=base64.b64encode(png).decode(), url=None)]))

    class _Responses:
        def create(self, **kwargs):
            return response

    client._client = SimpleNamespace(responses=_Responses(), images=images)
    reply = client._complete_blocking([{"role": "user", "content": "猫の絵描いて"}], 8)
    assert images.calls == 1
    assert images.kwargs["prompt"] == "窓辺の猫"
    assert reply.image == png
    assert reply.text == "描いたよ。"


def test_daily_cap_resets_for_a_new_day():
    cap = DailyCap(1)
    assert cap.reserve(1, "2026-11-29")
    assert not cap.reserve(1, "2026-11-29")
    assert cap.reserve(1, "2026-11-30")


class _Typing:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *_args):
        return False


class _Channel:
    id = 3

    def typing(self):
        return _Typing()


class _Response:
    def __init__(self):
        self._done = False
        self.sent = []

    def is_done(self):
        return self._done

    async def defer(self):
        self._done = True

    async def send_message(self, content=None, **kwargs):
        self.sent.append((content, kwargs))


class _Followup:
    def __init__(self):
        self.sent = []

    async def send(self, content=None, **kwargs):
        self.sent.append((content, kwargs))


def test_image_command_posts_a_file():
    settings = _settings()
    png = _png()

    class _AI:
        async def generate_image(self, prompt, *, user_id):
            assert prompt == "白い猫"
            assert user_id == 9
            return png, "ayako.png"

    class _DB:
        def __init__(self):
            self.saved = None

        async def add_exchange(self, channel_id, user_id, author_name, user_text, assistant_text):
            self.saved = (channel_id, user_id, user_text, assistant_text)

    class _Limiter:
        def check(self, _user_id, _channel_id):
            return SimpleNamespace(allowed=True)

    bot = SimpleNamespace(settings=settings, ai=_AI(), db=_DB(), limiter=_Limiter())
    interaction = SimpleNamespace(
        client=bot,
        user=SimpleNamespace(id=9, display_name="花"),
        channel=_Channel(),
        channel_id=3,
        guild_id=1,
        response=_Response(),
        followup=_Followup(),
    )
    cog = ChatCog(bot)
    asyncio.run(cog.draw._callback(cog, interaction, "白い猫"))
    assert interaction.followup.sent
    content, kwargs = interaction.followup.sent[0]
    assert content == "描いたよ。"
    assert kwargs["file"].filename == "ayako.png"
    assert bot.db.saved[2:] == ("白い猫", "描いたよ。")
    assert "base64" not in bot.db.saved[2]


def test_deliver_channel_attaches_the_file():
    sent = []

    class _Out:
        async def send(self, content=None, **kwargs):
            sent.append((content, kwargs))

    file = discord.File(io.BytesIO(_png()), filename="ayako.png")
    asyncio.run(deliver_channel(_Out(), "描いたよ。", file=file))
    assert sent[0][0] == "描いたよ。"
    assert sent[0][1]["file"].filename == "ayako.png"
