"""General AI chat: mentions, replies, /ask, /chat, /画像, and /reset."""

import asyncio
import io
import logging
import time
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands

from bot.ai import AIError, ChatReply, explicit_draw_request, image_ack, search_ack
from bot.config import guild_allowed
from bot.context import (
    background_lines,
    build_api_messages,
    format_channel_context,
    managed_role_ids_from_message,
    refers_to_picture,
    strip_bot_mention,
    trim_history,
)
from bot.guards import can_manage, reject_if_not_allowed
from bot.memory import (
    cap_memory_facts,
    extraction_prompt,
    forget_reply,
    format_memory_background,
    list_reply,
    memories_matching,
    memory_log_line,
    parse_memory_command,
    parse_memory_response,
    plan_changes,
    schedule_background,
)
from bot.helptext import help_text
from bot.messaging import SILENT_MENTIONS, add_reaction, deliver_channel, deliver_interaction
from bot.social import (
    channel_for_history,
    is_thread_channel,
    message_sticker_note,
    reaction_fallback,
    reaction_for,
    social_background,
    thread_is_private,
)
from bot.ratelimit import rate_limit_message
from bot.text import clip_units
from bot.vision import (
    MAX_IMAGE_BYTES,
    MAX_IMAGES,
    ImageBatch,
    ImageCandidate,
    ImageSkip,
    fetch_https_image,
    memory_user_text,
    prepare_batch,
    worth_reading,
)

log = logging.getLogger(__name__)

