import subprocess
import sys

from tests.conftest import ROOT, base_env


def test_check_command_does_not_print_secrets(tmp_path):
    env = base_env(tmp_path, ENABLE_SCHEDULE="true")
    result = subprocess.run(
        [sys.executable, "-m", "bot", "--check"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "設定は問題ありません" in result.stdout
    assert "grok-4.7" in result.stdout
    assert "chat, schedule" in result.stdout
    assert "人格: 内蔵デフォルト" in result.stdout
    assert "members=off" in result.stdout
    assert "presence=off" in result.stdout
    assert "あなたは友好的でカジュアルな日本語のアシスタントです。" not in result.stdout
    assert "super-secret-token" not in result.stdout
    assert "super-secret-key" not in result.stdout


def test_check_names_the_persona_file_without_its_text(tmp_path):
    persona = tmp_path / "persona.txt"
    phrase = "この文面はチェック出力に出てはいけない"
    persona.write_text(phrase + "\n", encoding="utf-8")
    env = base_env(tmp_path, SYSTEM_PROMPT_FILE=str(persona))
    result = subprocess.run(
        [sys.executable, "-m", "bot", "--check"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert f"人格: persona.txt ({len(phrase)}文字)" in result.stdout
    assert phrase not in result.stdout
    assert phrase not in result.stderr


def test_check_reports_a_missing_token(tmp_path):
    env = base_env(tmp_path)
    del env["DISCORD_TOKEN"]
    result = subprocess.run(
        [sys.executable, "-m", "bot", "--check"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "DISCORD_TOKEN" in result.stderr
