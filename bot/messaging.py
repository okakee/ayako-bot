"""Send text that may be longer than Discord's 2000-character limit."""

import logging

import discord

from bot.text import cap_chunks, split_discord_message

log = logging.getLogger(__name__)

SILENT_MENTIONS = discord.AllowedMentions.none()


def chunks_for(text: str) -> list[str]:
    return cap_chunks(split_discord_message(text))


async def resolve_channel(bot: discord.Client, channel_id: int):
    channel = bot.get_channel(channel_id)
    if channel is not None:
        return channel
    try:
        return await bot.fetch_channel(channel_id)
    except discord.HTTPException:
        return None


async def deliver_channel(
    channel,
    text: str,
    *,
    reply_to: discord.Message | None = None,
    allowed_mentions: discord.AllowedMentions | None = None,
    file: discord.File | None = None,
) -> bool:
    chunks = chunks_for(text)
    if not chunks and file is None:
        return False
    if not chunks:
        chunks = ["描いたよ。"]
    kwargs = {}
    if allowed_mentions is not None:
        kwargs["allowed_mentions"] = allowed_mentions
    sent = 0
    try:
        for index, chunk in enumerate(chunks):
            call = dict(kwargs)
            if index == 0 and file is not None:
                call["file"] = file
            if index == 0 and reply_to is not None:
                await reply_to.reply(chunk, mention_author=False, **call)
            else:
                await channel.send(chunk, **call)
            sent += 1
    except discord.Forbidden:
        log.warning("メッセージを送れません。Send Messages、スレッドなら Send Messages in Threads が必要です")
        return sent > 0
    except discord.HTTPException:
        log.exception("Discordへの送信に失敗しました")
        return sent > 0
    return True


async def add_reaction(message, emoji: str) -> bool:
    try:
        await message.add_reaction(emoji)
    except discord.Forbidden:
        log.warning("リアクションを付けられません。Add Reactions が必要です")
        return False
    except discord.HTTPException:
        log.warning("リアクションに失敗しました")
        return False
    return True


async def deliver_interaction(
    interaction: discord.Interaction,
    text: str,
    *,
    allowed_mentions: discord.AllowedMentions | None = None,
    ephemeral: bool = False,
    file: discord.File | None = None,
) -> None:
    chunks = chunks_for(text) or ["（空の返信でした）"]
    kwargs = {"ephemeral": ephemeral}
    if allowed_mentions is not None:
        kwargs["allowed_mentions"] = allowed_mentions
    try:
        first = dict(kwargs)
        if file is not None:
            first["file"] = file
        if interaction.response.is_done():
            await interaction.followup.send(chunks[0], **first)
        else:
            await interaction.response.send_message(chunks[0], **first)
        for chunk in chunks[1:]:
            await interaction.followup.send(chunk, **kwargs)
    except discord.HTTPException:
        log.exception("Discordへの送信に失敗しました")
