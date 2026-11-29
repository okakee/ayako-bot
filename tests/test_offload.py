import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from bot.ai import AIError, GrokClient
from bot.db import AsyncDatabase, Database


def test_sqlite_runs_off_the_event_loop(tmp_path):
    raw = Database(str(tmp_path / "bot.db"))
    wrapped = AsyncDatabase(raw)
    seen: dict[str, int] = {}

    def slow_turns(channel_id, user_id, limit):
        seen["thread"] = threading.get_ident()
        time.sleep(0.25)
        return []

    raw.get_turns = slow_turns
    progressed: dict[str, bool] = {}

    async def ticker():
        await asyncio.sleep(0.05)
        progressed["ok"] = True

    async def run():
        task = asyncio.create_task(ticker())
        await wrapped.get_turns(1, 1, 1)
        assert progressed.get("ok") is True
        await task

    asyncio.run(run())
    assert seen["thread"] != threading.get_ident()
    raw.close()


def _client(timeout: float) -> GrokClient:
    client = GrokClient.__new__(GrokClient)
    client._settings = SimpleNamespace(xai_timeout_seconds=timeout)
    return client


def test_grok_call_runs_off_the_event_loop():
    client = _client(2)
    seen: dict[str, int] = {}

    def slow(messages):
        seen["thread"] = threading.get_ident()
        time.sleep(0.25)
        return "ok"

    client._complete_blocking = slow
    progressed: dict[str, bool] = {}

    async def ticker():
        await asyncio.sleep(0.05)
        progressed["ok"] = True

    async def run():
        task = asyncio.create_task(ticker())
        assert await client.complete([]) == "ok"
        assert progressed.get("ok") is True
        await task

    asyncio.run(run())
    assert seen["thread"] != threading.get_ident()


def test_grok_wait_is_bounded_on_the_event_loop():
    client = _client(0.2)
    release = threading.Event()

    def hang(messages):
        release.wait(2)
        return "late"

    client._complete_blocking = hang

    async def run():
        try:
            with pytest.raises(AIError, match="タイムアウト"):
                await client.complete([])
        finally:
            release.set()

    asyncio.run(run())
