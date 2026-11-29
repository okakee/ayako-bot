"""Date-poll rules. Discord-free so they can be tested on their own."""

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from bot.logic.errors import ActionError
from bot.text import clip_units, safe_name
from bot.timeparse import TimeParseError, format_local, parse_when

OPEN = "open"
CONFIRMED = "confirmed"
_SLOT_SPLIT = re.compile(r"[,、|，\n]+")


@dataclass
class Slot:
    index: int
    label: str
    start_at: datetime


@dataclass
class Vote:
    slot_index: int
    user_id: int
    display_name: str


@dataclass
class Poll:
    guild_id: int
    channel_id: int
    host_id: int
    title: str
    slots: list[Slot]
    create_event: bool = True
    votes: list[Vote] = field(default_factory=list)
    status: str = OPEN
    confirmed_slot: int | None = None
    reminded: bool = False
    id: int | None = None
    message_id: int | None = None
    event_id: int | None = None
    created_at: datetime | None = None

    def votes_for(self, slot_index: int) -> list[Vote]:
        return [vote for vote in self.votes if vote.slot_index == slot_index]

    def confirmed(self) -> Slot | None:
        if self.confirmed_slot is None:
            return None
        return next((slot for slot in self.slots if slot.index == self.confirmed_slot), None)


def parse_slot_list(text: str, *, now: datetime, tz: ZoneInfo) -> list[Slot]:
    parts = [part.strip() for part in _SLOT_SPLIT.split(text) if part.strip()]
    if len(parts) < 2:
        raise ActionError(
            "候補は2つ以上、カンマで区切って入力してください。例: 明日 20:00, 明後日 21:00",
            "invalid",
        )
    if len(parts) > 8:
        raise ActionError("候補は8つまでです。", "invalid")
    slots: list[Slot] = []
    for index, part in enumerate(parts):
        if len(part) > 80:
            raise ActionError("候補の名前が長すぎます。80文字以内にしてください。", "invalid")
        try:
            start = parse_when(part, now=now, tz=tz)
        except TimeParseError as exc:
            raise ActionError(f"「{part}」を日時として読めませんでした。{exc.message}", "invalid") from None
        slots.append(Slot(index=index, label=part, start_at=start))
    return slots


def new_poll(
    *,
    guild_id: int,
    channel_id: int,
    host_id: int,
    title: str,
    slots: list[Slot],
    create_event: bool,
    now: datetime | None = None,
) -> Poll:
    cleaned = title.strip()
    if not cleaned:
        raise ActionError("タイトルを入力してください。", "invalid")
    if len(cleaned) > 100:
        raise ActionError("タイトルは100文字以内にしてください。", "invalid")
    if len(slots) < 2:
        raise ActionError("候補は2つ以上必要です。", "invalid")
    if len(slots) > 8:
        raise ActionError("候補は8つまでです。", "invalid")
    current = now or datetime.now(timezone.utc)
    normalized: list[Slot] = []
    for index, slot in enumerate(slots):
        if slot.start_at.tzinfo is None:
            raise ActionError("候補の日時が不正です。", "invalid")
        if slot.start_at <= current:
            raise ActionError("過去の候補は使えません。", "invalid")
        normalized.append(Slot(index=index, label=slot.label.strip(), start_at=slot.start_at))
    return Poll(
        guild_id=guild_id,
        channel_id=channel_id,
        host_id=host_id,
        title=cleaned,
        slots=normalized,
        create_event=create_event,
    )


def toggle_vote(poll: Poll, slot_index: int, user_id: int, display_name: str) -> str:
    if poll.status != OPEN:
        raise ActionError("この投票はすでに確定しています。", "closed")
    if not any(slot.index == slot_index for slot in poll.slots):
        raise ActionError("その候補は見つかりません。", "missing")
    for index, vote in enumerate(poll.votes):
        if vote.slot_index == slot_index and vote.user_id == user_id:
            del poll.votes[index]
            return "投票を取り消しました。"
    poll.votes.append(Vote(slot_index, user_id, safe_name(display_name)))
    return "投票しました。"


