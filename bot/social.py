"""Light Discord context: nickname, presence, reactions, emoji, and threads.

Privileged data is included only when the matching intent flag is on.
"""

import zlib
from dataclasses import dataclass

import discord

from bot.ai import explicit_draw_request

ADD_REACTION_FALLBACK = {
    "❤️": "どういたしまして。",
    "😂": "ふふ。",
    "👍": "了解です。",
}

_THANKS = {
    "ありがとう",
    "ありがとうございます",
    "ありがと",
    "ありがとね",
    "あざす",
    "あざます",
    "あざ",
    "サンキュー",
    "さんきゅー",
    "さんきゅ",
    "thanks",
    "thankyou",
    "thx",
    "ty",
}
_LAUGH = {"笑", "ww", "www", "wwww", "wwwww", "草", "ワロタ", "わろた", "lol", "lmao"}
_OK = {
    "了解",
    "了解です",
    "りょうかい",
    "り",
    "おけ",
    "おk",
    "ok",
    "okay",
    "わかった",
    "なるほど",
    "なるほどです",
    "うん",
    "うんうん",
    "いいね",
    "おつかれ",
    "おつかれさま",
    "おつかれさまです",
    "お疲れ様",
    "お疲れ様です",
    "乙",
}
_PRAISE = {"すごい", "すごいね", "かわいい", "かわいいね", "最高", "神", "好き", "助かる", "ナイス", "えらい"}
_QUESTION_MARKS = ("?", "？")
_QUESTION_WORDS = ("教えて", "どういう", "どうして", "なぜ", "誰", "どれ", "どこ", "いつ", "何")


@dataclass(frozen=True)
class ReactionPlan:
    emoji: str
    only: bool


def intent_log_line(
    *,
    members: bool,
    presences: bool,
    reactions: bool,
    custom_emoji: bool,
) -> str:
    def flag(value: bool) -> str:
        return "on" if value else "off"

    return (
        "インテント: message_content=on "
        f"members={flag(members)} presence={flag(presences)} "
        f"reactions={flag(reactions)} custom_emoji={flag(custom_emoji)}"
    )


def privileged_intent_message(*, members: bool, presences: bool) -> str:
    needed = ["Message Content Intent"]
    if members:
        needed.append("Server Members Intent")
    if presences:
        needed.append("Presence Intent")
    switches = "、".join(needed)
    optional = (
        "Server Members Intent と Presence Intent は、.env の "
        "DISCORD_MEMBERS_INTENT と DISCORD_PRESENCE_INTENT が true のときだけ必要です。"
        "初期値は false です。Portal をオンにできないときは、その2つを false に戻してください。"
    )
    return (
        "特権インテントが拒否されました。Developer Portal の Bot で "
        f"{switches} をオンにし、Save Changes を押してから再起動してください。{optional}"
    )


def configure_intents(intents, *, members: bool, presences: bool) -> None:
    intents.message_content = True
    intents.members = bool(members)
    intents.presences = bool(presences)


def polite_name(name: str) -> str:
    cleaned = " ".join((name or "").split()).strip()
    if not cleaned:
        return ""
    if cleaned.endswith("さん"):
        return cleaned
    return f"{cleaned}さん"


def format_member_background(*, display_name: str, roles: list[str], joined_on: str) -> str:
    name = polite_name(display_name)
    role_names = [role.strip() for role in roles if role and role.strip() and role.strip() != "@everyone"][:5]
    if not name and not role_names and not joined_on:
        return ""
    parts = ["この人のサーバー上の情報。"]
    if name:
        parts.append(f"呼びかけるときは{name}で自然に。毎回名前は呼ばなくてよい。")
    if role_names:
        parts.append("ロール: " + "、".join(role_names) + "。聞かれない限りロール名は読み上げない。")
    if joined_on:
        parts.append(f"サーバー参加日: {joined_on}。必要なときだけ触れる。")
    return "".join(parts)


def describe_activity(activity) -> str:
    kind = getattr(getattr(activity, "type", None), "name", "") or ""
    name = (getattr(activity, "name", None) or "").strip()
    state = (getattr(activity, "state", None) or "").strip()
    details = (getattr(activity, "details", None) or "").strip()
    title = (getattr(activity, "title", None) or "").strip()
    if kind == "playing" and name and name != "Custom Status":
        return f"{name} をプレイ中"
    if kind == "listening":
        track = title or details or state
        base = name or "音楽"
        if track and track != base:
            return f"{base} で {track} を聴いている"
        return f"{base} を聴いている"
    if kind == "watching" and name:
        return f"{name} を視聴中"
    if kind == "competing" and name:
        return f"{name} で対戦中"
    if kind == "streaming" and name:
        return f"{name} を配信中"
    if kind == "custom":
        text = state or (name if name and name != "Custom Status" else "")
        if text:
            return f"ステータス: {text}"
    return ""


def format_presence_background(lines: list[str]) -> str:
    kept = [line.strip() for line in lines if line and line.strip()][:3]
    if not kept:
        return ""
    return (
        "この人の今の状態: "
        + "、".join(kept)
        + "。関係するときだけ軽く触れる。他の人の状態には触れない。"
    )


def format_emoji_hint(emojis: list[tuple[str, str]], stickers: list[str] | None = None) -> str:
    lines: list[str] = []
    shown = [(token, name) for token, name in emojis if token and name][:15]
    if shown:
        lines.append(
            "このサーバーのカスタム絵文字。本当に合うときだけ1つ、次の形のまま本文に入れる。毎回は付けない。\n"
            + " ".join(token for token, _name in shown)
        )
    names = [name.strip() for name in (stickers or []) if name and name.strip()][:8]
    if names:
        lines.append("このサーバーのスタンプ: " + "、".join(names) + "。名前を列挙しない。")
    return "\n".join(lines)


