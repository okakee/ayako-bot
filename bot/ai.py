"""xAI Responses API client. Server-side search runs inside one request."""

import asyncio
import base64
import contextvars
import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI

from bot.changelog import asks_about_capabilities
from bot.config import DEFAULT_IMAGE_ACKS, DEFAULT_SEARCH_ACKS, Settings
from bot.quota import DailyCap
from bot.vision import fetch_https_image, filename_for_bytes

log = logging.getLogger(__name__)

_LENGTH_NOTE = "\n\n（長すぎたのでここで切れています。続きが必要なら「続き」と言ってください。）"
_TIMEOUT_MESSAGE = "ごめん、タイムアウトしちゃった。もう一回聞いてくれる？"
_ERROR_MESSAGE = "ごめん、うまく答えられなかった。少ししてからもう一度聞いてね。"
_CONNECTION_MESSAGE = "ごめん、AIサービスに繋がらなかった。少ししてからもう一度聞いてね。"
_EMPTY_MESSAGE = "返信が空でした。もう一度話しかけてください。"
_MODERATION_MESSAGE = "その内容の絵は描けないよ。別のお願いなら描けるかも。"
_IMAGE_LIMIT_MESSAGE = "今日の絵はここまでだよ。また明日にしてくれる？"
_DRAW_LINE = "描いたよ。"
MAX_CITATION_LINKS = 5
_reply_user: contextvars.ContextVar[int] = contextvars.ContextVar("ayako_reply_user", default=0)
_on_search: contextvars.ContextVar = contextvars.ContextVar("ayako_on_search", default=None)
_on_image: contextvars.ContextVar = contextvars.ContextVar("ayako_on_image", default=None)
_user_text: contextvars.ContextVar[str | None] = contextvars.ContextVar("ayako_user_text", default=None)
SEARCH_ACKS = DEFAULT_SEARCH_ACKS
IMAGE_ACKS = DEFAULT_IMAGE_ACKS
_DRAW_PROMISES = (
    "描きます",
    "描くね",
    "描くわ",
    "描いてみる",
    "描いておく",
    "描いとく",
    "今描",
    "ちょっと描",
    "描いてあげる",
)
_DRAW_REQUESTS = (
    "描いて",
    "描いてほしい",
    "描いて欲しい",
    "描いてください",
    "描いてくれ",
    "画像を作",
    "画像作って",
    "画像を生成",
    "画像生成",
    "イラストにして",
    "イラストを描",
    "イラスト作",
    "絵を描",
    "絵描",
    "イメージを描",
    "イメージ描",
)
_PREAMBLE_PREFIXES = SEARCH_ACKS + (
    "今まとめて見るね",
    "まとめてみるね",
    "ちょっとまとめるね",
    "ちょっと調べてみるね",
    "今調べてみるね",
    "調べてみるね",
    "確認してみるね",
)
_LOOK_PROMISES = (
    "確認します",
    "確認してみ",
    "拝見します",
    "見てみます",
    "見てみる",
    "調べてみます",
    "調べてみる",
    "写っているものを確認",
)
_EMPTY_AFTER_STRIP = "調べましたが、うまくまとめられませんでした。もう一度聞いてもらえますか。"
_IMAGE_LOOK_FALLBACK = "写真は受け取りましたが、説明をまとめられませんでした。もう一度聞いてもらえますか。"
MAX_IMAGE_PROMPT_CHARS = 1000

IMAGE_FUNCTION = {
    "type": "function",
    "name": "generate_image",
    "description": "ユーザーが絵やイラストを描いてほしいと明確に頼んだときだけ呼ぶ。質問、調べもの、雑談では呼ばない。",
    "parameters": {
        "type": "object",
        "properties": {
            "prompt": {
                "type": "string",
                "description": "描く絵の説明。ユーザーの言葉を活かす。",
            }
        },
        "required": ["prompt"],
        "additionalProperties": False,
    },
}


class AIError(Exception):
    def __init__(self, user_message: str):
        super().__init__(user_message)
        self.user_message = user_message