def confirm_poll(poll: Poll, *, user_id: int, is_manager: bool, slot_index: int) -> str:
    if poll.status != OPEN:
        raise ActionError("この投票はすでに確定しています。", "closed")
    if user_id != poll.host_id and not is_manager:
        raise ActionError("確定できるのは作成した人か、メッセージを管理できる人だけです。", "forbidden")
    slot = next((item for item in poll.slots if item.index == slot_index), None)
    if slot is None:
        raise ActionError("その候補は見つかりません。", "missing")
    poll.status = CONFIRMED
    poll.confirmed_slot = slot_index
    return slot.label


def poll_embed(poll: Poll, tz: ZoneInfo) -> dict:
    confirmed = poll.status == CONFIRMED
    chosen = poll.confirmed()
    if confirmed and chosen is not None:
        description = f"確定: {chosen.label}（{format_local(chosen.start_at, tz)}）"
        color = 0x57F287
        footer = "この投票は確定しています"
    else:
        description = "都合のいい日時を押してください。複数選べます。もう一度押すと取り消せます。"
        color = 0x5865F2
        footer = "作成者か管理者が「確定」を押すと決まります"
    fields = []
    for slot in poll.slots:
        voters = poll.votes_for(slot.index)
        names = "、".join(vote.display_name for vote in voters[:10]) or "まだいません"
        extra = len(voters) - 10
        if extra > 0:
            names = f"{names}、ほか{extra}人"
        mark = " ✅" if poll.confirmed_slot == slot.index else ""
        fields.append(
            {
                "name": clip_units(
                    f"{slot.index + 1}. {slot.label}{mark}（{len(voters)}人）",
                    256,
                ),
                "value": clip_units(f"{format_local(slot.start_at, tz)}\n{names}", 1024),
                "inline": False,
            }
        )
    return {
        "title": clip_units(f"日程調整: {poll.title}", 256),
        "description": description,
        "color": color,
        "fields": fields,
        "footer": footer,
        "timestamp": chosen.start_at if chosen is not None else None,
    }


def poll_tally_message(poll: Poll, tz: ZoneInfo) -> str:
    lines = [f"**{poll.title}** の集計"]
    for slot in poll.slots:
        voters = poll.votes_for(slot.index)
        names = "、".join(vote.display_name for vote in voters) or "まだいません"
        lines.append(
            f"{slot.index + 1}. {slot.label}（{format_local(slot.start_at, tz)}）: {len(voters)}人"
        )
        lines.append(f"　{names}")
    chosen = poll.confirmed()
    if poll.status == CONFIRMED and chosen is not None:
        lines.append(f"確定: {chosen.label}")
    return "\n".join(lines)


def poll_decision_text(poll: Poll, tz: ZoneInfo, extra: str = "") -> str:
    slot = poll.confirmed()
    if slot is None:
        raise ActionError("確定した候補がありません。", "missing")
    seen: set[int] = set()
    ids: list[int] = []
    for vote in poll.votes_for(slot.index):
        if vote.user_id not in seen:
            seen.add(vote.user_id)
            ids.append(vote.user_id)
    if poll.host_id not in seen:
        ids.append(poll.host_id)
    lines = [
        f"日程が決まりました: **{poll.title}**",
        f"{slot.label}（{format_local(slot.start_at, tz)}）",
    ]
    if extra:
        lines.append(extra)
    if poll.message_id and poll.guild_id and poll.channel_id:
        lines.append(f"https://discord.com/channels/{poll.guild_id}/{poll.channel_id}/{poll.message_id}")
    mentions = " ".join(f"<@{user_id}>" for user_id in ids)
    if mentions:
        lines.append(mentions)
    return "\n".join(lines)


def poll_reminder_text(poll: Poll, tz: ZoneInfo) -> str:
    slot = poll.confirmed()
    if slot is None:
        raise ActionError("確定した候補がありません。", "missing")
    seen: set[int] = set()
    ids: list[int] = []
    for vote in poll.votes_for(slot.index):
        if vote.user_id not in seen:
            seen.add(vote.user_id)
            ids.append(vote.user_id)
    if poll.host_id not in seen:
        ids.append(poll.host_id)
    when = format_local(slot.start_at, tz)
    lines = [f"まもなく始まります: **{poll.title}**（{when}）"]
    if poll.message_id and poll.guild_id and poll.channel_id:
        lines.append(f"https://discord.com/channels/{poll.guild_id}/{poll.channel_id}/{poll.message_id}")
    mentions = " ".join(f"<@{user_id}>" for user_id in ids)
    if mentions:
        lines.append(mentions)
    return "\n".join(lines)
