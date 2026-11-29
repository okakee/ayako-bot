"""Recruitment rules. Discord-free so they can be tested on their own."""

from dataclasses import dataclass, field
from datetime import datetime, timezone

from bot.logic.errors import ActionError
from bot.text import clip_units, discord_len, safe_name, take_prefix
from bot.timeparse import format_local
from zoneinfo import ZoneInfo

OPEN = "open"
CLOSED = "closed"


@dataclass
class Participant:
    user_id: int
    display_name: str
    joined_at: str = ""


@dataclass
class Recruitment:
    guild_id: int
    channel_id: int
    host_id: int
    game: str
    needed: int
    start_at: datetime
    notes: str = ""
    status: str = OPEN
    reminded: bool = False
    participants: list[Participant] = field(default_factory=list)
    id: int | None = None
    message_id: int | None = None
    created_at: datetime | None = None


def new_recruitment(
    *,
    guild_id: int,
    channel_id: int,
    host_id: int,
    host_name: str,
    game: str,
    needed: int,
    start_at: datetime,
    notes: str = "",
    now: datetime | None = None,
    joined_at: str | None = None,
) -> Recruitment:
    title = game.strip()
    if not title:
        raise ActionError("名前を入力してください。", "invalid")
    if len(title) > 80:
        raise ActionError("名前は80文字以内にしてください。", "invalid")
    if needed < 2 or needed > 30:
        raise ActionError("人数は2人から30人にしてください。自分も1人に数えます。", "invalid")
    memo = notes.strip()
    if len(memo) > 500:
        raise ActionError("メモは500文字以内にしてください。", "invalid")
    _require_future(start_at, now)
    stamp = joined_at or _stamp(now)
    return Recruitment(
        guild_id=guild_id,
        channel_id=channel_id,
        host_id=host_id,
        game=title,
        needed=needed,
        start_at=start_at,
        notes=memo,
        participants=[Participant(host_id, safe_name(host_name), stamp)],
    )


def join_recruitment(
    rec: Recruitment,
    user_id: int,
    display_name: str,
    *,
    joined_at: str | None = None,
) -> str:
    if rec.status != OPEN:
        raise ActionError("この募集はすでに締め切られています。", "closed")
    if any(person.user_id == user_id for person in rec.participants):
        raise ActionError("すでに参加しています。", "duplicate")
    if len(rec.participants) >= rec.needed:
        raise ActionError("すでに満員です。", "closed")
    rec.participants.append(Participant(user_id, safe_name(display_name), joined_at or _stamp(None)))
    if len(rec.participants) >= rec.needed:
        rec.status = CLOSED
        return "参加しました。人数が揃ったので締め切りました。"
    return "参加しました。"


def leave_recruitment(rec: Recruitment, user_id: int) -> str:
    if rec.status != OPEN:
        raise ActionError("締め切られた募集は取り消せません。", "closed")
    for index, person in enumerate(rec.participants):
        if person.user_id == user_id:
            del rec.participants[index]
            return "参加を取り消しました。"
    raise ActionError("参加していません。", "missing")


def close_recruitment(rec: Recruitment, *, user_id: int, is_manager: bool) -> str:
    if rec.status != OPEN:
        raise ActionError("この募集はすでに締め切られています。", "closed")
    if user_id != rec.host_id and not is_manager:
        raise ActionError("締め切りできるのは募集した人か、メッセージを管理できる人だけです。", "forbidden")
    rec.status = CLOSED
    return "募集を締め切りました。"


def status_label(rec: Recruitment) -> str:
    if rec.status == OPEN:
        return "募集中"
    if len(rec.participants) >= rec.needed:
        return "締め切り（満員）"
    return "締め切り"


def format_participants(rec: Recruitment) -> str:
    if not rec.participants:
        return "まだいません"
    lines = []
    for index, person in enumerate(rec.participants, start=1):
        mark = "（主催）" if person.user_id == rec.host_id else ""
        lines.append(f"{index}. <@{person.user_id}>{mark}")
    text = "\n".join(lines)
    if discord_len(text) > 1024:
        return take_prefix(text, 1000).rstrip() + "\n…"
    return text


def recruitment_embed(rec: Recruitment, tz: ZoneInfo) -> dict:
    closed = rec.status != OPEN
    fields = [
        {"name": "開始", "value": format_local(rec.start_at, tz), "inline": True},
        {"name": "人数", "value": f"{len(rec.participants)}/{rec.needed}", "inline": True},
        {"name": "状態", "value": status_label(rec), "inline": True},
    ]
    if rec.notes.strip():
        fields.append({"name": "メモ", "value": clip_units(rec.notes.strip(), 1024), "inline": False})
    fields.append({"name": "参加者", "value": format_participants(rec), "inline": False})
    return {
        "title": clip_units(f"募集: {rec.game}", 256),
        "description": "この募集は締め切られています。" if closed else "",
        "color": 0x4F545C if closed else 0x5865F2,
        "fields": fields,
        "footer": "締め切られています" if closed else "参加 / 取り消し / 締め切り",
        "timestamp": rec.start_at,
    }


def recruitment_reminder_text(rec: Recruitment, tz: ZoneInfo) -> str:
    when = format_local(rec.start_at, tz)
    lines = [f"まもなく始まります: **{rec.game}**（{when}）"]
    if rec.guild_id and rec.channel_id and rec.message_id:
        lines.append(f"https://discord.com/channels/{rec.guild_id}/{rec.channel_id}/{rec.message_id}")
    mentions = " ".join(f"<@{person.user_id}>" for person in rec.participants)
    if mentions:
        lines.append(mentions)
    return "\n".join(lines)


def _require_future(start_at: datetime, now: datetime | None) -> None:
    if start_at.tzinfo is None:
        raise ActionError("開始時刻のタイムゾーンが不明です。", "invalid")
    current = now or datetime.now(timezone.utc)
    if start_at <= current:
        raise ActionError("その日時はすでに過ぎています。未来の日時を指定してください。", "invalid")


def _stamp(now: datetime | None) -> str:
    current = now or datetime.now(timezone.utc)
    return current.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
