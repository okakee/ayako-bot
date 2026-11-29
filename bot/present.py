"""Turn plain embed dicts into discord.py embeds."""

import discord


def embed_from_dict(data: dict) -> discord.Embed:
    description = data.get("description") or None
    embed = discord.Embed(title=data["title"], description=description, color=data.get("color", 0x5865F2))
    for field in data.get("fields", []):
        embed.add_field(name=field["name"], value=field["value"], inline=field.get("inline", False))
    footer = data.get("footer")
    if footer:
        embed.set_footer(text=footer)
    timestamp = data.get("timestamp")
    if timestamp is not None:
        embed.timestamp = timestamp
    return embed
