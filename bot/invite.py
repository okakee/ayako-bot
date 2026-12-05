"""Invite URL bits. Kept in code so the README numbers stay honest."""

ADD_REACTIONS = 1 << 6
VIEW_CHANNEL = 1 << 10
SEND_MESSAGES = 1 << 11
EMBED_LINKS = 1 << 14
ATTACH_FILES = 1 << 15
READ_MESSAGE_HISTORY = 1 << 16
USE_EXTERNAL_EMOJIS = 1 << 18
USE_APPLICATION_COMMANDS = 1 << 31
MANAGE_EVENTS = 1 << 33
USE_EXTERNAL_STICKERS = 1 << 37
SEND_MESSAGES_IN_THREADS = 1 << 38

BASE_PERMISSIONS = (
    ADD_REACTIONS
    | VIEW_CHANNEL
    | SEND_MESSAGES
    | EMBED_LINKS
    | ATTACH_FILES
    | READ_MESSAGE_HISTORY
    | USE_EXTERNAL_EMOJIS
    | USE_APPLICATION_COMMANDS
    | USE_EXTERNAL_STICKERS
    | SEND_MESSAGES_IN_THREADS
)


def permission_bits(*, manage_events: bool) -> int:
    if manage_events:
        return BASE_PERMISSIONS | MANAGE_EVENTS
    return BASE_PERMISSIONS


def invite_url(application_id: int, *, manage_events: bool) -> str:
    perms = permission_bits(manage_events=manage_events)
    return (
        "https://discord.com/api/oauth2/authorize"
        f"?client_id={application_id}&permissions={perms}&scope=bot%20applications.commands"
    )
