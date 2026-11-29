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
    assert "super-secret-token" not in result.stdout
    assert "super-secret-key" not in result.stdout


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