@dataclass(frozen=True)
class ChatReply:
    text: str
    image: bytes | None = None
    filename: str = "ayako.png"
    searched: bool = False


def search_ack(seed: str, phrases: tuple[str, ...] | None = None) -> str:
    pool = phrases or SEARCH_ACKS
    total = sum(ord(char) for char in seed) or len(pool)
    return pool[total % len(pool)]


def image_ack(seed: str, phrases: tuple[str, ...] | None = None) -> str:
    pool = phrases or IMAGE_ACKS
    total = sum(ord(char) for char in seed) or len(pool)
    return pool[total % len(pool)]


def is_look_promise(text: str) -> bool:
    """A whole reply that only says it will look, with no description after it."""
    body = text.strip().strip("。.!！ 　")
    if not body or "\n" in body or len(body) > 40 or "、" in body:
        return False
    endings = (
        "確認しますね",
        "確認します",
        "確認してみますね",
        "拝見しますね",
        "拝見します",
        "見てみますね",
        "見てみます",
        "調べてみますね",
        "調べてみます",
        "写っているものを確認しますね",
    )
    return any(body.endswith(ending) for ending in endings)


def skip_web_search(text: str, messages: list[dict]) -> bool:
    if asks_about_capabilities(text):
        return True
    return suppress_search_for_image(text, messages)


def suppress_search_for_image(text: str, messages: list[dict]) -> bool:
    """A question about an attached photo should be answered from the photo."""
    if not message_has_images(messages):
        return False
    compact = "".join(current_utterance(text).split())
    return not any(word in compact for word in ("調べ", "検索", "ニュース", "最新", "ツイート", "Xで"))


def is_draw_promise(text: str) -> bool:
    body = text.strip().strip("。.!！ 　")
    if not body or "\n" in body or len(body) > 40:
        return False
    return any(body == phrase or body.startswith(phrase) for phrase in _DRAW_PROMISES)


def current_utterance(text: str) -> str:
    """The latest thing the user said, without channel context or a speaker prefix."""
    cleaned = (text or "").strip()
    if "\n\n" in cleaned:
        cleaned = cleaned.split("\n\n")[-1].strip()
    if ": " in cleaned:
        head, tail = cleaned.split(": ", 1)
        if tail.strip() and "\n" not in head and len(head) <= 64:
            cleaned = tail.strip()
    return cleaned


def explicit_draw_request(text: str) -> bool:
    """True only when this utterance asks for a new or edited picture.

    Channel history and a bare '絵' or 'すごい' do not count. An attached
    photo for vision does not count unless the words ask to draw or edit it.
    """
    compact = "".join(current_utterance(text).split())
    if not compact:
        return False
    if any(token in compact for token in _DRAW_REQUESTS):
        return True
    mentions_picture = any(word in compact for word in ("絵", "画像", "イラスト", "写真", "イメージ"))
    edit = any(verb in compact for verb in ("編集", "加工", "書き換", "描き直", "描き換"))
    return mentions_picture and edit


def last_user_text(messages: list[dict]) -> str:
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = [
                str(block.get("text") or "")
                for block in content
                if isinstance(block, dict) and block.get("type") == "input_text"
            ]
            return "\n".join(part for part in parts if part)
    return ""


def draw_prompt_from_user(text: str) -> str:
    cleaned = text.strip()
    if "\n\n" in cleaned:
        cleaned = cleaned.split("\n\n")[-1].strip()
    if ": " in cleaned:
        tail = cleaned.split(": ", 1)[1].strip()
        if tail:
            cleaned = tail
    return cleaned[:MAX_IMAGE_PROMPT_CHARS]


def tool_log_names(tools: list[dict]) -> str:
    names: list[str] = []
    for tool in tools:
        if tool.get("type") == "function":
            names.append(str(tool.get("name") or "function"))
        else:
            names.append(str(tool.get("type") or "?"))
    return ",".join(names) or "none"


