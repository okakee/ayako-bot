"""Discord client. Chat is always on; recruitment and scheduling are optional."""

import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands

from bot.ai import GrokClient
from bot.cogs.chat import ChatCog
from bot.cogs.recruit import RecruitCog, RecruitView
from bot.cogs.schedule import PollView, ScheduleCog
from bot.config import Settings, guild_allowed, persona_status_line
from bot.db import AsyncDatabase, Database
from bot.guards import rejection_message
from bot.ratelimit import SlidingWindowLimiter
from bot.social import configure_intents, intent_log_line, privileged_intent_message
from bot.watchdog import ConnectionWatchdog

log = logging.getLogger(__name__)

_GENERIC_COMMAND_ERROR = "コマンドの実行中にエラーが起きました。しばらくしてからもう一度試してください。"
_DM_ONLY = "このボットはサーバーの中だけで使えます。"


class AssistantTree(app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        bot: AssistantBot = interaction.client  # type: ignore[assignment]
        if guild_allowed(bot.settings.allowed_guild_ids, interaction.guild_id):
            return True
        if not interaction.response.is_done():
            try:
                await interaction.response.send_message(
                    rejection_message(interaction.guild_id),
                    ephemeral=True,
                )
            except discord.HTTPException:
                pass
        return False


class AssistantBot(commands.Bot):
    def __init__(self, settings: Settings, db: AsyncDatabase, ai: GrokClient, limiter: SlidingWindowLimiter):
        intents = discord.Intents.default()
        configure_intents(
            intents,
            members=settings.discord_members_intent,
            presences=settings.discord_presence_intent,
        )
        super().__init__(
            command_prefix="!",
            intents=intents,
            help_command=None,
            tree_cls=AssistantTree,
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True),
        )
        self.settings = settings
        self.db = db
        self.ai = ai
        self.limiter = limiter
        self.tz = settings.zone()
        self._synced = False
        self._reminder_task: asyncio.Task | None = None
        self._watchdog: ConnectionWatchdog | None = None

    def start_watchdog(self) -> None:
        if self._watchdog is not None:
            return
        self._watchdog = ConnectionWatchdog(self, timeout=self.settings.gateway_watchdog_seconds)
        self._watchdog.start()
        log.info("接続ウォッチドッグ: %.0f秒", self.settings.gateway_watchdog_seconds)

    async def setup_hook(self) -> None:
        await self.add_cog(ChatCog(self))
        if self.settings.enable_recruit:
            await self.add_cog(RecruitCog(self))
            for rec in await self.db.list_open_recruitments():
                if rec.id is not None:
                    self.add_view(RecruitView(rec.id))
        if self.settings.enable_schedule:
            await self.add_cog(ScheduleCog(self))
            for poll in await self.db.list_open_polls():
                if poll.id is not None:
                    self.add_view(PollView.from_poll(poll))
        self.tree.error(self._on_app_command_error)

    async def on_ready(self) -> None:
        user = self.user
        log.info("ログインしました: %s（ID: %s）", user, getattr(user, "id", "?"))
        await self._leave_unauthorized()
        joined = {guild.id for guild in self.guilds}
        for guild_id in sorted(self.settings.allowed_guild_ids):
            if guild_id not in joined:
                log.warning("許可リストのサーバー %s にまだ参加していません。招待URLから参加させてください。", guild_id)
        if not self._synced:
            self._synced = True
            await self._sync_commands()
        if self._reminder_task is None or self._reminder_task.done():
            self._reminder_task = asyncio.create_task(self._reminder_loop())

    async def on_disconnect(self) -> None:
        log.warning(
            "Discordゲートウェイから切断されました。約%.0f秒以内に戻らなければ終了します。",
            self.settings.gateway_watchdog_seconds,
        )

    async def on_message(self, message: discord.Message) -> None:
        # Mentions are handled by ChatCog. Prefix commands are intentionally unused.
        return

    async def on_guild_join(self, guild: discord.Guild) -> None:
        if guild.id in self.settings.allowed_guild_ids:
            return
        log.warning("許可していないサーバー %s（%s）に追加されたので退出します。", guild.name, guild.id)
        try:
            await guild.leave()
        except discord.HTTPException:
            log.exception("退出に失敗しました: %s", guild.id)

    async def close(self) -> None:
        if self._watchdog is not None:
            self._watchdog.stop()
        task = self._reminder_task
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        await super().close()
        await self.db.close()

    async def _leave_unauthorized(self) -> None:
        for guild in list(self.guilds):
            if guild.id in self.settings.allowed_guild_ids:
                continue
            log.warning("許可していないサーバー %s（%s）から退出します。", guild.name, guild.id)
            try:
                await guild.leave()
            except discord.HTTPException:
                log.exception("退出に失敗しました: %s", guild.id)

    async def _sync_commands(self) -> None:
        guilds = [discord.Object(id=guild_id) for guild_id in sorted(self.settings.allowed_guild_ids)]
        for guild in guilds:
            self.tree.clear_commands(guild=guild)
            self.tree.copy_global_to(guild=guild)
        self.tree.clear_commands(guild=None)
        try:
            synced_global = await self.tree.sync()
        except discord.HTTPException as exc:
            log.warning("グローバルコマンドの同期に失敗しました: %s", getattr(exc, "status", exc))
        else:
            names = ", ".join(sorted(command.name for command in synced_global))
            log.info("グローバルのスラッシュコマンドを同期しました: %s", names or "（なし）")
        for guild in guilds:
            try:
                synced = await self.tree.sync(guild=guild)
            except discord.Forbidden:
                log.error(
                    "サーバー %s にコマンドを同期できません。ボットがそのサーバーに参加しているか確認してください。",
                    guild.id,
                )
            except discord.HTTPException as exc:
                log.error("サーバー %s のコマンド同期に失敗しました: %s", guild.id, getattr(exc, "status", exc))
            else:
                names = ", ".join(sorted(command.name for command in synced))
                log.info("サーバー %s のスラッシュコマンドを同期しました: %s", guild.id, names or "（なし）")

    async def _reminder_loop(self) -> None:
        await self.wait_until_ready()
        interval = self.settings.reminder_poll_seconds
        while not self.is_closed():
            try:
                await self._dispatch_reminders()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("リマインダーの確認に失敗しました")
            try:
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                raise

    async def _dispatch_reminders(self) -> None:
        for name in ("RecruitCog", "ScheduleCog"):
            cog = self.get_cog(name)
            dispatch = getattr(cog, "dispatch_reminders", None)
            if dispatch is None:
                continue
            await dispatch()

    async def _on_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
        if isinstance(error, app_commands.NoPrivateMessage):
            text = _DM_ONLY
            log.info("DMではコマンドを使えません")
        else:
            text = _GENERIC_COMMAND_ERROR
            log.error("スラッシュコマンドでエラーが起きました", exc_info=error)
        try:
            if interaction.response.is_done():
                await interaction.followup.send(text, ephemeral=True)
            else:
                await interaction.response.send_message(text, ephemeral=True)
        except discord.HTTPException:
            log.warning("エラーメッセージを送れませんでした")


