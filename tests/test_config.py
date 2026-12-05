from pathlib import Path

import pytest

from bot.config import DEFAULT_SYSTEM_PROMPT, ConfigError, guild_allowed, load_settings
from bot.helptext import help_text
from bot.invite import permission_bits
from bot.modules import enabled_cogs

ROOT = Path(__file__).resolve().parents[1]


def _env(**overrides):
    env = {
        "DISCORD_TOKEN": "token",
        "XAI_API_KEY": "key",
        "ALLOWED_GUILD_IDS": "10, 20",
    }
    env.update(overrides)
    return env


def test_defaults_are_a_general_japanese_assistant():
    settings = load_settings(_env())
    assert settings.xai_model == "grok-4.7"
    assert settings.xai_base_url == "https://api.x.ai/v1"
    assert settings.xai_reasoning_effort == "low"
    assert settings.enable_web_search is True
    assert settings.enable_x_search is True
    assert settings.xai_max_tool_calls == 5
    assert settings.xai_vision_model == ""
    assert settings.enable_image_gen is True
    assert settings.xai_image_model == "grok-imagine-image-2.0"
    assert settings.image_gen_daily_limit == 20
    assert settings.memory_enabled is True
    assert settings.memory_max_facts == 30
    assert settings.memory_max_chars == 2000
    assert settings.memory_model == ""
    assert settings.discord_members_intent is False
    assert settings.discord_presence_intent is False
    assert settings.enable_reactions is True
    assert settings.enable_custom_emoji is True
    assert settings.allowed_guild_ids == frozenset({10, 20})
    assert settings.enable_recruit is False
    assert settings.enable_schedule is False
    assert settings.timezone == "Asia/Tokyo"
    assert settings.gateway_watchdog_seconds == 120
    assert settings.persona_source == "内蔵デフォルト"
    assert "アシスタント" in settings.system_prompt
    assert "ゲーム" not in settings.system_prompt
    assert enabled_cogs(enable_recruit=False, enable_schedule=False) == ["chat"]
    assert guild_allowed(settings.allowed_guild_ids, 10)
    assert not guild_allowed(settings.allowed_guild_ids, None)


def test_prompt_file_and_env_priority(tmp_path):
    path = tmp_path / "persona.txt"
    path.write_text("ファイルの人格\n", encoding="utf-8")
    from_file = load_settings(_env(SYSTEM_PROMPT_FILE=str(path)))
    assert from_file.system_prompt == "ファイルの人格"
    assert from_file.persona_source == f"persona.txt ({len('ファイルの人格')}文字)"
    both = load_settings(_env(SYSTEM_PROMPT="環境変数", SYSTEM_PROMPT_FILE=str(path)))
    assert both.system_prompt == "環境変数"
    assert both.persona_source.startswith("SYSTEM_PROMPT (")
    with pytest.raises(ConfigError, match="SYSTEM_PROMPT_FILE"):
        load_settings(_env(SYSTEM_PROMPT_FILE=str(tmp_path / "missing.txt")))


def test_invalid_values_are_explained_in_japanese():
    with pytest.raises(ConfigError, match="DISCORD_TOKEN"):
        load_settings(_env(DISCORD_TOKEN="  "))
    with pytest.raises(ConfigError, match="ALLOWED_GUILD_IDS"):
        load_settings(_env(ALLOWED_GUILD_IDS="abc"))
    with pytest.raises(ConfigError, match="ENABLE_RECRUIT"):
        load_settings(_env(ENABLE_RECRUIT="maybe"))
    with pytest.raises(ConfigError, match="ENABLE_WEB_SEARCH"):
        load_settings(_env(ENABLE_WEB_SEARCH="maybe"))
    with pytest.raises(ConfigError, match="XAI_MAX_TOOL_CALLS"):
        load_settings(_env(XAI_MAX_TOOL_CALLS="0"))
    with pytest.raises(ConfigError, match="TIMEZONE"):
        load_settings(_env(TIMEZONE="Mars/Olympus"))
    enabled = load_settings(_env(ENABLE_RECRUIT="yes", ENABLE_SCHEDULE="on"))
    assert enabled_cogs(enable_recruit=True, enable_schedule=True) == ["chat", "recruit", "schedule"]
    assert enabled.enable_recruit and enabled.enable_schedule


def test_help_mentions_optional_modules_only_when_enabled():
    plain = help_text(enable_recruit=False, enable_schedule=False)
    assert "!ask" in plain
    assert "!reset" in plain
    assert "!help" in plain
    assert "!update" in plain
    assert "/ask" not in plain
    assert "!ヘルプ" not in plain
    assert "募集" not in plain
    full = help_text(enable_recruit=True, enable_schedule=True)
    assert "/募集" in full
    assert "/日程調整" in full


def test_example_persona_matches_the_builtin_prompt():
    text = (ROOT / "persona.example.txt").read_text(encoding="utf-8").strip()
    assert text == DEFAULT_SYSTEM_PROMPT.strip()
    assert "今調べる" not in text
    assert "あとで調べる" not in text


def test_readme_documents_the_invite_permissions():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert str(permission_bits(manage_events=False)) in readme
    assert str(permission_bits(manage_events=True)) in readme
    assert permission_bits(manage_events=False) == 414464724032
    assert permission_bits(manage_events=True) == 423054658624