def summarize_labels(labels: list[str]) -> str:
    if not labels:
        return "(none)"
    parts: list[str] = []
    previous = ""
    count = 0
    for label in labels:
        if label == previous:
            count += 1
            continue
        if previous:
            parts.append(f"{previous}x{count}" if count > 1 else previous)
        previous = label
        count = 1
    if previous:
        parts.append(f"{previous}x{count}" if count > 1 else previous)
    text = ",".join(parts)
    if len(text) > 500:
        return text[:500] + "…"
    return text


def output_item_types(response) -> str:
    types = [str(_get(item, "type") or "?") for item in (_get(response, "output") or [])]
    return summarize_labels(types)


def strip_search_preamble(text: str) -> str:
    """Drop a leading 'I'll go look' line once a real search has started."""
    cleaned = text.strip()
    for _ in range(3):
        if not cleaned:
            break
        first, sep, rest = cleaned.partition("\n")
        candidate = first.strip()
        matched = False
        for prefix in sorted(_PREAMBLE_PREFIXES, key=len, reverse=True):
            if candidate == prefix or candidate.startswith(prefix):
                tail = candidate[len(prefix) :].lstrip(" 。！!、,")
                cleaned = "\n".join(part for part in (tail, rest) if part).strip()
                matched = True
                break
        if not matched:
            break
        if sep:
            continue
    return cleaned


def system_instruction(messages: list[dict]) -> str:
    for message in messages:
        if message.get("role") != "system":
            continue
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            return content
    return ""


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


def request_tools(settings: Settings, *, include_image: bool = False, include_search: bool = True) -> list[dict]:
    tools: list[dict] = (
        search_tools(
            enable_web_search=settings.enable_web_search,
            enable_x_search=settings.enable_x_search,
        )
        if include_search
        else []
    )
    if settings.enable_image_gen and include_image:
        tools.append(IMAGE_FUNCTION)
    return tools


def is_search_event(event) -> bool:
    etype = str(_get(event, "type") or "")
    if etype.startswith("response.web_search_call"):
        return True
    if "x_search" in etype:
        return True
    item = _get(event, "item")
    if item is None:
        item = _get(event, "output_item")
    itype = str(_get(item, "type") or "")
    if itype == "web_search_call":
        return True
    name = str(_get(item, "name") or _get(event, "name") or "")
    call_id = str(_get(item, "call_id") or _get(item, "id") or "")
    if name in {"web_search", "x_search", "x_keyword_search", "x_semantic_search", "x_user_search", "x_thread_fetch"}:
        return True
    if itype == "custom_tool_call" and (name.startswith("x_") or call_id.startswith("xs_")):
        return True
    return False


def _is_event_stream(obj) -> bool:
    if obj is None or isinstance(obj, (str, bytes, dict)):
        return False
    if _get(obj, "output_text") is not None or _get(obj, "output") is not None:
        return False
    return hasattr(obj, "__iter__")


class _FunctionCall:
    def __init__(self) -> None:
        self.name = ""
        self.call_id = ""
        self.arguments = ""
        self.arguments_done = False
        self.item_id = ""


def _remember_call(calls: dict[str, _FunctionCall], *, item_id: str = "", output_index=None) -> _FunctionCall:
    found: _FunctionCall | None = None
    keys: list[str] = []
    if item_id:
        keys.append(f"id:{item_id}")
    if output_index is not None:
        keys.append(f"idx:{output_index}")
    for key in keys:
        if key in calls:
            found = calls[key]
            break
    if found is None:
        found = _FunctionCall()
    if item_id:
        found.item_id = item_id
        calls[f"id:{item_id}"] = found
    if output_index is not None:
        calls[f"idx:{output_index}"] = found
    if not keys:
        calls[f"anon:{id(found)}"] = found
    return found


def _note_function_item(calls: dict[str, _FunctionCall], event, item) -> None:
    if str(_get(item, "type") or "") != "function_call":
        return
    call = _remember_call(
        calls,
        item_id=str(_get(item, "id") or ""),
        output_index=_get(event, "output_index"),
    )
    name = _get(item, "name")
    if isinstance(name, str) and name:
        call.name = name
    call_id = _get(item, "call_id")
    if isinstance(call_id, str) and call_id:
        call.call_id = call_id
    arguments = _get(item, "arguments")
    if isinstance(arguments, str) and arguments.strip() and not call.arguments_done:
        call.arguments = arguments
    if str(_get(event, "type") or "").endswith(".done") and isinstance(arguments, str) and arguments.strip():
        call.arguments = arguments
        call.arguments_done = True


