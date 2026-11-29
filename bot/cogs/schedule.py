"""Optional date polls, a tally, confirmation, a Discord event, and a reminder."""

import logging
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands

from bot.guards import can_manage, reject_if_not_allowed, send_action_error
from bot.logic.errors import ActionError
from bot.logic.poll import (
    confirm_poll,
    new_poll,
    parse_slot_list,
    poll_decision_text,
    poll_embed,
    poll_reminder_text,
    poll_tally_message,
    toggle_vote,
)
from bot.logic.reminders import decision_covers_reminder
from bot.messaging import deliver_channel, deliver_interaction, resolve_channel
from bot.present import embed_from_dict
from bot.text import clip_units

log = logging.getLogger(__name__)


class PollView(discord.ui.View):
    def __init__(self, poll_id: int, slots: list[tuple[int, str]]):
        super().__init__(timeout=None)
        self.poll_id = poll_id
        for index, label in slots:
            self.add_item(VoteButton(poll_id, index, label))
        self.add_item(TallyButton(poll_id))
        self.add_item(ConfirmButton(poll_id))

    @classmethod
    def from_poll(cls, poll) -> "PollView":
        return cls(poll.id, [(slot.index, slot.label) for slot in poll.slots])


class VoteButton(discord.ui.Button):
    def __init__(self, poll_id: int, slot_index: int, label: str):
        super().__init__(
            label=clip_units(label, 80) or f"候補{slot_index + 1}",
            style=discord.ButtonStyle.primary,
            custom_id=f"poll:vote:{poll_id}:{slot_index}",
        )
        self.poll_id = poll_id
        self.slot_index = slot_index

    async def callback(self, interaction: discord.Interaction) -> None:
        await _vote(interaction, self.poll_id, self.slot_index)


class TallyButton(discord.ui.Button):
    def __init__(self, poll_id: int):
        super().__init__(label="集計", style=discord.ButtonStyle.secondary, custom_id=f"poll:tally:{poll_id}")
        self.poll_id = poll_id

    async def callback(self, interaction: discord.Interaction) -> None:
        await _tally(interaction, self.poll_id)


class ConfirmButton(discord.ui.Button):
    def __init__(self, poll_id: int):
        super().__init__(label="確定", style=discord.ButtonStyle.success, custom_id=f"poll:confirm:{poll_id}")
        self.poll_id = poll_id

    async def callback(self, interaction: discord.Interaction) -> None:
        await _open_confirm_menu(interaction, self.poll_id)


class ConfirmSlotSelect(discord.ui.Select):
    def __init__(self, poll_id: int, options: list[discord.SelectOption]):
        super().__init__(placeholder="確定する候補", min_values=1, max_values=1, options=options)
        self.poll_id = poll_id

    async def callback(self, interaction: discord.Interaction) -> None:
        await finalize_poll(interaction, self.poll_id, int(self.values[0]), from_select=True)


async def _vote(interaction: discord.Interaction, poll_id: int, slot_index: int) -> None:
    if await reject_if_not_allowed(interaction):
        return
    bot = interaction.client
    try:
        user_id = interaction.user.id
        name = interaction.user.display_name
        poll, notice = await bot.db.mutate_poll(
            poll_id,
            lambda poll: toggle_vote(poll, slot_index, user_id, name),
        )
    except ActionError as exc:
        if exc.code == "closed":
            current = await bot.db.get_poll(poll_id)
            if current is not None and not interaction.response.is_done():
                embed = embed_from_dict(poll_embed(current, bot.tz))
                try:
                    await interaction.response.edit_message(embed=embed, view=None)
                    await interaction.followup.send(exc.message, ephemeral=True)
                    return
                except discord.HTTPException:
                    log.warning("確定済み投票の表示を更新できませんでした id=%s", poll_id)
        await send_action_error(interaction, exc)
        return
    embed = embed_from_dict(poll_embed(poll, bot.tz))
    try:
        await interaction.response.edit_message(embed=embed)
    except discord.HTTPException:
        log.warning("投票メッセージを更新できませんでした id=%s", poll_id)
        if not interaction.response.is_done():
            await interaction.response.send_message("メッセージを更新できませんでした。", ephemeral=True)
        return
    await interaction.followup.send(notice, ephemeral=True)


