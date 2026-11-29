"""xAI Responses API client. Server-side search runs inside one request."""

import asyncio
import logging
from collections.abc import Iterable

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI

from bot.config import Settings

log = logging.getLogger(__name__)

_LENGTH_NOTE = "\n\n（長すぎたのでここで切れています。続きが必要なら「続き」と言ってください。）"
_TIMEOUT_MESSAGE = "ごめん、タイムアウトしちゃった。もう一回聞いてくれる？"
_ERROR_MESSAGE = "ごめん、うまく答えられなかった。少ししてからもう一度聞いてね。"
_CONNECTION_MESSAGE = "ごめん、AIサービスに繋がらなかった。少ししてからもう一度聞いてね。"
_EMPTY_MESSAGE = "返信が空でした。もう一度話しかけてください。"
MAX_CITATION_LINKS = 5


class AIError(Exception):
    def __init__(self, user_message: str):
        super().__init__(user_message)
        self.user_message = user_message


def finalize_answer(content: str | None, finish_reason: str | None) -> str:
    if content is None or not content.strip():
        raise AIError(_EMPTY_MESSAGE)
    text = content.strip()
    if finish_reason == "length":
        text += _LENGTH_NOTE
    return text


def search_tools(*, enable_web_search: bool, enable_x_search: bool) -> list[dict[str, str]]:
    tools: list[dict[str, str]] = []
    if enable_web_search:
        tools.append({"type": "web_search"})
    if enable_x_search:
        tools.append({"type": "x_search"})
    return tools


def _get(obj, name: str, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def response_output_text(response) -> str:
    direct = _get(response, "output_text")
    if isinstance(direct, str) and direct.strip():
        return direct
    parts: list[str] = []
    for item in _get(response, "output") or []:
        if _get(item, "type") != "message":
            continue
        content = _get(item, "content")
        if isinstance(content, str):
            parts.append(content)
            continue
        for block in content or []:
            if _get(block, "type") not in (None, "output_text", "text"):
                continue
            text = _get(block, "text")
            if isinstance(text, str):
                parts.append(text)
    return "".join(parts)


def response_was_truncated(response) -> bool:
    if _get(response, "status") != "incomplete":
        return False
    details = _get(response, "incomplete_details")
    return _get(details, "reason") in {"max_output_tokens", "length"}


def citation_urls(response) -> list[str]:
    """URLs the model actually cited, else the response's citation list.

    Server-side tool payloads are not included. Only short URL strings are kept.
    """
    found: list[str] = []
    for item in _get(response, "output") or []:
        if _get(item, "type") != "message":
            continue
        for block in _get(item, "content") or []:
            if isinstance(block, str):
                continue
            for annotation in _get(block, "annotations") or []:
                if _get(annotation, "type") not in (None, "url_citation"):
                    continue
                url = _get(annotation, "url")
                if isinstance(url, str):
                    found.append(url)
    if found:
        return found
    for entry in _get(response, "citations") or []:
        if isinstance(entry, str):
            found.append(entry)
            continue
        url = _get(entry, "url")
        if isinstance(url, str):
            found.append(url)
    return found


def append_citations(text: str, urls: Iterable[str], *, limit: int = MAX_CITATION_LINKS) -> str:
    picked: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        url = (raw or "").strip()
        if not url.startswith(("https://", "http://")):
            continue
        if url in seen or url in text:
            continue
        seen.add(url)
        picked.append(url)
        if len(picked) >= limit:
            break
    if not picked:
        return text
    return text + "\n\n出典:\n" + "\n".join(picked)


class GrokClient:
    def __init__(self, settings: Settings):
        self._settings = settings
        # Sync client, called via asyncio.to_thread. A stuck socket in the async
        # client blocks the loop, so discord.py cannot heartbeat or reconnect.
        self._client = OpenAI(
            api_key=settings.xai_api_key,
            base_url=settings.xai_base_url,
            timeout=settings.xai_timeout_seconds,
            max_retries=1,
        )

    def _request_kwargs(self, messages: list[dict[str, str]]) -> dict:
        settings = self._settings
        kwargs: dict = {
            "model": settings.xai_model,
            "input": messages,
            "max_output_tokens": settings.xai_max_tokens,
            "temperature": settings.xai_temperature,
            "reasoning": {"effort": settings.xai_reasoning_effort},
        }
        tools = search_tools(
            enable_web_search=settings.enable_web_search,
            enable_x_search=settings.enable_x_search,
        )
        if tools:
            kwargs["tools"] = tools
            kwargs["max_tool_calls"] = settings.xai_max_tool_calls
            # xAI caps agent turns separately from the Responses max_tool_calls field.
            kwargs["extra_body"] = {"max_turns": settings.xai_max_tool_calls}
        return kwargs

    def _complete_blocking(self, messages: list[dict[str, str]]) -> str:
        try:
            response = self._client.responses.create(**self._request_kwargs(messages))
        except APITimeoutError:
            log.warning("Grok API timeout")
            raise AIError(_TIMEOUT_MESSAGE) from None
        except APIStatusError as exc:
            log.warning("Grok API status=%s", exc.status_code)
            raise AIError(_ERROR_MESSAGE) from None
        except APIConnectionError:
            log.warning("Grok API connection error")
            raise AIError(_CONNECTION_MESSAGE) from None
        except Exception:
            log.exception("Grok API failed")
            raise AIError(_ERROR_MESSAGE) from None

        text = finalize_answer(
            response_output_text(response),
            "length" if response_was_truncated(response) else "stop",
        )
        return append_citations(text, citation_urls(response))

    async def complete(self, messages: list[dict[str, str]]) -> str:
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._complete_blocking, messages),
                timeout=self._settings.xai_timeout_seconds,
            )
        except TimeoutError:
            log.warning("Grok API exceeded the asyncio timeout")
            raise AIError(_TIMEOUT_MESSAGE) from None