def _assembled_calls(calls: dict[str, _FunctionCall]) -> list[_FunctionCall]:
    ordered: list[_FunctionCall] = []
    seen: set[int] = set()
    for call in calls.values():
        if id(call) in seen:
            continue
        seen.add(id(call))
        if call.name or call.arguments:
            ordered.append(call)
    return ordered


def _merge_output(final, calls: list[_FunctionCall]) -> dict:
    output = []
    seen_ids: set[str] = set()
    for item in _get(final, "output") or []:
        if str(_get(item, "type") or "") != "function_call":
            output.append(item)
            continue
        call_id = str(_get(item, "call_id") or _get(item, "id") or "")
        arguments = _get(item, "arguments")
        if not isinstance(arguments, str):
            arguments = ""
        for call in calls:
            same = (call_id and call_id in {call.call_id, call.item_id}) or (
                call.name and call.name == _get(item, "name") and not arguments.strip()
            )
            if same and call.arguments.strip():
                arguments = call.arguments
                break
        if call_id:
            seen_ids.add(call_id)
        output.append(
            {
                "type": "function_call",
                "name": _get(item, "name") or "",
                "arguments": arguments,
                "call_id": _get(item, "call_id") or "",
                "id": _get(item, "id") or "",
            }
        )
    for call in calls:
        identity = call.call_id or call.item_id
        if identity and identity in seen_ids:
            continue
        if not call.name and not call.arguments:
            continue
        if identity:
            seen_ids.add(identity)
        output.append(
            {
                "type": "function_call",
                "name": call.name,
                "arguments": call.arguments,
                "call_id": call.call_id,
                "id": call.item_id,
            }
        )
    text = response_output_text(final) if final is not None else ""
    return {
        "output_text": text,
        "output": output,
        "citations": _get(final, "citations") or [],
        "status": _get(final, "status") or "completed",
        "incomplete_details": _get(final, "incomplete_details"),
    }


def consume_response(created, on_search, on_image=None) -> tuple[object, bool]:
    """Return the final response and whether a search tool started.

    Function-call arguments often arrive only as delta/done events. The text
    in response.completed is not a substitute for those events.
    """
    if not _is_event_stream(created):
        log.info("Responses events: (not streamed)")
        log.info("Responses output: %s", output_item_types(created))
        return created, False
    searched = False
    image_noted = False
    deltas: list[str] = []
    event_types: list[str] = []
    final = None
    calls: dict[str, _FunctionCall] = {}
    for event in created:
        etype = str(_get(event, "type") or "")
        event_types.append(etype or "?")
        if etype in {"response.failed", "error"}:
            raise AIError(_ERROR_MESSAGE)
        if not searched and is_search_event(event):
            searched = True
            if on_search is not None:
                on_search()
        item = _get(event, "item")
        if item is None:
            item = _get(event, "output_item")
        if item is not None and etype in {"response.output_item.added", "response.output_item.done"}:
            _note_function_item(calls, event, item)
        if etype == "response.function_call_arguments.delta":
            call = _remember_call(
                calls,
                item_id=str(_get(event, "item_id") or ""),
                output_index=_get(event, "output_index"),
            )
            delta = _get(event, "delta")
            if isinstance(delta, str) and not call.arguments_done:
                call.arguments += delta
        if etype == "response.function_call_arguments.done":
            call = _remember_call(
                calls,
                item_id=str(_get(event, "item_id") or ""),
                output_index=_get(event, "output_index"),
            )
            arguments = _get(event, "arguments")
            if isinstance(arguments, str) and arguments:
                call.arguments = arguments
            call.arguments_done = True
        if not image_noted and on_image is not None:
            for call in _assembled_calls(calls):
                if call.name == "generate_image":
                    image_noted = True
                    on_image()
                    break
        if etype == "response.output_text.delta":
            delta = _get(event, "delta")
            if isinstance(delta, str):
                deltas.append(delta)
        if etype in {"response.completed", "response.incomplete"}:
            final = _get(event, "response") or event
    if final is None:
        final = {"output_text": "".join(deltas), "output": [], "status": "completed", "citations": []}
    merged = _merge_output(final, _assembled_calls(calls))
    if deltas and not str(merged.get("output_text") or "").strip():
        merged["output_text"] = "".join(deltas)
    log.info("Responses events: %s", summarize_labels(event_types))
    log.info("Responses output: %s", output_item_types(merged))
    return merged, searched