_EMPTY_MENTION = "はい、どうしたの？聞きたいことを書いてね。"
_GENERIC_ERROR = "応答中にエラーが起きました。しばらくしてからもう一度試してください。"
_DM_ONLY = "このボットはサーバーの中だけで使えます。"
_IMAGE_UNREADABLE = "この画像は読めなかったよ。png、jpg、webp、gif で、8MB までのものを送ってね。"
_IMAGE_OFF = "絵を描く機能は今オフだよ。"
_DRAW_LINE = "描いたよ。"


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
        command = parse_memory_command(text) if self.bot.settings.memory_enabled else None
        if command is not None and message.guild is not None:
            reply_text = await self._memory_command(message.guild.id, message.author.id, command)
            await deliver_channel(message.channel, reply_text, reply_to=message, allowed_mentions=SILENT_MENTIONS)
            return
        sticker_note = message_sticker_note(getattr(message, "stickers", None))
        if not text and sticker_note:
            text = sticker_note
        own_visual = bool(getattr(message, "attachments", None)) or bool(getattr(message, "embeds", None))
        plan = reaction_for(text) if self.bot.settings.enable_reactions else None
        if plan is not None and plan.only and not own_visual and not sticker_note:
            if await add_reaction(message, plan.emoji):
                log.info("reaction: %s only", plan.emoji)
                return
            await deliver_channel(
                message.channel,
                reaction_fallback(plan.emoji),
                reply_to=message,
                allowed_mentions=SILENT_MENTIONS,
            )
            return
        replied = await self._resolve_reference(message)
        images = await self._images_from_message(message, text, replied)
        if not text and images.accepted == 0:
            notice = _IMAGE_UNREADABLE if images.unreadable else _EMPTY_MENTION
            await deliver_channel(message.channel, notice, reply_to=message, allowed_mentions=SILENT_MENTIONS)
            return
        async with message.channel.typing():
            try:
                async def send_ack(ack: str) -> None:
                    await deliver_channel(
                        message.channel, ack, reply_to=message, allowed_mentions=SILENT_MENTIONS
                    )

                reply = await self._compose(
                    channel=message.channel,
                    user_id=message.author.id,
                    author_name=message.author.display_name,
                    text=text,
                    skip_message_id=message.id,
                    images=images,
                    reply_message=replied,
                    guild_id=message.guild.id if message.guild is not None else None,
                    social_context=self._social_context(message.author, message.guild, message.channel, message),
                    on_search=self._search_hook(send_ack, text or str(message.id)),
                    on_image=self._image_hook(send_ack, text or str(message.id)),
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
            await self._send_reply(message.channel, reply, reply_to=message)
            await self._react_alongside(message, text, images.accepted or own_visual)

    @app_commands.command(name="ask", description="AIに質問します")
    @app_commands.guild_only()
    @app_commands.describe(質問="聞きたいこと", 画像="見てほしい画像")
    async def ask(
        self,
        interaction: discord.Interaction,
        質問: str,
        画像: discord.Attachment | None = None,
    ) -> None:
        await self._handle_ask(interaction, 質問, attachment=画像)

    @app_commands.command(name="chat", description="AIと会話します（/ask と同じ）")
    @app_commands.guild_only()
    @app_commands.describe(質問="聞きたいこと", 画像="見てほしい画像")
    async def chat(
        self,
        interaction: discord.Interaction,
        質問: str,
        画像: discord.Attachment | None = None,
    ) -> None:
        await self._handle_ask(interaction, 質問, attachment=画像)

    @app_commands.command(name="画像", description="絵を1枚描きます")
    @app_commands.guild_only()
    @app_commands.describe(プロンプト="描いてほしい絵")
    async def draw(self, interaction: discord.Interaction, プロンプト: str) -> None:
        await self._handle_draw(interaction, プロンプト)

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
        text = help_text(
            enable_recruit=settings.enable_recruit,
            enable_schedule=settings.enable_schedule,
            enable_image_gen=settings.enable_image_gen,
        )
        await interaction.response.send_message(text, ephemeral=True)

    async def _handle_ask(
        self,
        interaction: discord.Interaction,
        question: str,
        *,
        attachment: discord.Attachment | None = None,
    ) -> None:
        if await reject_if_not_allowed(interaction):
            return
        question = question.strip()
        if (
            question
            and attachment is None
            and self.bot.settings.memory_enabled
            and interaction.guild_id is not None
        ):
            command = parse_memory_command(question)
            if command is not None:
                reply_text = await self._memory_command(interaction.guild_id, interaction.user.id, command)
                await interaction.response.send_message(reply_text, ephemeral=True)
                return
        if not question and attachment is None:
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
                images = await self._images_from_attachments([attachment] if attachment is not None else [])
                if not question and images.accepted == 0:
                    await interaction.followup.send(_IMAGE_UNREADABLE if images.unreadable else "質問を書いてください。")
                    return

                async def send_ack(ack: str) -> None:
                    await interaction.followup.send(ack, allowed_mentions=SILENT_MENTIONS)

                reply = await self._compose(
                    channel=channel,
                    user_id=interaction.user.id,
                    author_name=interaction.user.display_name,
                    text=question,
                    skip_message_id=None,
                    images=images,
                    guild_id=interaction.guild_id,
                    social_context=self._social_context(
                        interaction.user, interaction.guild, channel, None
                    ),
                    on_search=self._search_hook(send_ack, question or str(interaction.user.id)),
                    on_image=self._image_hook(send_ack, question or str(interaction.user.id)),
                )
        except AIError as exc:
            await interaction.followup.send(exc.user_message)
            return
        except Exception:
            log.exception("会話の応答に失敗しました")
            await interaction.followup.send(_GENERIC_ERROR)
            return
        await self._send_interaction(interaction, reply)

    async def _handle_draw(self, interaction: discord.Interaction, prompt: str) -> None:
        if await reject_if_not_allowed(interaction):
            return
        prompt = prompt.strip()
        if not self.bot.settings.enable_image_gen:
            await interaction.response.send_message(_IMAGE_OFF, ephemeral=True)
            return
        if not prompt:
            await interaction.response.send_message("何を描くか書いてね。", ephemeral=True)
            return
        if len(prompt) > 1000:
            await interaction.response.send_message("プロンプトは1000文字以内にしてね。", ephemeral=True)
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
                data, filename = await self.bot.ai.generate_image(prompt, user_id=interaction.user.id)
                await self.bot.db.add_exchange(
                    interaction.channel_id,
                    interaction.user.id,
                    interaction.user.display_name,
                    prompt,
                    _DRAW_LINE,
                )
        except AIError as exc:
            await interaction.followup.send(exc.user_message)
            return
        except Exception:
            log.exception("画像の生成に失敗しました")
            await interaction.followup.send(_GENERIC_ERROR)
            return
        file = discord.File(io.BytesIO(data), filename=filename)
        await deliver_interaction(interaction, _DRAW_LINE, allowed_mentions=SILENT_MENTIONS, file=file)

    async def _compose(
        self,
        *,
        channel,
        user_id: int,
        author_name: str,
        text: str,
        skip_message_id: int | None,
        images: ImageBatch | None = None,
        reply_message=None,
        guild_id: int | None = None,
        social_context: str = "",
        on_search=None,
        on_image=None,
    ) -> ChatReply:
        settings = self.bot.settings
        history = await self.bot.db.get_turns(channel.id, user_id, limit=max(settings.max_context_messages * 2, 1))
        history = trim_history(
            history,
            max_messages=settings.max_context_messages,
            max_chars=settings.max_context_chars,
        )
        recent = await self._recent(channel_for_history(channel), skip_message_id, history, reply_message)
        batch = images or ImageBatch([], 0, 0, 0, False)
        log.info(
            "vision: %s images (source=%s)",
            batch.accepted,
            batch.source or "none",
        )
        model_text = text.strip() or ("この画像について教えて。" if batch.accepted else "")
        if batch.truncated:
            model_text = f"{model_text}\n（画像は{MAX_IMAGES}枚まで見た）".strip()
        draw_request = settings.enable_image_gen and explicit_draw_request(text)
        remembered = await self._speaker_memories(guild_id, user_id)
        messages = build_api_messages(
            system_prompt=settings.system_prompt,
            history=history,
            channel_context=format_channel_context(recent),
            author_name=author_name,
            user_text=model_text,
            images=batch.data_urls or None,
            allow_image_tool=draw_request,
            user_memory=format_memory_background(remembered),
            social_context=social_context,
        )
        reply = await self.bot.ai.respond(
            messages,
            user_id=user_id,
            on_search=on_search,
            on_image=on_image if draw_request else None,
            user_text=text,
        )
        visible = reply.text
        if batch.unreadable:
            visible = f"{visible}\n一部の画像は読めなかったよ。"
        await self.bot.db.add_exchange(
            channel.id,
            user_id,
            author_name,
            memory_user_text(text, batch.accepted),
            visible,
        )
        self._schedule_memory(
            guild_id=guild_id,
            user_id=user_id,
            author_name=author_name,
            user_text=model_text,
            reply_text=visible,
            recent=recent,
        )
        return ChatReply(text=visible, image=reply.image, filename=reply.filename, searched=reply.searched)

    def _social_context(self, author, guild, channel, message) -> str:
        settings = self.bot.settings
        stickers = getattr(message, "stickers", None) if message is not None else None
        if is_thread_channel(channel):
            parent = getattr(channel, "parent", None)
            log.info(
                "thread: id=%s parent=%s private=%s",
                getattr(channel, "id", "?"),
                getattr(parent, "id", "?"),
                thread_is_private(channel),
            )
        return social_background(
            members_enabled=settings.discord_members_intent,
            presence_enabled=settings.discord_presence_intent,
            emoji_enabled=settings.enable_custom_emoji,
            author=author,
            guild=guild,
            channel=channel,
            stickers=stickers,
        )

    async def _react_alongside(self, message, text: str, image_count: int) -> None:
        if not self.bot.settings.enable_reactions or image_count:
            return
        plan = reaction_for(text)
        if plan is None or plan.only:
            return
        if await add_reaction(message, plan.emoji):
            log.info("reaction: %s with-text", plan.emoji)

    async def _speaker_memories(self, guild_id: int | None, user_id: int) -> list[str]:
        settings = self.bot.settings
        if not settings.memory_enabled or guild_id is None:
            return []
        stored = await self.bot.db.list_memories(guild_id, user_id)
        return cap_memory_facts(
            [item.fact for item in stored],
            max_facts=settings.memory_max_facts,
            max_chars=settings.memory_max_chars,
        )

    async def _memory_command(self, guild_id: int, user_id: int, command) -> str:
        stored = await self.bot.db.list_memories(guild_id, user_id)
        if command.kind == "list":
            shown = cap_memory_facts(
                [item.fact for item in stored],
                max_facts=self.bot.settings.memory_max_facts,
                max_chars=self.bot.settings.memory_max_chars,
            )
            return list_reply(shown)
        if command.kind == "forget_all":
            deleted = await self.bot.db.delete_all_memories(guild_id, user_id)
            if deleted:
                log.info(memory_log_line(0, deleted, user_id))
            return forget_reply(deleted, all_of_them=True)
        matched = memories_matching(stored, command.query)
        deleted = await self.bot.db.delete_memories(guild_id, user_id, [item.id for item in matched])
        if deleted:
            log.info(memory_log_line(0, deleted, user_id))
        return forget_reply(deleted, all_of_them=False)

    def _schedule_memory(
        self,
        *,
        guild_id: int | None,
        user_id: int,
        author_name: str,
        user_text: str,
        reply_text: str,
        recent: list[tuple[str, str]],
    ) -> None:
        settings = self.bot.settings
        if not settings.memory_enabled or guild_id is None or not (user_text or "").strip():
            return
        schedule_background(
            self._extract_memory(
                guild_id=guild_id,
                user_id=user_id,
                author_name=author_name,
                user_text=user_text,
                reply_text=reply_text,
                recent=recent,
            )
        )

    async def _extract_memory(
        self,
        *,
        guild_id: int,
        user_id: int,
        author_name: str,
        user_text: str,
        reply_text: str,
        recent: list[tuple[str, str]],
    ) -> None:
        try:
            existing = await self.bot.db.list_memories(guild_id, user_id)
            prompt = extraction_prompt(
                author_name=author_name,
                user_text=user_text,
                reply_text=reply_text,
                recent=recent,
                existing=existing[: self.bot.settings.memory_max_facts],
            )
            raw = await self.bot.ai.extract_memories(prompt)
            proposed = parse_memory_response(raw)
            plan = plan_changes(existing, proposed)
            if plan.skipped_sensitive:
                log.info("memory: skipped sensitive (user=%s) count=%s", user_id, plan.skipped_sensitive)
            if not plan.add and not plan.update and not plan.remove:
                return
            added, removed = await self.bot.db.apply_memory_plan(
                guild_id,
                user_id,
                plan,
                max_facts=self.bot.settings.memory_max_facts,
            )
            if added or removed or plan.update:
                log.info(memory_log_line(added, removed, user_id))
        except Exception as exc:
            log.warning("memory: extract failed (user=%s) type=%s", user_id, type(exc).__name__)

    def _search_hook(self, send, seed: str):
        loop = asyncio.get_running_loop()
        ack = search_ack(seed, self.bot.settings.search_acks)

        def on_search() -> None:
            future = asyncio.run_coroutine_threadsafe(send(ack), loop)
            try:
                future.result(timeout=20)
            except Exception:
                log.warning("検索のあいづちを送れませんでした", exc_info=True)

        return on_search

    def _image_hook(self, send, seed: str):
        loop = asyncio.get_running_loop()
        ack = image_ack(seed, self.bot.settings.image_acks)

        def on_image() -> None:
            future = asyncio.run_coroutine_threadsafe(send(ack), loop)
            try:
                future.result(timeout=20)
            except Exception:
                log.warning("絵のあいづちを送れませんでした", exc_info=True)

        return on_image

    async def _images_from_message(self, message: discord.Message, text: str, replied=None) -> ImageBatch:
        own = await self._images_from_parts(list(message.attachments), list(message.embeds), "attachment")
        if own.accepted:
            return own
        if replied is not None:
            reply_batch = await self._images_from_parts(
                list(replied.attachments), list(replied.embeds), "reply"
            )
            if reply_batch.accepted:
                return reply_batch
        if not refers_to_picture(text):
            return ImageBatch([], 0, 0, 0, False, "")
        recent = await self._iter_channel(message.channel, message.id)
        author_id = getattr(message.author, "id", None)
        ordered = sorted(recent, key=lambda item: 0 if getattr(item.author, "id", None) == author_id else 1)
        attachments = []
        embeds = []
        for item in ordered:
            attachments.extend(list(item.attachments))
            embeds.extend(list(item.embeds))
        return await self._images_from_parts(attachments, embeds, "recent")

    async def _resolve_reference(self, message: discord.Message):
        reference = message.reference
        if reference is None or reference.message_id is None:
            return None
        resolved = reference.resolved
        if isinstance(resolved, discord.Message):
            return resolved
        try:
            return await message.channel.fetch_message(reference.message_id)
        except discord.Forbidden:
            log.warning("返信先を読めません。Read Message History が必要です")
            return None
        except discord.HTTPException:
            log.warning("返信先を取得できませんでした")
            return None

    async def _images_from_attachments(self, attachments: list[discord.Attachment]) -> ImageBatch:
        return await self._images_from_parts(attachments, [], "attachment")

    async def _images_from_parts(self, attachments, embeds, source: str) -> ImageBatch:
        candidates: list[ImageCandidate] = []
        unreadable = 0
        skipped = 0
        for attachment in attachments:
            filename = attachment.filename or ""
            content_type = getattr(attachment, "content_type", None)
            if not worth_reading(filename, content_type):
                skipped += 1
                log.info("vision: skip name=%s type=%s reason=not-image", filename or "?", content_type or "")
                continue
            if attachment.size and attachment.size > MAX_IMAGE_BYTES:
                unreadable += 1
                log.info("vision: skip name=%s reason=too-large", filename or "?")
                continue
            try:
                data = await attachment.read()
            except (discord.HTTPException, OSError):
                unreadable += 1
                log.info("vision: skip name=%s reason=read-failed", filename or "?")
                continue
            candidates.append(ImageCandidate(filename or "photo", content_type, data))
        for embed in embeds:
            for media in (embed.image, embed.thumbnail):
                url = getattr(media, "url", None) if media is not None else None
                if not isinstance(url, str) or not url.startswith("https://"):
                    continue
                try:
                    data, content_type = await asyncio.to_thread(fetch_https_image, url)
                except ImageSkip:
                    unreadable += 1
                    continue
                name = url.rsplit("/", 1)[-1] or "embed"
                candidates.append(ImageCandidate(name, content_type, data))
        batch = prepare_batch(candidates)
        return ImageBatch(
            data_urls=batch.data_urls,
            accepted=batch.accepted,
            unreadable=batch.unreadable + unreadable,
            skipped_non_image=batch.skipped_non_image + skipped,
            truncated=batch.truncated,
            source=source if batch.accepted else "",
        )

    async def _send_reply(self, channel, reply: ChatReply, *, reply_to: discord.Message | None) -> None:
        file = discord.File(io.BytesIO(reply.image), filename=reply.filename) if reply.image else None
        if not (reply.text or "").strip() and file is None:
            log.warning("Discordへ投稿しませんでした reason=empty text_len=0")
            return
        posted = await deliver_channel(channel, reply.text, reply_to=reply_to, allowed_mentions=SILENT_MENTIONS, file=file)
        if posted:
            log.info("Discordへ投稿 text_len=%s image=%s", len(reply.text or ""), bool(reply.image))
        else:
            log.warning("Discordへ投稿しませんでした reason=send-failed text_len=%s", len(reply.text or ""))

    async def _send_interaction(self, interaction: discord.Interaction, reply: ChatReply) -> None:
        file = discord.File(io.BytesIO(reply.image), filename=reply.filename) if reply.image else None
        if not (reply.text or "").strip() and file is None:
            log.warning("Discordへ投稿しませんでした reason=empty text_len=0")
            return
        await deliver_interaction(interaction, reply.text, allowed_mentions=SILENT_MENTIONS, file=file)
        log.info("Discordへ投稿 text_len=%s image=%s", len(reply.text or ""), bool(reply.image))

    async def _recent(self, channel, skip_message_id: int | None, history, reply_message=None) -> list[tuple[str, str]]:
        settings = self.bot.settings
        messages = await self._iter_channel(channel, skip_message_id)
        lines = []
        for message in messages:
            lines.append(self._line_from(message))
        reply_id = getattr(reply_message, "id", None)
        if reply_message is not None:
            lines.append(self._line_from(reply_message))
        return background_lines(
            [item for item in lines if item is not None],
            history=history,
            reply_id=reply_id,
            limit=settings.recent_channel_messages,
            max_chars=settings.context_chars,
        )

    def _line_from(self, message):
        content = (getattr(message, "clean_content", None) or "").strip()
        if not content:
            if list(getattr(message, "attachments", []) or []) or list(getattr(message, "embeds", []) or []):
                content = "[画像]"
            else:
                return None
        return (message.id, getattr(message.author, "display_name", "") or "ユーザー", content)

    async def _iter_channel(self, channel, skip_message_id: int | None):
        channel = channel_for_history(channel)
        settings = self.bot.settings
        limit = settings.recent_channel_messages
        if limit <= 0 or channel is None or not hasattr(channel, "history"):
            return []
        cutoff = None
        if settings.context_minutes > 0:
            cutoff = datetime.now(timezone.utc) - timedelta(minutes=settings.context_minutes)
        found = []
        try:
            async for message in channel.history(limit=limit + 5):
                if skip_message_id is not None and message.id == skip_message_id:
                    continue
                created = getattr(message, "created_at", None)
                if created is not None and cutoff is not None and created < cutoff:
                    break
                found.append(message)
                if len(found) >= limit:
                    break
        except discord.Forbidden:
            log.warning(
                "チャンネル履歴を読めません。Read Message History が必要です channel=%s",
                getattr(channel, "id", "?"),
            )
            return []
        except discord.HTTPException:
            log.warning("チャンネル履歴を取得できませんでした channel=%s", getattr(channel, "id", "?"))
            return []
        return found
