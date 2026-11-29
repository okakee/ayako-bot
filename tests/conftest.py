import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def base_env(tmp_path: Path, **overrides: str) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "LANG": "C.UTF-8",
        "PYTHONUTF8": "1",
        "DISCORD_TOKEN": "super-secret-token",
        "XAI_API_KEY": "super-secret-key",
        "ALLOWED_GUILD_IDS": "10, 20",
        "DB_PATH": str(tmp_path / "bot.db"),
    }
    env.update(overrides)
    return env


@pytest.fixture
def env(tmp_path):
    return base_env(tmp_path)