async def _tally(interaction: discord.Interaction, poll_id: int) -> None:
    if await reject_if_not_allowed(interaction):
        return
    bot = interaction.client
    poll = await bot.db.get_poll(poll_id)
    if poll is None:
        await interaction.response.send_message("投票が見つかりません。", ephemeral=True)
        return
    text = poll_tally_message(poll, bot.tz)
    embed = embed_from_dict(poll_embed(poll, bot.tz))
    try:
        if poll.status == "open":
            await interaction.response.edit_message(embed=embed)
        else:
            await interaction.response.edit_message(embed=embed, view=None)
    except discord.HTTPException:
        if not interaction.response.is_done():
            await interaction.response.send_message(text, ephemeral=True)
        return
    await interaction.followup.send(text, ephemeral=True)


async def _open_confirm_menu(interaction: discord.Interaction, poll_id: int) -> None:
    if await reject_if_not_allowed(interaction):
        return
    bot = interaction.client
    poll = await bot.db.get_poll(poll_id)
    if poll is None:
        await interaction.response.send_message("投票が見つかりません。", ephemeral=True)
        return
    if poll.status != "open":
        await interaction.response.send_message("この投票はすでに確定しています。", ephemeral=True)
        return
    if interaction.user.id != poll.host_id and not can_manage(interaction):
        await interaction.response.send_message(
            "確定できるのは作成した人か、メッセージを管理できる人だけです。",
            ephemeral=True,
        )
        return
    options = []
    for slot in poll.slots:
        count = len(poll.votes_for(slot.index))
        options.append(
            discord.SelectOption(
                label=clip_units(f"{slot.index + 1}. {slot.label}", 100),
                value=str(slot.index),
                description=f"{count}人",
            )
        )
    view = discord.ui.View(timeout=180)
    view.add_item(ConfirmSlotSelect(poll_id, options))
    await interaction.response.send_message("確定する候補を選んでください。", view=view, ephemeral=True)


async def finalize_poll(interaction: discord.Interaction, poll_id: int, slot_index: int, *, from_select: bool) -> None:
    if await reject_if_not_allowed(interaction):
        return
    bot = interaction.client
    try:
        user_id = interaction.user.id
        is_manager = can_manage(interaction)
        poll, _label = await bot.db.mutate_poll(
            poll_id,
            lambda poll: confirm_poll(
                poll,
                user_id=user_id,
                is_manager=is_manager,
                slot_index=slot_index,
            ),
        )
    except ActionError as exc:
        await send_action_error(interaction, exc)
        return

    extra = await _maybe_create_event(interaction, poll)
    slot = poll.confirmed()
    if (
        slot is not None
        and poll.id is not None
        and decision_covers_reminder(slot.start_at, datetime.now(timezone.utc), lead=bot.settings.reminder_lead)
    ):
        await bot.db.mark_poll_reminded(poll.id)
        poll.reminded = True

    embed = embed_from_dict(poll_embed(poll, bot.tz))
    text = poll_decision_text(poll, bot.tz, extra=extra)
    if from_select and not interaction.response.is_done():
        await interaction.response.edit_message(content="確定しました。", view=None)
        await _edit_poll_message(interaction, poll, embed)
        if interaction.channel is not None:
            await deliver_channel(interaction.channel, text)
        return
    await deliver_interaction(interaction, text)
    await _edit_poll_message(interaction, poll, embed)


async def _edit_poll_message(interaction: discord.Interaction, poll, embed: discord.Embed) -> None:
    channel = interaction.channel
    if channel is None or poll.message_id is None:
        return
    try:
        await channel.get_partial_message(poll.message_id).edit(embed=embed, view=None)
    except discord.HTTPException:
        log.warning("投票メッセージを更新できませんでした id=%s", poll.id)


async def _maybe_create_event(interaction: discord.Interaction, poll) -> str:
    if not poll.create_event:
        return ""
    slot = poll.confirmed()
    guild = interaction.guild
    if slot is None or guild is None or poll.id is None:
        return ""
    if slot.start_at <= datetime.now(timezone.utc):
        return "開始時刻を過ぎているため、イベントは作りませんでした。"
    end = slot.start_at + timedelta(minutes=interaction.client.settings.event_duration_minutes)
    location = "Discord"
    channel = interaction.channel
    if channel is not None and getattr(channel, "name", None):
        location = f"#{channel.name}"[:100]
    try:
        event = await guild.create_scheduled_event(
            name=poll.title[:100],
            description=f"{poll.title}（日程調整で確定）"[:1000],
            start_time=slot.start_at,
            end_time=end,
            privacy_level=discord.PrivacyLevel.guild_only,
            entity_type=discord.EntityType.external,
            location=location or "Discord",
        )
    except discord.Forbidden:
        return "イベントは作れませんでした。ボットに「イベントの管理」権限があるか確認してください。"
    except discord.HTTPException:
        log.warning("イベント作成に失敗しました poll=%s", poll.id, exc_info=True)
        return "イベントは作れませんでした。開始時刻が近すぎるか、権限が足りない可能性があります。"
    await interaction.client.db.set_poll_event(poll.id, event.id)
    poll.event_id = event.id
    return "Discordのイベントも作りました。"


class ScheduleCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="日程調整", description="候補日時で投票を作ります")
    @app_commands.guild_only()
    @app_commands.describe(
        タイトル="予定の名前",
        候補="カンマ区切り。例: 明日 20:00, 明後日 21:00",
        イベントを作る="確定したときDiscordのイベントも作る",
    )
    async def create_poll(
        self,
        interaction: discord.Interaction,
        タイトル: str,
        候補: str,
        イベントを作る: bool = True,
    ) -> None:
        if await reject_if_not_allowed(interaction):
            return
        if interaction.guild_id is None or interaction.channel_id is None:
            await interaction.response.send_message("この場所では使えません。", ephemeral=True)
            return
        now = datetime.now(self.bot.tz)
        try:
            slots = parse_slot_list(候補, now=now, tz=self.bot.tz)
            poll = new_poll(
                guild_id=interaction.guild_id,
                channel_id=interaction.channel_id,
                host_id=interaction.user.id,
                title=タイトル,
                slots=slots,
                create_event=イベントを作る,
                now=now,
            )
        except ActionError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        poll = await self.bot.db.create_poll(poll)
        view = PollView.from_poll(poll)
        embed = embed_from_dict(poll_embed(poll, self.bot.tz))
        await interaction.response.send_message(embed=embed, view=view)
        try:
            posted = await interaction.original_response()
        except discord.HTTPException:
            log.warning("投票メッセージのIDを保存できませんでした id=%s", poll.id)
            return
        await self.bot.db.set_poll_message(poll.id, posted.channel.id, posted.id)

    @app_commands.command(name="日程集計", description="このチャンネルの最新の日程調整の集計を見ます")
    @app_commands.guild_only()
    async def tally_command(self, interaction: discord.Interaction) -> None:
        if await reject_if_not_allowed(interaction):
            return
        poll = await self._latest(interaction)
        if poll is None:
            await interaction.response.send_message("このチャンネルに進行中の日程調整がありません。", ephemeral=True)
            return
        await interaction.response.send_message(poll_tally_message(poll, self.bot.tz), ephemeral=True)

    @app_commands.command(name="日程確定", description="このチャンネルの最新の日程調整を番号で確定します")
    @app_commands.guild_only()
    @app_commands.describe(番号="確定する候補の番号（1から）")
    async def confirm_command(
        self,
        interaction: discord.Interaction,
        番号: app_commands.Range[int, 1, 8],
    ) -> None:
        if await reject_if_not_allowed(interaction):
            return
        poll = await self._latest(interaction)
        if poll is None or poll.id is None:
            await interaction.response.send_message("このチャンネルに進行中の日程調整がありません。", ephemeral=True)
            return
        await finalize_poll(interaction, poll.id, 番号 - 1, from_select=False)

    async def _latest(self, interaction: discord.Interaction):
        if interaction.guild_id is None or interaction.channel_id is None:
            return None
        return await self.bot.db.latest_open_poll(interaction.guild_id, interaction.channel_id)

    async def dispatch_reminders(self) -> int:
        now = datetime.now(timezone.utc)
        settings = self.bot.settings
        due = await self.bot.db.list_due_polls(now, settings.reminder_lead, settings.reminder_grace)
        sent = 0
        for poll in due:
            if poll.id is None or poll.confirmed() is None:
                continue
            channel = await resolve_channel(self.bot, poll.channel_id)
            if channel is None:
                await self.bot.db.mark_poll_reminded(poll.id)
                log.warning("日程 %s のチャンネルが見つからないので通知をやめます", poll.id)
                continue
            try:
                await channel.send(poll_reminder_text(poll, self.bot.tz))
            except discord.Forbidden:
                await self.bot.db.mark_poll_reminded(poll.id)
                log.warning("日程 %s のチャンネルに書けないので通知をやめます", poll.id)
                continue
            except discord.HTTPException:
                log.warning("日程 %s の通知に失敗したので、次の確認でやり直します", poll.id)
                continue
            await self.bot.db.mark_poll_reminded(poll.id)
            sent += 1
        return sent