def thread_background(*, name: str, parent_name: str, private: bool) -> str:
    kind = "非公開スレッド" if private else "スレッド"
    title = name.strip() or "スレッド"
    parent = f"親チャンネルは{parent_name.strip()}。" if parent_name.strip() else ""
    return (
        f"今の会話は{kind}「{title}」の中。{parent}"
        "履歴も返事もこのスレッドだけを使う。親チャンネルには書かない。"
    )


def channel_for_history(channel):
    """A thread keeps its own history. The parent channel is a different conversation."""
    return channel


def is_thread_channel(channel) -> bool:
    if channel is None:
        return False
    if getattr(channel, "is_thread", False):
        return True
    return isinstance(channel, discord.Thread)


def thread_is_private(channel) -> bool:
    if getattr(channel, "type_name", "") == "private":
        return True
    kind = getattr(channel, "type", None)
    return getattr(kind, "name", "") == "private_thread"


def role_names(member) -> list[str]:
    names: list[str] = []
    for role in getattr(member, "roles", None) or []:
        name = getattr(role, "name", "") or ""
        if not name or name == "@everyone":
            continue
        names.append(name)
        if len(names) >= 5:
            break
    return names


def joined_on(member) -> str:
    joined = getattr(member, "joined_at", None)
    if joined is None:
        return ""
    try:
        return joined.strftime("%Y-%m-%d")
    except Exception:
        return ""


def activity_lines(member) -> list[str]:
    lines: list[str] = []
    for activity in getattr(member, "activities", None) or []:
        line = describe_activity(activity)
        if not line:
            continue
        lines.append(line)
        if len(lines) >= 3:
            break
    return lines


def emoji_pairs(guild, *, limit: int = 15) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for emoji in list(getattr(guild, "emojis", None) or [])[: limit * 2]:
        if getattr(emoji, "available", True) is False:
            continue
        name = getattr(emoji, "name", "") or ""
        emoji_id = getattr(emoji, "id", None)
        if not name or emoji_id is None:
            continue
        token = f"<a:{name}:{emoji_id}>" if getattr(emoji, "animated", False) else f"<:{name}:{emoji_id}>"
        pairs.append((token, name))
        if len(pairs) >= limit:
            break
    return pairs


def sticker_names(source, *, limit: int = 8) -> list[str]:
    names: list[str] = []
    for sticker in list(source or [])[:limit]:
        name = getattr(sticker, "name", "") or ""
        if isinstance(sticker, str):
            name = sticker
        if name:
            names.append(name)
    return names[:limit]


def message_sticker_note(stickers) -> str:
    names = sticker_names(stickers, limit=4)
    if not names:
        return ""
    return "スタンプ: " + "、".join(names)


def social_background(
    *,
    members_enabled: bool,
    presence_enabled: bool,
    emoji_enabled: bool,
    author,
    guild,
    channel,
    stickers=None,
) -> str:
    parts: list[str] = []
    if members_enabled and author is not None:
        member_text = format_member_background(
            display_name=getattr(author, "display_name", "") or getattr(author, "name", ""),
            roles=role_names(author),
            joined_on=joined_on(author),
        )
        if member_text:
            parts.append(member_text)
    if presence_enabled and author is not None:
        presence_text = format_presence_background(activity_lines(author))
        if presence_text:
            parts.append(presence_text)
    if emoji_enabled and guild is not None:
        hint = format_emoji_hint(emoji_pairs(guild), sticker_names(getattr(guild, "stickers", None)))
        if hint:
            parts.append(hint)
    incoming = message_sticker_note(stickers)
    if incoming:
        parts.append(incoming)
    if is_thread_channel(channel):
        parent = getattr(channel, "parent", None)
        parts.append(
            thread_background(
                name=getattr(channel, "name", "") or "",
                parent_name=getattr(parent, "name", "") or "",
                private=thread_is_private(channel),
            )
        )
    return "\n\n".join(parts)


def _compact(text: str) -> str:
    folded = (text or "").casefold().replace("ｗ", "w")
    return "".join(folded.split()).strip("。．.！!？?〜~、,")


def is_direct_question(text: str) -> bool:
    raw = text or ""
    if any(mark in raw for mark in _QUESTION_MARKS):
        return True
    compact = _compact(raw)
    if any(word in compact for word in _QUESTION_WORDS):
        return True
    return compact.endswith("かな") or compact.endswith("ですか")


def reaction_for(text: str) -> ReactionPlan | None:
    """A full reply is unnecessary only for a short acknowledgement with no question."""
    raw = (text or "").strip()
    if not raw or is_direct_question(raw) or explicit_draw_request(raw):
        return None
    compact = _compact(raw)
    if not compact or len(compact) > 24:
        return None
    if compact in _THANKS:
        return ReactionPlan("❤️", only=True)
    if compact in _LAUGH:
        return ReactionPlan("😂", only=True)
    if compact in _OK:
        return ReactionPlan("👍", only=True)
    if compact in _PRAISE and zlib.crc32(compact.encode()) % 3 == 0:
        return ReactionPlan("👍", only=False)
    return None


def reaction_fallback(emoji: str) -> str:
    return ADD_REACTION_FALLBACK.get(emoji, "了解です。")
