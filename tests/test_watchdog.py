import time
from types import SimpleNamespace

from bot.watchdog import (
    ConnectionWatchdog,
    GatewaySnapshot,
    WatchdogState,
    is_gateway_healthy,
    snapshot_from_bot,
)


def test_unhealthy_gateway_exits_only_after_the_timeout():
    state = WatchdogState(timeout=120)
    assert state.tick(now=0, healthy=False, stopping=False) is False
    assert state.tick(now=119, healthy=False, stopping=False) is False
    assert state.tick(now=120, healthy=False, stopping=False) is True


def test_recovery_and_shutdown_reset_the_timer():
    state = WatchdogState(timeout=120)
    state.tick(now=0, healthy=False, stopping=False)
    assert state.tick(now=10, healthy=True, stopping=False) is False
    assert state.tick(now=200, healthy=False, stopping=False) is False
    assert state.tick(now=319, healthy=False, stopping=False) is False
    assert state.tick(now=1000, healthy=False, stopping=True) is False
    assert state.unhealthy_since is None


def test_open_socket_with_a_stale_heartbeat_is_not_healthy():
    fresh = GatewaySnapshot(closing=False, ready=True, socket_open=True, seconds_since_receive=10)
    stale = GatewaySnapshot(closing=False, ready=True, socket_open=True, seconds_since_receive=91)
    down = GatewaySnapshot(closing=False, ready=True, socket_open=False, seconds_since_receive=1)
    starting = GatewaySnapshot(closing=False, ready=False, socket_open=False, seconds_since_receive=None)
    stopping = GatewaySnapshot(closing=True, ready=False, socket_open=False, seconds_since_receive=None)
    assert is_gateway_healthy(fresh)
    assert not is_gateway_healthy(stale)
    assert not is_gateway_healthy(down)
    assert not is_gateway_healthy(starting)
    assert is_gateway_healthy(stopping)


def test_snapshot_reads_the_gateway_clock():
    bot = SimpleNamespace(
        is_closed=lambda: False,
        is_ready=lambda: True,
        ws=SimpleNamespace(open=True, _keep_alive=SimpleNamespace(_last_recv=1_000.0)),
    )
    snapshot = snapshot_from_bot(bot, now=1_040.0)
    assert snapshot.ready and snapshot.socket_open
    assert snapshot.seconds_since_receive == 40.0


def test_watchdog_thread_terminates_when_the_gateway_stays_down():
    bot = SimpleNamespace(is_closed=lambda: False, is_ready=lambda: False, ws=None)
    exited: list[int] = []
    watchdog = ConnectionWatchdog(
        bot,
        timeout=0.25,
        interval=0.05,
        terminate=lambda code: exited.append(code),
    )
    watchdog.start()
    watchdog.join(2)
    assert exited == [1]
    assert not watchdog.is_alive()


def test_watchdog_thread_stays_quiet_while_the_gateway_is_fresh():
    bot = SimpleNamespace(
        is_closed=lambda: False,
        is_ready=lambda: True,
        ws=SimpleNamespace(open=True, _keep_alive=SimpleNamespace(_last_recv=time.perf_counter())),
    )
    exited: list[int] = []
    watchdog = ConnectionWatchdog(bot, timeout=0.2, interval=0.05, terminate=lambda code: exited.append(code))
    watchdog.start()
    time.sleep(0.4)
    watchdog.stop()
    watchdog.join(1)
    assert exited == []
