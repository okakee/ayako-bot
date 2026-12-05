"""Process entry. `python -m bot` starts the bot. `--check` only validates config."""

import logging
import sys

from dotenv import load_dotenv

from bot.config import ConfigError, Settings, load_settings, persona_status_line
from bot.social import intent_log_line
from bot.db import Database
from bot.modules import enabled_cogs

log = logging.getLogger(__name__)


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("discord.http").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("openai").setLevel(logging.WARNING)


def run_check(settings: Settings) -> int:
    db = Database(settings.db_path)
    db.close()
    names = ", ".join(enabled_cogs(enable_recruit=settings.enable_recruit, enable_schedule=settings.enable_schedule))
    ids = ", ".join(str(guild_id) for guild_id in sorted(settings.allowed_guild_ids))
    print("設定は問題ありません。")
    print(persona_status_line(settings))
    print(f"モデル: {settings.xai_model}")
    print(f"許可サーバー: {ids}")
    print(f"有効なモジュール: {names}")
    print(
        intent_log_line(
            members=settings.discord_members_intent,
            presences=settings.discord_presence_intent,
            reactions=settings.enable_reactions,
            custom_emoji=settings.enable_custom_emoji,
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"設定エラー: {exc}", file=sys.stderr)
        return 1
    if "--check" in args:
        return run_check(settings)
    configure_logging(settings.log_level)
    from bot.app import run_bot

    return run_bot(settings)


if __name__ == "__main__":
    raise SystemExit(main())
