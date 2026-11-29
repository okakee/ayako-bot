from types import SimpleNamespace

import pytest
from openai import APITimeoutError

try:
    import httpx
except ModuleNotFoundError:  # openai 2.x vendors the client as httpx2
    import httpx2 as httpx

from bot.ai import (
    AIError,
    GrokClient,
    append_citations,
    citation_urls,
    search_tools,
)
from bot.config import load_settings
from bot.context import SEARCH_CONDUCT_RULE, apply_search_conduct

ROOT_ENV = {
    "DISCORD_TOKEN": "token",
    "XAI_API_KEY": "key",
    "ALLOWED_GUILD_IDS": "1",
}


def _settings(**overrides):
    env = dict(ROOT_ENV)
    env.update(overrides)
    return load_settings(env)


class _Responses:
    def __init__(self, result):
        self.result = result
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _client(settings, result) -> tuple[GrokClient, _Responses]:
    client = GrokClient(settings)
    responses = _Responses(result)
    client._client = SimpleNamespace(responses=responses)
    return client, responses


def _message(text: str, annotations=None):
    return SimpleNamespace(
        type="message",
        content=[
            SimpleNamespace(
                type="output_text",
                text=text,
                annotations=annotations or [],
            )
        ],
    )


def test_search_tools_follow_the_flags():
    assert search_tools(enable_web_search=True, enable_x_search=True) == [
        {"type": "web_search"},
        {"type": "x_search"},
    ]
    assert search_tools(enable_web_search=True, enable_x_search=False) == [{"type": "web_search"}]
    assert search_tools(enable_web_search=False, enable_x_search=False) == []


def test_request_enables_server_side_search_on_grok_4_7():
    response = SimpleNamespace(
        output_text="PvEで落下バグが報告されている",
        output=[
            SimpleNamespace(type="web_search_call", arguments="RAW TOOL OUTPUT " * 50),
            _message("PvEで落下バグが報告されている"),
        ],
        citations=["https://example.com/tarkov-pve"],
        status="completed",
    )
    client, responses = _client(_settings(XAI_MAX_TOOL_CALLS="4", ENABLE_IMAGE_GEN="false"), response)
    answer = client._complete_blocking([{"role": "user", "content": "調べて"}]).text

    assert responses.kwargs["model"] == "grok-4.7"
    assert responses.kwargs["tools"] == [{"type": "web_search"}, {"type": "x_search"}]
    assert responses.kwargs["max_tool_calls"] == 4
    assert responses.kwargs["extra_body"] == {"max_turns": 4}
    assert responses.kwargs["reasoning"] == {"effort": "low"}
    assert "https://api.x.ai/v1/responses" not in answer
    assert "RAW TOOL OUTPUT" not in answer
    assert answer.startswith("PvEで落下バグが報告されている")
    assert answer.endswith("出典:\nhttps://example.com/tarkov-pve")


def test_flags_off_sends_no_tools():
    response = SimpleNamespace(output_text="知ってる範囲で答えるね", output=[], citations=[], status="completed")
    client, responses = _client(
        _settings(ENABLE_WEB_SEARCH="false", ENABLE_X_SEARCH="false", ENABLE_IMAGE_GEN="false"),
        response,
    )
    answer = client._complete_blocking([{"role": "user", "content": "こんにちは"}]).text
    assert "tools" not in responses.kwargs
    assert "max_tool_calls" not in responses.kwargs
    assert "extra_body" not in responses.kwargs
    assert answer == "知ってる範囲で答えるね"


def test_annotations_are_preferred_and_capped():
    annotations = [
        SimpleNamespace(type="url_citation", url=f"https://example.com/{index}")
        for index in range(8)
    ]
    annotations.append(SimpleNamespace(type="url_citation", url="https://example.com/1"))
    response = SimpleNamespace(
        output=[_message("本文にはURLを書かない", annotations)],
        citations=["https://ignored.example/all-sources"],
        status="completed",
    )
    urls = citation_urls(response)
    assert urls[0] == "https://example.com/0"
    assert "https://ignored.example/all-sources" not in urls
    text = append_citations("本文にはURLを書かない", urls)
    assert text.count("https://") == 5
    assert "https://example.com/5" not in text
    assert "https://example.com/0" in text


def test_citations_already_in_the_answer_are_not_repeated():
    text = append_citations(
        "詳細は https://example.com/a を見て",
        ["https://example.com/a", "not a url", "https://example.com/b"],
    )
    assert text.endswith("出典:\nhttps://example.com/b")
    assert text.count("https://example.com/a") == 1


def test_timeout_is_an_in_character_apology():
    request = httpx.Request("POST", "https://api.x.ai/v1/responses")
    client, _responses = _client(_settings(), APITimeoutError(request))
    with pytest.raises(AIError, match="タイムアウト") as caught:
        client._complete_blocking([{"role": "user", "content": "調べて"}])
    assert "ごめん" in caught.value.user_message


def test_search_conduct_is_appended_in_code_not_the_persona_file():
    assert "今調べる" in SEARCH_CONDUCT_RULE
    assert "あとで" in SEARCH_CONDUCT_RULE
    combined = apply_search_conduct("ファイルの人格")
    assert combined.startswith("ファイルの人格")
    assert combined.endswith(SEARCH_CONDUCT_RULE)
    assert apply_search_conduct(combined) == combined


def test_readme_documents_the_search_switches():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    readme = (root / "README.md").read_text(encoding="utf-8")
    example = (root / ".env.example").read_text(encoding="utf-8")
    guide = (root / "docs" / "ubuntu-setup.md").read_text(encoding="utf-8")
    for name in ("ENABLE_WEB_SEARCH", "ENABLE_X_SEARCH", "XAI_MAX_TOOL_CALLS"):
        assert name in readme
        assert name in example
    assert "アップデート手順" in guide
    assert "sudo systemctl restart ayako" in guide
    assert "sudo -u ayako git -C /opt/ayako-bot pull" in guide
    assert "web_search" in readme
    assert "x_search" in readme
