"""Mention commands such as `@bot !ask`. The bang can be full-width."""

from dataclasses import dataclass

UNKNOWN_COMMAND = "そのコマンドは分かりません。!help で一覧を見られます。"

_ALIASES = {
    "ask": "ask",
    "chat": "chat",
    "reset": "reset",
    "help": "help",
    "ヘルプ": "help",
    "image": "image",
    "画像": "image",
    "update": "update",
    "更新": "update",
    "アップデート": "update",
}


@dataclass(frozen=True)
class TextCommand:
    name: str
    args: str


def parse_text_command(text: str) -> TextCommand | None:
    """A command only when `!` or `！` is the first thing after the mention."""
    body = (text or "").strip()
    if not body or body[0] not in "!！":
        return None
    rest = body[1:].strip()
    if not rest:
        return TextCommand("unknown", "")
    name, _, args = rest.partition(" ")
    # Full-width spaces can sit between the command and its text.
    if not args and "\u3000" in name:
        name, _, args = name.partition("\u3000")
    canonical = _ALIASES.get(name.casefold()) or _ALIASES.get(name)
    if canonical is None:
        return TextCommand("unknown", args.strip())
    return TextCommand(canonical, args.strip())


def reset_scope(args: str) -> str | None:
    key = "".join((args or "").casefold().split())
    if key in {"", "mine", "me", "自分", "自分だけ"}:
        return "mine"
    if key in {"channel", "all", "チャンネル", "チャンネル全体", "全体"}:
        return "channel"
    return None


def update_count(args: str, *, default: int = 3, maximum: int = 10) -> int | None:
    text = (args or "").strip()
    if not text:
        return default
    if not text.isdigit():
        return None
    count = int(text)
    if 1 <= count <= maximum:
        return count
    return None
