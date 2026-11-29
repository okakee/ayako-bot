"""General AI chat: mentions, replies, /ask, /chat, and /reset."""

import logging
import time

import discord
from discord import app_commands
from discord.ext import commands

from bot.ai import AIError
from bot.config import guild_allowed
from bot.context import (
    build_api_messages,
    format_channel_context,
    managed_role_ids_from_message,
    strip_bot_mention,
    trim_history,
)
from bot.guards import can_manage, reject_if_not_allowed
from bot.helptext import help_text
from bot.messaging import SILENT_MENTIONS, deliver_channel, deliver_interaction
from bot.ratelimit import rate_limit_message
from bot.text import clip_units

log = logging.getLogger(__name__)

_EMPTY_MENTION = "はい、どうしたの？聞きたいことを書いてね。"
_GENERIC_ERROR = "応答中にエラーが起きました。しばらくしてからもう一度試してください。"
_DM_ONLY = "このボットはサーバーの中だけで使えます。"


class ChatCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._notice_at: dict[tuple[int, int], float] = {}

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or self.bot.user is None:
            return
        if message.guild is None:
            await self._reply_dm(message)
            return
        if not guild_allowed(self.bot.settings.allowed_guild_ids, message.guild.id):
            return
        if not await self._is_addressed(message):
            return
        await self._answer_message(message)

    async def _reply_dm(self, message: discord.Message) -> None:
        decision = self.bot.limiter.check(message.author.id, message.channel.id)
        if not decision.allowed:
            return
        await deliver_channel(message.channel, _DM_ONLY, reply_to=message, allowed_mentions=SILENT_MENTIONS)

    async def _is_addressed(self, message: discord.Message) -> bool:
        bot_user = self.bot.user
        if bot_user is not None and (
            bot_user in message.mentions or managed_role_ids_from_message(message, bot_user.id)
        ):
            return True
        reference = message.reference
        if reference is None or reference.message_id is None:
            return False
        resolved = reference.resolved
        if isinstance(resolved, discord.Message):
            return bot_user is not None and resolved.author.id == bot_user.id
        if resolved is not None:
            return False
        try:
            fetched = await message.channel.fetch_message(reference.message_id)
        except discord.HTTPException:
            return False
        return bot_user is not None and fetched.author.id == bot_user.id

    def _should_notify(self, user_id: int, channel_id: int) -> bool:
        now = time.monotonic()
        key = (user_id, channel_id)
        last = self._notice_at.get(key, 0.0)
        if now - last < 15:
            return False
        self._notice_at[key] = now
        return True

    async def _answer_message(self, message: discord.Message) -> None:
        decision = self.bot.limiter.check(message.author.id, message.channel.id)
        if not decision.allowed:
            if self._should_notify(message.author.id, message.channel.id):
                await deliver_channel(
                    message.channel,
                    rate_limit_message(decision),
                    reply_to=message,
                    allowed_mentions=SILENT_MENTIONS,
                )
            return
        bot_id = self.bot.user.id if self.bot.user else 0
        text = strip_bot_mention(
            message.content or "",
            bot_id,
            managed_role_ids_from_message(message, bot_id),
        )
        if not text:
            await deliver_channel(message.channel, _EMPTY_MENTION, reply_to=message, allowed_mentions=SILENT_MENTIONS)
            return
        async with message.channel.typing():
            try:
                answer = await self._compose(
                    channel=message.channel,
                    user_id=message.author.id,
                    author_name=message.author.display_name,
                    text=text,
                    skip_message_id=message.id,
                )
            except AIError as exc:
                await deliver_channel(
                    message.channel, exc.user_message, reply_to=message, allowed_mentions=SILENT_MENTIONS
                )
                return
            except Exception:
                log.exception("会話の応答に失敗しました")
                await deliver_channel(message.channel, _GENERIC_ERROR, reply_to=message, allowed_mentions=SILENT_MENTIONS)
                return
            await deliver_channel(message.channel, answer, reply_to=message, allowed_mentions=SILENT_MENTIONS)

    @app_commands.command(name="ask", description="AIに質問します")
    @app_commands.guild_only()
    @app_commands.describe(質問="聞きたいこと")
    async def ask(self, interaction: discord.Interaction, 質問: str) -> None:
        await self._handle_ask(interaction, 質問)

    @app_commands.command(name="chat", description="AIと会話します（/ask と同じ）")
    @app_commands.guild_only()
    @app_commands.describe(質問="聞きたいこと")
    async def chat(self, interaction: discord.Interaction, 質問: str) -> None:
        await self._handle_ask(interaction, 質問)

    @app_commands.command(name="reset", description="このチャンネルの会話メモリを消します")
    @app_commands.guild_only()
    @app_commands.describe(範囲="消す範囲。省略すると自分だけ消します")
    @app_commands.choices(
        範囲=[
            app_commands.Choice(name="自分だけ", value="mine"),
            app_commands.Choice(name="チャンネル全体", value="channel"),
        ]
    )
    async def reset(self, interaction: discord.Interaction, 範囲: str | None = None) -> None:
        if await reject_if_not_allowed(interaction):
            return
        channel_id = interaction.channel_id
        if channel_id is None:
            await interaction.response.send_message("この場所では使えません。", ephemeral=True)
            return
        if 範囲 == "channel":
            if not can_manage(interaction):
                await interaction.response.send_message(
                    "チャンネル全体のメモリを消せるのは、メッセージを管理できる人だけです。",
                    ephemeral=True,
                )
                return
            count = await self.bot.db.clear_channel(channel_id)
            await interaction.response.send_message(
                f"このチャンネルの会話メモリを消しました（{count}件）。",
                ephemeral=True,
            )
            return
        count = await self.bot.db.clear_user(channel_id, interaction.user.id)
        await interaction.response.send_message(f"あなたの会話メモリを消しました（{count}件）。", ephemeral=True)

    @app_commands.command(name="ヘルプ", description="このボットの使い方を表示します")
    @app_commands.guild_only()
    async def help_command(self, interaction: discord.Interaction) -> None:
        if await reject_if_not_allowed(interaction):
            return
        settings = self.bot.settings
        text = help_text(enable_recruit=settings.enable_recruit, enable_schedule=settings.enable_schedule)
        await interaction.response.send_message(text, ephemeral=True)

    async def _handle_ask(self, interaction: discord.Interaction, question: str) -> None:
        if await reject_if_not_allowed(interaction):
            return
        question = question.strip()
        if not question:
            await interaction.response.send_message("質問を書いてください。", ephemeral=True)
            return
        if len(question) > 4000:
            await interaction.response.send_message("質問は4000文字以内にしてください。", ephemeral=True)
            return
        channel = interaction.channel
        if channel is None or interaction.channel_id is None:
            await interaction.response.send_message("この場所では使えません。", ephemeral=True)
            return
        decision = self.bot.limiter.check(interaction.user.id, interaction.channel_id)
        if not decision.allowed:
            await interaction.response.send_message(rate_limit_message(decision), ephemeral=True)
            return
        await interaction.response.defer()
        try:
            async with channel.typing():
                answer = await self._compose(
                    channel=channel,
                    user_id=interaction.user.id,
                    author_name=interaction.user.display_name,
                    text=question,
                    skip_message_id=None,
                )
        except AIError as exc:
            await interaction.followup.send(exc.user_message)
            return
        except Exception:
            log.exception("会話の応答に失敗しました")
            await interaction.followup.send(_GENERIC_ERROR)
            return
        await deliver_interaction(interaction, answer, allowed_mentions=SILENT_MENTIONS)

    async def _compose(self, *, channel, user_id: int, author_name: str, text: str, skip_message_id: int | None) -> str:
        settings = self.bot.settings
        history = await self.bot.db.get_turns(channel.id, user_id, limit=max(settings.max_context_messages * 2, 1))
        history = trim_history(
            history,
            max_messages=settings.max_context_messages,
            max_chars=settings.max_context_chars,
        )
        recent = await self._recent(channel, skip_message_id)
        messages = build_api_messages(
            system_prompt=settings.system_prompt,
            history=history,
            channel_context=format_channel_context(recent),
            author_name=author_name,
            user_text=text,
        )
        answer = await self.bot.ai.complete(messages)
        await self.bot.db.add_exchange(channel.id, user_id, author_name, text, answer)
        return answer

    async def _recent(self, channel, skip_message_id: int | None) -> list[tuple[str, str]]:
        limit = self.bot.settings.recent_channel_messages
        if limit <= 0:
            return []
        collected: list[tuple[str, str]] = []
        try:
            async for message in channel.history(limit=limit + 5):
                if skip_message_id is not None and message.id == skip_message_id:
                    continue
                content = message.clean_content.strip().replace("\n", " ")
                if not content:
                    continue
                collected.append((message.author.display_name, clip_units(content, 180)))
                if len(collected) >= limit:
                    break
        except discord.HTTPException:
            log.warning("履歴を取得できませんでした channel=%s", getattr(channel, "id", "?"))
            return []
        collected.reverse()
        return collected
