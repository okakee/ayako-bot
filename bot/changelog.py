"""User-facing changelog. Newest entries are first in CHANGELOG.md."""

from dataclasses import dataclass
from pathlib import Path

from bot.helptext import help_text

CHANGELOG_PATH = Path(__file__).resolve().parents[1] / "CHANGELOG.md"

_CAPABILITY_PHRASES = (
    "何ができる",
    "なにができる",
    "できること",
    "できるようになった",
    "アップデート",
    "更新履歴",
    "新機能",
    "最近何が",
    "使い方",
)


@dataclass(frozen=True)
class ChangelogEntry:
    date: str
    bullets: tuple[str, ...]


def parse_changelog(text: str) -> list[ChangelogEntry]:
    entries: list[ChangelogEntry] = []
    date = ""
    bullets: list[str] = []

    def flush() -> None:
        nonlocal date, bullets
        if date:
            entries.append(ChangelogEntry(date, tuple(bullets)))
        date = ""
        bullets = []

    for raw in (text or "").splitlines():
        line = raw.strip()
        if line.startswith("## "):
            flush()
            date = line[3:].strip()
            continue
        if date and line.startswith("- "):
            bullets.append(line[2:].strip())
    flush()
    return entries


def load_changelog(path: Path | None = None) -> list[ChangelogEntry]:
    source = path or CHANGELOG_PATH
    try:
        text = source.read_text(encoding="utf-8")
    except OSError:
        return []
    return parse_changelog(text)


def render_update(entries: list[ChangelogEntry], count: int) -> str:
    picked = entries[: max(count, 0)]
    if not picked:
        return "更新履歴は、まだありません。"
    lines = ["最近の更新です。"]
    for entry in picked:
        lines.append(entry.date)
        lines.extend(f"・{bullet}" for bullet in entry.bullets)
    if len(entries) > len(picked):
        lines.append("続きは !update と数字で見られます。")
    return "\n".join(lines)


def asks_about_capabilities(text: str) -> bool:
    compact = "".join((text or "").split())
    if not compact or len(compact) > 80:
        return False
    if any(word in compact for word in ("調べ", "検索")):
        return False
    return any(phrase in compact for phrase in _CAPABILITY_PHRASES)


def feature_context(
    text: str,
    *,
    enable_image_gen: bool = False,
    enable_recruit: bool = False,
    enable_schedule: bool = False,
    entries: list[ChangelogEntry] | None = None,
) -> str:
    if not asks_about_capabilities(text):
        return ""
    summary = help_text(
        enable_recruit=enable_recruit,
        enable_schedule=enable_schedule,
        enable_image_gen=enable_image_gen,
    )
    recent = render_update(entries if entries is not None else load_changelog(), 3)
    return (
        "これはこのボット自身の機能についての質問です。"
        "下の説明だけを使い、ウェブ検索はしない。"
        "説明に無い機能は、できないと答える。"
        "ボット以外の話題なら、その話題に答えてよい。\n\n"
        + summary
        + "\n\n"
        + recent
    )