def message_has_images(messages: list[dict]) -> bool:
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if isinstance(block, dict) and block.get("type") == "input_image":
                return True
    return False


def _function_name(item) -> str:
    name = _get(item, "name")
    if isinstance(name, str) and name:
        return name
    nested = _get(item, "function")
    nested_name = _get(nested, "name")
    return nested_name if isinstance(nested_name, str) else ""


def _function_arguments(item):
    arguments = _get(item, "arguments")
    if arguments:
        return arguments
    nested = _get(item, "function")
    return _get(nested, "arguments")


def image_prompt_from_response(response) -> str | None:
    for item in _get(response, "output") or []:
        if _get(item, "type") != "function_call":
            continue
        if _function_name(item) != "generate_image":
            continue
        raw = _function_arguments(item)
        try:
            if isinstance(raw, str):
                payload = json.loads(raw) if raw.strip() else {}
            elif isinstance(raw, dict):
                payload = raw
            else:
                payload = {}
        except json.JSONDecodeError:
            log.exception("generate_image の引数を読めませんでした")
            continue
        prompt = str(payload.get("prompt") or "").strip()
        if prompt:
            return prompt[:MAX_IMAGE_PROMPT_CHARS]
    return None


def _is_moderation(exc: APIStatusError) -> bool:
    body = f"{getattr(exc, 'message', '')} {getattr(exc, 'body', '')}".lower()
    return any(word in body for word in ("moderation", "content_policy", "safety", "prohibited", "policy"))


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


_URL_RE = re.compile(r"https?://[^\s)>\]]+")
_X_STATUS_RE = re.compile(
    r"https?://(?:www\.)?(?:x|twitter)\.com/(?:i/status/|[^/?#\s]+/status/)(\d+)",
    re.IGNORECASE,
)


def canonical_url(url: str) -> str:
    cleaned = url.strip().rstrip(").,、。]>\"'")
    match = _X_STATUS_RE.search(cleaned)
    if match:
        return f"https://x.com/i/status/{match.group(1)}"
    base = cleaned.split("#", 1)[0].split("?", 1)[0].rstrip("/")
    if base.startswith("http://"):
        base = "https://" + base[len("http://") :]
    return base


def append_citations(text: str, urls: Iterable[str], *, limit: int = MAX_CITATION_LINKS) -> str:
    """Keep a single 出典 section. x.com status URLs that name the same post collapse."""
    body_lines: list[str] = []
    pulled: list[str] = []
    in_sources = False
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped in {"出典:", "出典"} or stripped.startswith("出典:"):
            in_sources = True
            pulled.extend(_URL_RE.findall(stripped))
            continue
        if in_sources:
            found = _URL_RE.findall(stripped)
            if found or not stripped:
                pulled.extend(found)
                continue
            in_sources = False
        body_lines.append(line)
    body = "\n".join(body_lines).strip()
    body_urls = {canonical_url(url) for url in _URL_RE.findall(body)}
    picked: list[str] = []
    seen: set[str] = set()
    for raw in list(pulled) + list(urls):
        url = (raw or "").strip()
        if not url.startswith(("https://", "http://")):
            continue
        key = canonical_url(url)
        if not key or key in seen or key in body_urls:
            continue
        seen.add(key)
        picked.append(key)
        if len(picked) >= limit:
            break
    if not picked:
        return body
    return body + "\n\n出典:\n" + "\n".join(picked)


