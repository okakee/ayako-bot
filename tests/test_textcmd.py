from bot.ai import skip_web_search
from bot.changelog import asks_about_capabilities, feature_context, load_changelog, render_update
from bot.context import strip_bot_mention
from bot.helptext import help_text
from bot.textcmd import parse_text_command, reset_scope, update_count


def test_bang_commands_are_english_and_case_insensitive():
    assert parse_text_command("今夜ひま？") is None
    ask = parse_text_command("!ask 今日の天気")
    assert ask.name == "ask" and ask.args == "今日の天気"
    assert parse_text_command(strip_bot_mention("<@99>!ask 今日の天気", 99)).name == "ask"
    assert parse_text_command(strip_bot_mention("<@99> !ask 今日の天気", 99)).args == "今日の天気"
    assert parse_text_command("！ask 今日の天気").name == "ask"
    assert parse_text_command("!Ask 今日の天気").name == "ask"
    assert parse_text_command("!Update 5").name == "update"
    assert parse_text_command("!Update 5").args == "5"
    assert parse_text_command("!chat 同じ").name == "chat"
    assert parse_text_command("!help").name == "help"
    assert parse_text_command("!ヘルプ").name == "help"
    assert parse_text_command("!画像 白い猫").name == "image"
    assert parse_text_command("!画像 白い猫").args == "白い猫"
    assert parse_text_command("!更新").name == "update"
    assert parse_text_command("!アップデート 2").name == "update"
    assert parse_text_command("!changelog").name == "unknown"
    assert parse_text_command("!news").name == "unknown"
    assert parse_text_command("!foo").name == "unknown"
    assert reset_scope("") == "mine"
    assert reset_scope("channel") == "channel"
    assert reset_scope("チャンネル") == "channel"
    assert reset_scope("somewhere") is None
    assert update_count("") == 3
    assert update_count("5") == 5
    assert update_count("0") is None
    assert update_count("11") is None


def test_update_shows_the_newest_entries_and_capabilities_use_them():
    entries = load_changelog()
    assert entries[0].date == "2026-12-05"
    assert any("!update" in bullet for bullet in entries[0].bullets)
    latest = render_update(entries, 1)
    assert "最近の更新です。" in latest
    assert "2026-12-05" in latest
    assert "2026-11-29" not in latest
    three = render_update(entries, 3)
    assert "2026-11-29" in three
    assert asks_about_capabilities("最近何ができるようになった？")
    assert asks_about_capabilities("何ができるの？")
    assert asks_about_capabilities("アップデートあった？")
    assert not asks_about_capabilities("今夜ひま？")
    assert not asks_about_capabilities("最新ニュースを調べて")
    guide = feature_context("何ができるの？", enable_image_gen=True)
    assert "!ask" in guide
    assert "!help" in guide
    assert "!image" in guide
    assert "!update" in guide
    assert "!ヘルプ" not in guide
    assert "2026-12-05" in guide
    assert "検索はしない" in guide
    assert feature_context("すごいね") == ""
    assert skip_web_search("何ができるの？", [])
    shown = help_text(enable_recruit=False, enable_schedule=False, enable_image_gen=True)
    assert "!image" in shown
    assert "!画像" not in shown
    assert "/画像" not in shown
