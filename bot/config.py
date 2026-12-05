"""Environment configuration. Secrets stay in the environment, never in git."""

import os
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_SEARCH_ACKS = (
    "少し調べてみますね。",
    "確認してみますね。",
    "調べてみます。",
)
DEFAULT_IMAGE_ACKS = (
    "描いてみますね。",
    "絵にしてみますね。",
    "描きますね。",
)

DEFAULT_SYSTEM_PROMPT = """\
あなたは友好的でカジュアルな日本語のアシスタントです。
友達に話しかけるような自然な口調で答えてください。丁寧すぎず、でも乱暴にはしません。
絵文字は控えめに、必要なときだけ使います。

聞かれたことには、まず結論から短く答え、必要なときだけ手順や補足を足します。
わからないこと、自信がないことは、そのように伝えます。知ったかぶりはしません。
相手が日本語以外で話したら、その言語に合わせてかまいません。

これはDiscordのチャットです。読みやすい長さで、チャットにそのまま貼れる形で返してください。
@everyone や @here は使わないでください。
"""

_TRUE = {"1", "true", "yes", "on", "y"}
_FALSE = {"0", "false", "no", "off", "n"}
_EFFORTS = {"low", "medium", "high", "xhigh"}
_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR"}


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    discord_token: str
    xai_api_key: str
    xai_base_url: str
    xai_model: str
    xai_reasoning_effort: str
    xai_max_tokens: int
    xai_temperature: float
    xai_timeout_seconds: float
    enable_web_search: bool
    enable_x_search: bool
    xai_max_tool_calls: int
    xai_vision_model: str
    enable_image_gen: bool
    xai_image_model: str
    image_gen_daily_limit: int
    allowed_guild_ids: frozenset[int]
    system_prompt: str
    persona_source: str
    search_acks: tuple[str, ...]
    image_acks: tuple[str, ...]
    max_context_messages: int
    max_context_chars: int
    recent_channel_messages: int
    context_minutes: int
    context_chars: int
    memory_enabled: bool
    memory_max_facts: int
    memory_max_chars: int
    memory_model: str
    rate_limit_user_count: int
    rate_limit_user_window_seconds: float
    rate_limit_channel_count: int
    rate_limit_channel_window_seconds: float
    enable_recruit: bool
    enable_schedule: bool
    reminder_lead: timedelta
    reminder_grace: timedelta
    reminder_poll_seconds: float
    event_duration_minutes: int
    timezone: str
    db_path: str
    log_level: str
    gateway_watchdog_seconds: float
    discord_members_intent: bool
    discord_presence_intent: bool
    enable_reactions: bool
    enable_custom_emoji: bool

    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


def guild_allowed(allowed: frozenset[int], guild_id: int | None) -> bool:
    return guild_id is not None and guild_id in allowed