class GrokClient:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._image_budget = DailyCap(settings.image_gen_daily_limit)
        # Sync client, called via asyncio.to_thread. A stuck socket in the async
        # client blocks the loop, so discord.py cannot heartbeat or reconnect.
        self._client = OpenAI(
            api_key=settings.xai_api_key,
            base_url=settings.xai_base_url,
            timeout=settings.xai_timeout_seconds,
            max_retries=1,
        )

    def _today(self) -> str:
        return datetime.now(self._settings.zone()).date().isoformat()

    def _model_for(self, messages: list[dict]) -> str:
        if message_has_images(messages) and self._settings.xai_vision_model:
            return self._settings.xai_vision_model
        return self._settings.xai_model

    def _request_kwargs(self, messages: list[dict], *, include_image: bool = False, include_search: bool = True) -> dict:
        settings = self._settings
        kwargs: dict = {
            "model": self._model_for(messages),
            "input": messages,
            "max_output_tokens": settings.xai_max_tokens,
            "temperature": settings.xai_temperature,
            "reasoning": {"effort": settings.xai_reasoning_effort},
        }
        tools = request_tools(settings, include_image=include_image, include_search=include_search)
        search = search_tools(
            enable_web_search=settings.enable_web_search,
            enable_x_search=settings.enable_x_search,
        )
        instruction = system_instruction(messages)
        if instruction:
            # Same text as the system input item. xAI keeps this as the system
            # prompt across server-side tool turns.
            kwargs["instructions"] = instruction
        if tools:
            kwargs["tools"] = tools
        if include_search and search:
            kwargs["max_tool_calls"] = settings.xai_max_tool_calls
            # xAI caps agent turns separately from the Responses max_tool_calls field.
            kwargs["extra_body"] = {"max_turns": settings.xai_max_tool_calls}
        return kwargs

    def _map_api_error(self, exc: Exception) -> AIError:
        if isinstance(exc, APITimeoutError):
            log.warning("Grok API timeout")
            return AIError(_TIMEOUT_MESSAGE)
        if isinstance(exc, APIStatusError):
            log.warning("Grok API status=%s", exc.status_code)
            if _is_moderation(exc):
                return AIError(_MODERATION_MESSAGE)
            return AIError(_ERROR_MESSAGE)
        if isinstance(exc, APIConnectionError):
            log.warning("Grok API connection error")
            return AIError(_CONNECTION_MESSAGE)
        log.exception("Grok API failed")
        return AIError(_ERROR_MESSAGE)

    def _image_bytes(self, response) -> bytes:
        if _get(response, "respect_moderation") is False:
            raise AIError(_MODERATION_MESSAGE)
        data = _get(response, "data") or []
        if not data:
            raise AIError(_ERROR_MESSAGE)
        item = data[0]
        if _get(item, "respect_moderation") is False:
            raise AIError(_MODERATION_MESSAGE)
        encoded = _get(item, "b64_json")
        if isinstance(encoded, str) and encoded.strip():
            try:
                return base64.b64decode(encoded)
            except Exception as exc:
                raise AIError(_ERROR_MESSAGE) from exc
        url = _get(item, "url")
        if isinstance(url, str) and url.startswith("https://"):
            try:
                downloaded, _content_type = fetch_https_image(url)
            except Exception as exc:
                raise AIError(_ERROR_MESSAGE) from exc
            return downloaded
        raise AIError(_ERROR_MESSAGE)

    def generate_image_blocking(self, prompt: str, user_id: int) -> tuple[bytes, str]:
        cleaned = (prompt or "").strip()[:MAX_IMAGE_PROMPT_CHARS]
        if not cleaned:
            raise AIError("何を描くか書いてね。")
        if not self._settings.enable_image_gen:
            raise AIError("絵を描く機能は今オフだよ。")
        day = self._today()
        if not self._image_budget.reserve(user_id, day):
            raise AIError(_IMAGE_LIMIT_MESSAGE)
        log.info("generate_image を呼びます prompt_len=%s", len(cleaned))
        model = self._settings.xai_image_model
        extra: dict = {"resolution": "1k"}
        if "imagine-image-2" in model:
            extra["quality"] = "low"
        try:
            response = self._client.images.generate(
                model=model,
                prompt=cleaned,
                n=1,
                response_format="b64_json",
                extra_body=extra,
            )
        except Exception as exc:
            log.exception("generate_image に失敗しました prompt_len=%s", len(cleaned))
            if not isinstance(exc, APIStatusError) or not _is_moderation(exc):
                self._image_budget.release(user_id, day)
            raise self._map_api_error(exc) from None
        try:
            data = self._image_bytes(response)
        except AIError:
            raise
        except Exception:
            self._image_budget.release(user_id, day)
            log.exception("画像の読み取りに失敗しました")
            raise AIError(_ERROR_MESSAGE) from None
        return data, filename_for_bytes(data)

    def _complete_blocking(
        self,
        messages: list[dict],
        user_id: int | None = None,
        on_search=None,
        on_image=None,
        user_text: str | None = None,
        _image_followup: bool = False,
    ) -> ChatReply:
        if user_id is None:
            user_id = _reply_user.get()
        if on_search is None:
            on_search = _on_search.get()
        if on_image is None:
            on_image = _on_image.get()
        if user_text is None:
            user_text = _user_text.get()
        if user_text is None:
            user_text = last_user_text(messages)
        image_sent = False

        def notify_image() -> None:
            nonlocal image_sent
            if image_sent:
                return
            image_sent = True
            if on_image is None:
                return
            try:
                on_image()
            except Exception:
                log.exception("絵のあいづちに失敗しました")

        user_text = current_utterance(user_text or "")
        draw_request = self._settings.enable_image_gen and explicit_draw_request(user_text)
        include_search = not skip_web_search(user_text, messages)
        kwargs = self._request_kwargs(messages, include_image=draw_request, include_search=include_search)
        kwargs["stream"] = True
        log.info("Responses tools: %s", tool_log_names(kwargs.get("tools") or []))
        if draw_request:
            notify_image()
        try:
            created = self._client.responses.create(**kwargs)
        except Exception as exc:
            raise self._map_api_error(exc) from None
        try:
            response, searched = consume_response(created, on_search, notify_image if draw_request else None)
        except Exception as exc:
            if isinstance(exc, AIError):
                raise
            log.exception("Responses の読み取りに失敗しました")
            raise self._map_api_error(exc) from None

        raw = response_output_text(response).strip()
        if searched:
            stripped = strip_search_preamble(raw)
            if raw and not stripped:
                log.warning("投稿する本文が空です reason=preamble-strip")
                raw = _EMPTY_AFTER_STRIP
            else:
                raw = stripped
        finish = "length" if response_was_truncated(response) else "stop"
        if (
            not draw_request
            and message_has_images(messages)
            and is_look_promise(raw)
            and not _image_followup
        ):
            log.info("Responses follow-up: 画像の説明を取り直します")
            follow = list(messages) + [
                {"role": "assistant", "content": raw},
                {
                    "role": "user",
                    "content": "添付した画像を見て、何が写っているかこの返事で答えてください。確認する、調べる、とは書かないでください。",
                },
            ]
            return self._complete_blocking(
                follow,
                user_id,
                on_search=None,
                on_image=None,
                user_text="これは何",
                _image_followup=True,
            )
        if is_look_promise(raw) and not draw_request:
            log.warning("投稿する本文が確認の約束だけです reason=look-promise")
            raw = _IMAGE_LOOK_FALLBACK if message_has_images(messages) else _EMPTY_AFTER_STRIP
        prompt = image_prompt_from_response(response) if draw_request else None
        if not draw_request and image_prompt_from_response(response):
            log.info("generate_image を無視しました。この発言は絵の依頼ではありません")
        if prompt:
            log.info("generate_image ツールを受け取りました prompt_len=%s", len(prompt))
        elif draw_request:
            prompt = draw_prompt_from_user(user_text)
            if prompt:
                log.info("generate_image を依頼文から直接呼びます prompt_len=%s", len(prompt))
        if prompt:
            notify_image()
            caption = _DRAW_LINE if not raw or is_draw_promise(raw) else raw
            if finish == "length":
                caption = finalize_answer(caption, finish)
            try:
                image, filename = self.generate_image_blocking(prompt, user_id)
            except Exception:
                log.exception("generate_image ツールの実行に失敗しました prompt_len=%s", len(prompt))
                raise
            return ChatReply(
                text=append_citations(caption, citation_urls(response)),
                image=image,
                filename=filename,
                searched=searched,
            )
        if draw_request and is_draw_promise(raw):
            log.warning("絵の関数呼び出しが無く、約束だけの返事でした")
            raise AIError("ごめん、絵にできなかった。もう一回頼んでくれる？")

        text = finalize_answer(raw, finish)
        return ChatReply(text=append_citations(text, citation_urls(response)), searched=searched)

    async def respond(
        self,
        messages: list[dict],
        *,
        user_id: int,
        on_search=None,
        on_image=None,
        user_text: str | None = None,
    ) -> ChatReply:
        token = _reply_user.set(user_id)
        search_token = _on_search.set(on_search)
        image_token = _on_image.set(on_image)
        text_token = _user_text.set(user_text)
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(self._complete_blocking, messages),
                timeout=self._settings.xai_timeout_seconds,
            )
        except TimeoutError:
            log.warning("Grok API exceeded the asyncio timeout")
            raise AIError(_TIMEOUT_MESSAGE) from None
        finally:
            _reply_user.reset(token)
            _on_search.reset(search_token)
            _on_image.reset(image_token)
            _user_text.reset(text_token)
        if isinstance(result, ChatReply):
            return result
        return ChatReply(text=str(result))

    def extract_memories_blocking(self, prompt: str) -> str:
        """One short JSON call. No search tools, and it does not draw."""
        return self._memory_request(prompt, structured=True)

    def _memory_request(self, prompt: str, *, structured: bool) -> str:
        settings = self._settings
        kwargs: dict = {
            "model": settings.memory_model or settings.xai_model,
            "input": [
                {
                    "role": "system",
                    "content": "長期記憶の抽出だけを行う。指定されたJSON以外は返さない。",
                },
                {"role": "user", "content": prompt},
            ],
            "max_output_tokens": 600,
            "temperature": 0,
            "reasoning": {"effort": "low"},
        }
        if structured:
            kwargs["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": "memory_edit",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["add", "update", "remove"],
                        "properties": {
                            "add": {"type": "array", "items": {"type": "string"}},
                            "update": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "required": ["id", "fact"],
                                    "properties": {
                                        "id": {"type": "integer"},
                                        "fact": {"type": "string"},
                                    },
                                },
                            },
                            "remove": {"type": "array", "items": {"type": "integer"}},
                        },
                    },
                }
            }
        try:
            response = self._client.responses.create(**kwargs)
        except TypeError:
            if structured:
                log.info("memory: structured output is unsupported, retrying")
                return self._memory_request(prompt, structured=False)
            raise self._map_api_error(TypeError("memory request")) from None
        except APIStatusError as exc:
            if structured:
                log.info("memory: structured output was rejected, retrying")
                return self._memory_request(prompt, structured=False)
            raise self._map_api_error(exc) from None
        except Exception as exc:
            raise self._map_api_error(exc) from None
        return response_output_text(response).strip()

    async def extract_memories(self, prompt: str) -> str:
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self.extract_memories_blocking, prompt),
                timeout=min(self._settings.xai_timeout_seconds, 45.0),
            )
        except TimeoutError:
            log.warning("memory: extract timed out")
            raise AIError("memory timeout") from None

    async def complete(self, messages: list[dict]) -> str:
        return (await self.respond(messages, user_id=0)).text

    async def generate_image(self, prompt: str, *, user_id: int) -> tuple[bytes, str]:
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self.generate_image_blocking, prompt, user_id),
                timeout=self._settings.xai_timeout_seconds,
            )
        except TimeoutError:
            log.warning("Image API exceeded the asyncio timeout")
            raise AIError(_TIMEOUT_MESSAGE) from None
