"""Build the message list sent to the Grok API."""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from bot.text import clip_units, safe_name

_USER_MENTION_TEMPLATE = r"<@!?{bot_id}>"
_ROLE_MENTION_RE = re.compile(r"<@&(\d+)>")


@dataclass(frozen=True)
class HistoryTurn:
    role: str
    content: str
    author_name: str | None = None


def role_ids_addressing_bot(
    content: str,
    *,
    bot_id: int,
    self_role_id: int | None = None,
    mentioned_roles: Iterable[tuple[int, int | None]] = (),
) -> list[int]:
    """Role mentions that point at this bot's managed integration role.

    ``mentioned_roles`` is ``(role_id, role.tags.bot_id)``. ``self_role_id`` is
    ``guild.self_role.id`` when Discord has cached that role.
    """
    tags_by_id = {role_id: tagged_bot_id for role_id, tagged_bot_id in mentioned_roles}
    found: list[int] = []
    for raw_id in _ROLE_MENTION_RE.findall(content or ""):
        role_id = int(raw_id)
        if role_id in found:
            continue
        if self_role_id is not None and role_id == self_role_id:
            found.append(role_id)
            continue
        if tags_by_id.get(role_id) == bot_id:
            found.append(role_id)
    return found


def managed_role_ids_from_message(message, bot_id: int) -> list[int]:
    guild = getattr(message, "guild", None)
    self_role = getattr(guild, "self_role", None) if guild is not None else None
    self_role_id = getattr(self_role, "id", None)
    mentioned: list[tuple[int, int | None]] = []
    for role in getattr(message, "role_mentions", None) or []:
        tags = getattr(role, "tags", None)
        mentioned.append((role.id, getattr(tags, "bot_id", None)))
    return role_ids_addressing_bot(
        getattr(message, "content", None) or "",
        bot_id=bot_id,
        self_role_id=self_role_id,
        mentioned_roles=mentioned,
    )


def strip_bot_mention(content: str, bot_id: int, role_ids: Iterable[int] | None = None) -> str:
    text = re.sub(_USER_MENTION_TEMPLATE.format(bot_id=bot_id), "", content or "")
    for role_id in role_ids or ():
        text = re.sub(rf"<@&{int(role_id)}>", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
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


# Appended at request time. persona.txt on the server is left unchanged.
SEARCH_CONDUCT_RULE = (
    "調べものについて、あとで調べると約束したり、「今調べる」「確認します」だけで返事を終えたりしない。"
    "検索できるなら、この返事の中で検索して、分かったことまで書いて返す。"
    "検索できない、または分からないときは、できないとはっきり言う。"
    "口調は人格のまま一貫させる。です・ます調の人格なら、返事もあいづちもです・ます調にする。"
    "タメ口の人格なら、です・ますにしない。途中で口調を混ぜない。"
)


def apply_search_conduct(system_prompt: str) -> str:
    prompt = (system_prompt or "").strip()
    if SEARCH_CONDUCT_RULE in prompt:
        return prompt
    if not prompt:
        return SEARCH_CONDUCT_RULE
    return f"{prompt}\n\n{SEARCH_CONDUCT_RULE}"


IMAGE_TOOL_RULE = (
    "絵やイラストを描いてほしいと明確に頼まれたときだけ generate_image を呼ぶ。"
    "呼ぶなら、あとで描くとは言わず、この返事で描く。"
    "質問や調べもの、雑談では呼ばない。"
)


def apply_image_tool_rule(system_prompt: str, *, enabled: bool) -> str:
    prompt = (system_prompt or "").strip()
    if not enabled:
        return prompt
    if IMAGE_TOOL_RULE in prompt:
        return prompt
    if not prompt:
        return IMAGE_TOOL_RULE
    return f"{prompt}\n\n{IMAGE_TOOL_RULE}"


def format_channel_context(lines: list[tuple[str, str]]) -> str:
    if not lines:
        return ""
    body = "\n".join(f"- {safe_name(name)}: {text}" for name, text in lines)
    return (
        "背景。直近のチャンネルの会話。"
        "今の質問に関係するときだけ使う。関係なければ無視する。"
        "答える対象は最後の発言。\n"
        + body
    )


def refers_to_picture(text: str) -> bool:
    """Whether this utterance is about a picture, not a request to draw one."""
    compact = "".join((text or "").split())
    if not compact:
        return False
    tokens = (
        "写真",
        "画像",
        "イラスト",
        "絵",
        "上の",
        "さっき",
        "これ",
        "それ",
        "あれ",
        "何が写",
        "なにが写",
        "何の写真",
        "なにの写真",
    )
    return any(token in compact for token in tokens)


def background_lines(
    lines: list[tuple[int, str, str]],
    *,
    history: list[HistoryTurn],
    reply_id: int | None,
    limit: int,
    max_chars: int,
    per_line: int = 200,
) -> list[tuple[str, str]]:
    """Oldest-first channel lines, with the replied-to message kept and history not repeated.

    ``lines`` is ``(message_id, author_name, text)`` newest first.
    """
    if limit <= 0 or max_chars <= 0:
        return []
    known = {turn.content.strip() for turn in history if (turn.content or "").strip()}
    chosen: list[tuple[int, str, str]] = []
    seen: set[int] = set()

    def take(item: tuple[int, str, str]) -> None:
        message_id, name, text = item
        if message_id in seen:
            return
        clipped = clip_units(text.replace("\n", " ").strip(), per_line)
        if not clipped:
            return
        if clipped in known or any(len(old) >= 24 and (clipped in old or old in clipped) for old in known):
            return
        seen.add(message_id)
        chosen.append((message_id, name, clipped))

    by_id = {item[0]: item for item in lines}
    if reply_id is not None and reply_id in by_id:
        take(by_id[reply_id])
    for item in lines:
        if len(chosen) >= limit:
            break
        take(item)
    chosen.reverse()
    total = 0
    kept: list[tuple[str, str]] = []
    for _message_id, name, text in chosen:
        if total + len(text) > max_chars and kept:
            break
        kept.append((name, text))
        total += len(text)
    return kept


def build_api_messages(
    *,
    system_prompt: str,
    history: list[HistoryTurn],
    channel_context: str,
    author_name: str,
    user_text: str,
    images: list[str] | None = None,
    allow_image_tool: bool = False,
    user_memory: str = "",
    social_context: str = "",
) -> list[dict]:
    system = apply_image_tool_rule(apply_search_conduct(system_prompt), enabled=allow_image_tool)
    if user_memory.strip():
        system = f"{system}\n\n{user_memory.strip()}"
    if social_context.strip():
        system = f"{system}\n\n{social_context.strip()}"
    messages: list[dict] = [{"role": "system", "content": system}]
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
    body = "\n\n".join(current_parts)
    if images:
        content: list[dict] = [{"type": "input_image", "image_url": url} for url in images]
        content.append({"type": "input_text", "text": body})
        messages.append({"role": "user", "content": content})
    else:
        messages.append({"role": "user", "content": body})
    return messages
