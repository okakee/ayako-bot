"""Exit if the Discord gateway stays down.

discord.py's heartbeat runs on a side thread, but closing and reconnecting the
socket has to run on the asyncio loop. If that loop is blocked, or a reconnect
waits forever inside socket.close(), the process stays up and the bot stays
offline. This watchdog lives on its own thread so it can still stop the process.
"""

import logging
import os
import sys
import threading
import time
from dataclasses import dataclass

log = logging.getLogger(__name__)

# Discord's HELLO heartbeat is usually ~41s. Stay above that so a quiet
# channel between heartbeat ACKs is not treated as a dead gateway.
RECEIVE_GRACE_SECONDS = 90.0


@dataclass(frozen=True)
class GatewaySnapshot:
    closing: bool
    ready: bool
    socket_open: bool
    seconds_since_receive: float | None


@dataclass
class WatchdogState:
    timeout: float
    unhealthy_since: float | None = None

    def tick(self, *, now: float, healthy: bool, stopping: bool) -> bool:
        """Return True when the outage has lasted long enough to exit."""
        if stopping or healthy:
            self.unhealthy_since = None
            return False
        if self.unhealthy_since is None:
            self.unhealthy_since = now
            return False
        return (now - self.unhealthy_since) >= self.timeout


def is_gateway_healthy(snapshot: GatewaySnapshot, *, receive_grace: float = RECEIVE_GRACE_SECONDS) -> bool:
    if snapshot.closing:
        return True
    if not snapshot.ready or not snapshot.socket_open:
        return False
    if snapshot.seconds_since_receive is None:
        return False
    return snapshot.seconds_since_receive <= receive_grace


def snapshot_from_bot(bot, *, now: float | None = None) -> GatewaySnapshot:
    current = time.perf_counter() if now is None else now
    closing = bool(bot.is_closed())
    ready = bool(bot.is_ready())
    ws = getattr(bot, "ws", None)
    socket_open = bool(ws is not None and getattr(ws, "open", False))
    seconds_since_receive = None
    keep_alive = getattr(ws, "_keep_alive", None) if ws is not None else None
    last_recv = getattr(keep_alive, "_last_recv", None)
    if isinstance(last_recv, (int, float)):
        seconds_since_receive = current - float(last_recv)
    return GatewaySnapshot(
        closing=closing,
        ready=ready,
        socket_open=socket_open,
        seconds_since_receive=seconds_since_receive,
    )


class ConnectionWatchdog(threading.Thread):
    def __init__(
        self,
        bot,
        *,
        timeout: float,
        interval: float = 5.0,
        receive_grace: float = RECEIVE_GRACE_SECONDS,
        terminate=os._exit,
        clock=time.monotonic,
    ):
        super().__init__(name="gateway-watchdog", daemon=True)
        self.bot = bot
        self.timeout = timeout
        self.interval = interval
        self.receive_grace = receive_grace
        self._terminate = terminate
        self._clock = clock
        self._stopped = threading.Event()
        self._state = WatchdogState(timeout)

    def stop(self) -> None:
        self._stopped.set()

    def run(self) -> None:
        while not self._stopped.wait(self.interval):
            try:
                snapshot = snapshot_from_bot(self.bot)
            except Exception:
                log.exception("接続状態を確認できませんでした")
                snapshot = GatewaySnapshot(
                    closing=False,
                    ready=False,
                    socket_open=False,
                    seconds_since_receive=None,
                )
            should_exit = self._state.tick(
                now=self._clock(),
                healthy=is_gateway_healthy(snapshot, receive_grace=self.receive_grace),
                stopping=snapshot.closing,
            )
            if should_exit:
                message = (
                    f"Discordゲートウェイが約{int(self.timeout)}秒戻らないため終了します。"
                    "プロセス管理側が再起動します。"
                )
                log.error(message)
                print(message, file=sys.stderr, flush=True)
                self._terminate(1)
                return