def build_bot(settings: Settings, db: AsyncDatabase, ai: GrokClient, limiter: SlidingWindowLimiter) -> AssistantBot:
    return AssistantBot(settings, db, ai, limiter)


def run_bot(settings: Settings) -> int:
    db = AsyncDatabase(Database(settings.db_path))
    ai = GrokClient(settings)
    limiter = SlidingWindowLimiter(
        user_limit=settings.rate_limit_user_count,
        user_window=settings.rate_limit_user_window_seconds,
        channel_limit=settings.rate_limit_channel_count,
        channel_window=settings.rate_limit_channel_window_seconds,
    )
    bot = build_bot(settings, db, ai, limiter)
    modules = "chat"
    if settings.enable_recruit:
        modules += ", recruit"
    if settings.enable_schedule:
        modules += ", schedule"
    log.info("モジュール: %s", modules)
    log.info("%s", persona_status_line(settings))
    log.info(
        "モデル: %s（reasoning=%s web_search=%s x_search=%s max_tool_calls=%s image=%s）",
        settings.xai_model,
        settings.xai_reasoning_effort,
        settings.enable_web_search,
        settings.enable_x_search,
        settings.xai_max_tool_calls,
        settings.xai_image_model if settings.enable_image_gen else "off",
    )
    log.info(
        "%s",
        intent_log_line(
            members=settings.discord_members_intent,
            presences=settings.discord_presence_intent,
            reactions=settings.enable_reactions,
            custom_emoji=settings.enable_custom_emoji,
        ),
    )
    bot.start_watchdog()
    try:
        bot.run(settings.discord_token, log_handler=None)
    except discord.LoginFailure:
        log.error("Discordにログインできませんでした。DISCORD_TOKEN を確認してください。")
        print("Discordにログインできませんでした。DISCORD_TOKEN を確認してください。")
        return 1
    except discord.PrivilegedIntentsRequired:
        message = privileged_intent_message(
            members=settings.discord_members_intent,
            presences=settings.discord_presence_intent,
        )
        log.error("%s", message)
        print(message)
        return 1
    finally:
        if bot._watchdog is not None:
            bot._watchdog.stop()
    return 0
