"""Build the message list sent to the Grok API."""

import re
from dataclasses import dataclass

from bot.text import safe_name

_MENTION_RE_TEMPLATE = r"<@!?{bot_id}>"


@dataclass(frozen=True)
class HistoryTurn:
    role: str
    content: str
    author_name: str | None = None


def strip_bot_mention(content: str, bot_id: int) -> str:
    text = re.sub(_MENTION_RE_TEMPLATE.format(bot_id=bot_id), "", content)
    return re.sub(r"[ \t]+\n", "\n", text).strip()


def trim_history(
    turns: list[HistoryTurn],
    *,
    max_messages: int,
    max_chars: int,
) -> list[HistoryTurn]:
    if max_messages <= 0 or max_chars <= 0:
        return []
    kept = list(turns[-max_messages:])
    total = sum(len(turn.content) for turn in kept)
    while kept and total > max_chars:
        total -= len(kept[0].content)
        kept.pop(0)
    return kept


def format_channel_context(lines: list[tuple[str, str]]) -> str:
    if not lines:
        return ""
    body = "\n".join(f"- {safe_name(name)}: {text}" for name, text in lines)
    return "直近のチャンネルの会話:\n" + body


def build_api_messages(
    *,
    system_prompt: str,
    history: list[HistoryTurn],
    channel_context: str,
    author_name: str,
    user_text: str,
) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for turn in history:
        if turn.role == "assistant":
            messages.append({"role": "assistant", "content": turn.content})
            continue
        speaker = safe_name(turn.author_name)
        messages.append({"role": "user", "content": f"{speaker}: {turn.content}"})
    current_parts: list[str] = []
    if channel_context.strip():
        current_parts.append(channel_context.strip())
    current_parts.append(f"{safe_name(author_name)}: {user_text}")
    messages.append({"role": "user", "content": "\n\n".join(current_parts)})
    return messages
