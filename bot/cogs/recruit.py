"""Optional recruitment posts with join, leave, close, and a start reminder."""

import logging
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from bot.guards import can_manage, reject_if_not_allowed, send_action_error
from bot.logic.errors import ActionError
from bot.logic.recruit import (
    OPEN,
    close_recruitment,
    join_recruitment,
    leave_recruitment,
    new_recruitment,
    recruitment_embed,
    recruitment_reminder_text,
)
from bot.messaging import resolve_channel
from bot.present import embed_from_dict
from bot.timeparse import TimeParseError, parse_when

log = logging.getLogger(__name__)


class RecruitView(discord.ui.View):
    def __init__(self, recruit_id: int):
        super().__init__(timeout=None)
        self.recruit_id = recruit_id
        self.add_item(JoinButton(recruit_id))
        self.add_item(LeaveButton(recruit_id))
        self.add_item(CloseButton(recruit_id))


class JoinButton(discord.ui.Button):
    def __init__(self, recruit_id: int):
        super().__init__(
            label="参加",
            style=discord.ButtonStyle.success,
            custom_id=f"recruit:join:{recruit_id}",
        )
        self.recruit_id = recruit_id

    async def callback(self, interaction: discord.Interaction) -> None:
        user_id = interaction.user.id
        name = interaction.user.display_name
        await _mutate(interaction, self.recruit_id, lambda rec: join_recruitment(rec, user_id, name))


class LeaveButton(discord.ui.Button):
    def __init__(self, recruit_id: int):
        super().__init__(
            label="取り消し",
            style=discord.ButtonStyle.secondary,
            custom_id=f"recruit:leave:{recruit_id}",
        )
        self.recruit_id = recruit_id

    async def callback(self, interaction: discord.Interaction) -> None:
        user_id = interaction.user.id
        await _mutate(interaction, self.recruit_id, lambda rec: leave_recruitment(rec, user_id))


class CloseButton(discord.ui.Button):
    def __init__(self, recruit_id: int):
        super().__init__(
            label="締め切り",
            style=discord.ButtonStyle.danger,
            custom_id=f"recruit:close:{recruit_id}",
        )
        self.recruit_id = recruit_id

    async def callback(self, interaction: discord.Interaction) -> None:
        await _mutate(
            interaction,
            self.recruit_id,
            lambda rec, user_id=interaction.user.id, is_manager=can_manage(interaction): close_recruitment(
                rec, user_id=user_id, is_manager=is_manager
            ),
        )


async def _mutate(interaction: discord.Interaction, recruit_id: int, mutator) -> None:
    if await reject_if_not_allowed(interaction):
        return
    bot = interaction.client
    try:
        rec, notice = await bot.db.mutate_recruitment(recruit_id, mutator)
    except ActionError as exc:
        if exc.code == "closed":
            current = await bot.db.get_recruitment(recruit_id)
            if current is not None and not interaction.response.is_done():
                embed = embed_from_dict(recruitment_embed(current, bot.tz))
                try:
                    await interaction.response.edit_message(embed=embed, view=None)
                    await interaction.followup.send(exc.message, ephemeral=True)
                    return
                except discord.HTTPException:
                    log.warning("締め切った募集の表示を更新できませんでした id=%s", recruit_id)
        await send_action_error(interaction, exc)
        return
    embed = embed_from_dict(recruitment_embed(rec, bot.tz))
    kwargs = {"embed": embed}
    if rec.status != OPEN:
        kwargs["view"] = None
    try:
        await interaction.response.edit_message(**kwargs)
    except discord.HTTPException:
        log.warning("募集メッセージを更新できませんでした id=%s", recruit_id)
        if not interaction.response.is_done():
            await interaction.response.send_message("メッセージを更新できませんでした。", ephemeral=True)
        return
    await interaction.followup.send(notice, ephemeral=True)


class RecruitCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="募集", description="参加者を募る投稿を作ります")
    @app_commands.guild_only()
    @app_commands.describe(
        名前="何の募集か（ゲーム、勉強会など）",
        人数="自分を含む合計人数（2〜30）",
        開始="開始日時。例: 明日 21:00、12/1 20:30",
        メモ="補足。省略できます",
    )
    async def recruit(
        self,
        interaction: discord.Interaction,
        名前: str,
        人数: app_commands.Range[int, 2, 30],
        開始: str,
        メモ: str = "",
    ) -> None:
        if await reject_if_not_allowed(interaction):
            return
        if interaction.guild_id is None or interaction.channel_id is None:
            await interaction.response.send_message("この場所では使えません。", ephemeral=True)
            return
        try:
            start = parse_when(開始, now=datetime.now(self.bot.tz), tz=self.bot.tz)
            rec = new_recruitment(
                guild_id=interaction.guild_id,
                channel_id=interaction.channel_id,
                host_id=interaction.user.id,
                host_name=interaction.user.display_name,
                game=名前,
                needed=人数,
                start_at=start,
                notes=メモ,
                now=datetime.now(self.bot.tz),
            )
        except (TimeParseError, ActionError) as exc:
            message = exc.message if isinstance(exc, (TimeParseError, ActionError)) else str(exc)
            await interaction.response.send_message(message, ephemeral=True)
            return
        rec = await self.bot.db.create_recruitment(rec)
        view = RecruitView(rec.id)
        embed = embed_from_dict(recruitment_embed(rec, self.bot.tz))
        await interaction.response.send_message(embed=embed, view=view)
        try:
            posted = await interaction.original_response()
        except discord.HTTPException:
            log.warning("募集メッセージのIDを保存できませんでした id=%s", rec.id)
            return
        await self.bot.db.set_recruitment_message(rec.id, posted.channel.id, posted.id)

    async def dispatch_reminders(self) -> int:
        now = datetime.now(timezone.utc)
        settings = self.bot.settings
        due = await self.bot.db.list_due_recruitments(now, settings.reminder_lead, settings.reminder_grace)
        sent = 0
        for rec in due:
            if not rec.participants or rec.id is None:
                continue
            channel = await resolve_channel(self.bot, rec.channel_id)
            if channel is None:
                await self.bot.db.mark_recruitment_reminded(rec.id)
                log.warning("募集 %s のチャンネルが見つからないので通知をやめます", rec.id)
                continue
            try:
                await channel.send(recruitment_reminder_text(rec, self.bot.tz))
            except discord.Forbidden:
                await self.bot.db.mark_recruitment_reminded(rec.id)
                log.warning("募集 %s のチャンネルに書けないので通知をやめます", rec.id)
                continue
            except discord.HTTPException:
                log.warning("募集 %s の通知に失敗したので、次の確認でやり直します", rec.id)
                continue
            await self.bot.db.mark_recruitment_reminded(rec.id)
            sent += 1
        return sent
