"""Guild allowlist and permission checks shared by commands and buttons."""

import discord

from bot.config import guild_allowed
from bot.logic.errors import ActionError


def rejection_message(guild_id: int | None) -> str:
    if guild_id is None:
        return "このボットはサーバーの中だけで使えます。"
    return "このサーバーでは使えません。"


async def reject_if_not_allowed(interaction: discord.Interaction) -> bool:
    """Return True when the interaction was rejected."""
    settings = interaction.client.settings
    if guild_allowed(settings.allowed_guild_ids, interaction.guild_id):
        return False
    if not interaction.response.is_done():
        await interaction.response.send_message(rejection_message(interaction.guild_id), ephemeral=True)
    return True


def can_manage(interaction: discord.Interaction) -> bool:
    return can_manage_member(interaction.user)


def can_manage_member(member) -> bool:
    permissions = getattr(member, "guild_permissions", None)
    if permissions is None:
        return False
    return bool(permissions.manage_messages or permissions.administrator)


async def send_action_error(interaction: discord.Interaction, exc: ActionError) -> None:
    try:
        if interaction.response.is_done():
            await interaction.followup.send(exc.message, ephemeral=True)
        else:
            await interaction.response.send_message(exc.message, ephemeral=True)
    except discord.HTTPException:
        pass