def load_settings(environ: dict[str, str] | None = None) -> Settings:
    env = os.environ if environ is None else environ
    token = _required(env, "DISCORD_TOKEN", "Discord Developer Portal の Bot ページでトークンをコピーしてください。")
    api_key = _required(env, "XAI_API_KEY", "https://console.x.ai/ の API Keys で発行してください。")
    timezone = _text(env, "TIMEZONE", "Asia/Tokyo")
    try:
        ZoneInfo(timezone)
    except ZoneInfoNotFoundError as exc:
        raise ConfigError(f"TIMEZONE が正しくありません: {timezone}") from exc

    return Settings(
        discord_token=token,
        xai_api_key=api_key,
        xai_base_url=_text(env, "XAI_BASE_URL", "https://api.x.ai/v1").rstrip("/"),
        xai_model=_text(env, "XAI_MODEL", "grok-4.7"),
        xai_reasoning_effort=_effort(env),
        xai_max_tokens=_int(env, "XAI_MAX_TOKENS", 1024, minimum=64, maximum=8192),
        xai_temperature=_float(env, "XAI_TEMPERATURE", 0.7, minimum=0.0, maximum=2.0),
        xai_timeout_seconds=_float(env, "XAI_TIMEOUT_SECONDS", 90.0, minimum=10.0, maximum=600.0),
        enable_web_search=_bool(env, "ENABLE_WEB_SEARCH", True),
        enable_x_search=_bool(env, "ENABLE_X_SEARCH", True),
        xai_max_tool_calls=_int(env, "XAI_MAX_TOOL_CALLS", 5, minimum=1, maximum=20),
        xai_vision_model=env.get("XAI_VISION_MODEL", "").strip(),
        enable_image_gen=_bool(env, "ENABLE_IMAGE_GEN", True),
        xai_image_model=_text(env, "XAI_IMAGE_MODEL", "grok-imagine-image-2.0"),
        image_gen_daily_limit=_int(env, "IMAGE_GEN_DAILY_LIMIT", 20, minimum=1, maximum=200),
        allowed_guild_ids=_guild_ids(env.get("ALLOWED_GUILD_IDS", "")),
        system_prompt=(_loaded := _system_prompt(env))[0],
        persona_source=_loaded[1],
        search_acks=_phrases(env, "ACK_SEARCH", DEFAULT_SEARCH_ACKS),
        image_acks=_phrases(env, "ACK_IMAGE", DEFAULT_IMAGE_ACKS),
        max_context_messages=_int(env, "MAX_CONTEXT_MESSAGES", 12, minimum=1, maximum=40),
        max_context_chars=_int(env, "MAX_CONTEXT_CHARS", 12000, minimum=500, maximum=100000),
        recent_channel_messages=_context_messages(env),
        context_minutes=_int(env, "CONTEXT_MINUTES", 30, minimum=0, maximum=240),
        context_chars=_int(env, "CONTEXT_CHARS", 4000, minimum=200, maximum=20000),
        memory_enabled=_bool(env, "MEMORY_ENABLED", True),
        memory_max_facts=_int(env, "MEMORY_MAX_FACTS", 30, minimum=1, maximum=100),
        memory_max_chars=_int(env, "MEMORY_MAX_CHARS", 2000, minimum=200, maximum=20000),
        memory_model=env.get("MEMORY_MODEL", "").strip(),
        rate_limit_user_count=_int(env, "RATE_LIMIT_USER_COUNT", 6, minimum=1, maximum=100),
        rate_limit_user_window_seconds=_float(
            env, "RATE_LIMIT_USER_WINDOW_SECONDS", 60.0, minimum=1.0, maximum=3600.0
        ),
        rate_limit_channel_count=_int(env, "RATE_LIMIT_CHANNEL_COUNT", 20, minimum=1, maximum=300),
        rate_limit_channel_window_seconds=_float(
            env, "RATE_LIMIT_CHANNEL_WINDOW_SECONDS", 60.0, minimum=1.0, maximum=3600.0
        ),
        enable_recruit=_bool(env, "ENABLE_RECRUIT", False),
        enable_schedule=_bool(env, "ENABLE_SCHEDULE", False),
        reminder_lead=timedelta(minutes=_int(env, "REMINDER_LEAD_MINUTES", 10, minimum=1, maximum=180)),
        reminder_grace=timedelta(minutes=_int(env, "REMINDER_GRACE_MINUTES", 30, minimum=1, maximum=240)),
        reminder_poll_seconds=_float(env, "REMINDER_POLL_SECONDS", 30.0, minimum=5.0, maximum=600.0),
        event_duration_minutes=_int(env, "EVENT_DURATION_MINUTES", 120, minimum=15, maximum=10080),
        timezone=timezone,
        db_path=_text(env, "DB_PATH", "data/bot.db"),
        log_level=_log_level(env),
        gateway_watchdog_seconds=_float(
            env, "GATEWAY_WATCHDOG_SECONDS", 120.0, minimum=30.0, maximum=600.0
        ),
        discord_members_intent=_bool(env, "DISCORD_MEMBERS_INTENT", False),
        discord_presence_intent=_bool(env, "DISCORD_PRESENCE_INTENT", False),
        enable_reactions=_bool(env, "ENABLE_REACTIONS", True),
        enable_custom_emoji=_bool(env, "ENABLE_CUSTOM_EMOJI", True),
    )


