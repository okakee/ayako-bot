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
) -> bool:
    chunks = chunks_for(text)
    if not chunks:
        return False
    kwargs = {}
    if allowed_mentions is not None:
        kwargs["allowed_mentions"] = allowed_mentions
    sent = 0
    try:
        for index, chunk in enumerate(chunks):
            if index == 0 and reply_to is not None:
                await reply_to.reply(chunk, mention_author=False, **kwargs)
            else:
                await channel.send(chunk, **kwargs)
            sent += 1
    except discord.HTTPException:
        log.exception("Discordへの送信に失敗しました")
        return sent > 0
    return True


async def deliver_interaction(
    interaction: discord.Interaction,
    text: str,
    *,
    allowed_mentions: discord.AllowedMentions | None = None,
    ephemeral: bool = False,
) -> None:
    chunks = chunks_for(text) or ["（空の返信でした）"]
    kwargs = {"ephemeral": ephemeral}
    if allowed_mentions is not None:
        kwargs["allowed_mentions"] = allowed_mentions
    try:
        if interaction.response.is_done():
            await interaction.followup.send(chunks[0], **kwargs)
        else:
            await interaction.response.send_message(chunks[0], **kwargs)
        for chunk in chunks[1:]:
            await interaction.followup.send(chunk, **kwargs)
    except discord.HTTPException:
        log.exception("Discordへの送信に失敗しました")