def _required(env: dict[str, str], key: str, hint: str) -> str:
    value = env.get(key, "").strip()
    if not value:
        raise ConfigError(f"{key} が空です。{hint}")
    return value


def _text(env: dict[str, str], key: str, default: str) -> str:
    value = env.get(key, "").strip()
    return value or default


def _context_messages(env: dict[str, str]) -> int:
    if env.get("CONTEXT_MESSAGES", "").strip():
        return _int(env, "CONTEXT_MESSAGES", 15, minimum=0, maximum=50)
    return _int(env, "RECENT_CHANNEL_MESSAGES", 15, minimum=0, maximum=50)


def _phrases(env: dict[str, str], key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = env.get(key, "").strip()
    if not raw:
        return default
    parts = tuple(part.strip() for part in raw.split("|") if part.strip())
    return parts or default


def persona_status_line(settings: Settings) -> str:
    """Source only. Never include the prompt text."""
    return f"人格: {settings.persona_source}"


def _system_prompt(env: dict[str, str]) -> tuple[str, str]:
    inline = env.get("SYSTEM_PROMPT", "").strip()
    if inline:
        return inline, f"SYSTEM_PROMPT ({len(inline)}文字)"
    path = env.get("SYSTEM_PROMPT_FILE", "").strip()
    if not path:
        return DEFAULT_SYSTEM_PROMPT.strip(), "内蔵デフォルト"
    file = Path(path)
    if not file.is_file():
        raise ConfigError(f"SYSTEM_PROMPT_FILE が見つかりません: {path}")
    text = file.read_text(encoding="utf-8").strip()
    if not text:
        raise ConfigError("SYSTEM_PROMPT_FILE が空です。")
    return text, f"{file.name} ({len(text)}文字)"


def _guild_ids(raw: str) -> frozenset[int]:
    if not raw.strip():
        raise ConfigError(
            "ALLOWED_GUILD_IDS が空です。ボットを動かしてよいサーバーIDを、カンマ区切りで設定してください。"
        )
    ids: list[int] = []
    for part in raw.split(","):
        item = part.strip()
        if not item:
            continue
        if not item.isdigit():
            raise ConfigError(f"ALLOWED_GUILD_IDS に数字でない値があります: {item}")
        ids.append(int(item))
    if not ids:
        raise ConfigError("ALLOWED_GUILD_IDS が空です。サーバーIDを1つ以上入れてください。")
    return frozenset(ids)


def _bool(env: dict[str, str], key: str, default: bool) -> bool:
    raw = env.get(key, "").strip().lower()
    if not raw:
        return default
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    raise ConfigError(f"{key} は true か false にしてください。")


def _int(env: dict[str, str], key: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = env.get(key, "").strip()
    if not raw:
        value = default
    else:
        try:
            value = int(raw)
        except ValueError as exc:
            raise ConfigError(f"{key} は整数にしてください。") from exc
    if not minimum <= value <= maximum:
        raise ConfigError(f"{key} は {minimum} から {maximum} の範囲にしてください。")
    return value


def _float(env: dict[str, str], key: str, default: float, *, minimum: float, maximum: float) -> float:
    raw = env.get(key, "").strip()
    if not raw:
        value = default
    else:
        try:
            value = float(raw)
        except ValueError as exc:
            raise ConfigError(f"{key} は数値にしてください。") from exc
    if not minimum <= value <= maximum:
        raise ConfigError(f"{key} は {minimum} から {maximum} の範囲にしてください。")
    return value


def _effort(env: dict[str, str]) -> str:
    value = env.get("XAI_REASONING_EFFORT", "").strip().lower() or "low"
    if value not in _EFFORTS:
        raise ConfigError("XAI_REASONING_EFFORT は low, medium, high, xhigh のいずれかです。")
    return value


def _log_level(env: dict[str, str]) -> str:
    value = env.get("LOG_LEVEL", "").strip().upper() or "INFO"
    if value not in _LOG_LEVELS:
        raise ConfigError("LOG_LEVEL は DEBUG, INFO, WARNING, ERROR のいずれかです。")
    return value
