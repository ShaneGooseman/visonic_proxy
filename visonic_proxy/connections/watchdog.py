"""Disconnects connections that have had no traffic for a period."""

import asyncio
from collections.abc import Callable
import contextlib
import logging
import time

from ..const import LOGGER_NAME, ConnectionName, MsgLogLevel
from ..events import Event, EventType
from ..proxy import Proxy

_LOGGER = logging.getLogger(LOGGER_NAME)


class Watchdog:
    """Watchdog manager.

    Fires a disconnection event if last activity is longer than inactive period.

    ``liveness`` optionally returns a monotonic timestamp of out-of-band evidence
    that the peer is still alive (for the panel: its ``/scripts/update.php``
    polling). A peer that is busy and not answering on the socket is then kept
    connected instead of being disconnected, which would otherwise force a
    reconnect and a full PowerManage settings sweep on every cycle.
    """

    def __init__(
        self,
        proxy: Proxy,
        name: ConnectionName,
        inactive_period: int,
        liveness: Callable[[], float] | None = None,
    ):
        """Initialise."""
        self.proxy = proxy
        self.name = name
        self.inactive_period = inactive_period
        self.liveness = liveness
        self._run_watchdog: bool = True
        self._last_activity_tracker: dict[int | str, float] = {}
        self._task: asyncio.Task | None = None
        self._watchdog_timer: asyncio.TimerHandle | None = None
        self._unsubscribe_listeners: list[Callable] = []

    def start(self):
        """Start watchdog timer."""
        # Subscribe to data received
        self._unsubscribe_listeners = [
            self.proxy.events.subscribe(
                self.name, EventType.CONNECTION, self.notify_activity
            ),
            self.proxy.events.subscribe(
                self.name, EventType.DATA_RECEIVED, self.notify_activity
            ),
            self.proxy.events.subscribe(
                self.name, EventType.DISCONNECTION, self.remove_client
            ),
        ]

        self._schedule_next_run()
        _LOGGER.info("Started %s Connection Watchdog", self.name, extra=MsgLogLevel.L5)

    def _schedule_next_run(self):
        """Schedule next run of watchdog."""
        self._watchdog_timer = self.proxy.loop.call_later(15, self._runner)

    def stop_sync(self):
        """Stop watchdog timer synchronously."""
        self._run_watchdog = False

        # Unsubscribe all listeners
        for unsub in self._unsubscribe_listeners:
            unsub()
        self._unsubscribe_listeners.clear()

        if self._watchdog_timer and not self._watchdog_timer.cancelled():
            self._watchdog_timer.cancel()

    async def stop(self):
        """Stop watchdog timer."""
        self.stop_sync()

    def notify_activity(self, event: Event):
        """Update last activity."""
        self._last_activity_tracker[event.client_id] = time.monotonic()

    def remove_client(self, event: Event):
        """Remove client id from watchdog list."""
        self._last_activity_tracker.pop(event.client_id, None)

    def _other_activity(self) -> float:
        """Return the latest out-of-band liveness timestamp, or 0 if unavailable."""
        if self.liveness is None:
            return 0.0
        with contextlib.suppress(Exception):
            return self.liveness() or 0.0
        return 0.0

    def _runner(self):
        """Check for old connections and disconnect."""
        _LOGGER.debug("Running %s Watchdog", self.name)
        if self._last_activity_tracker:
            now = time.monotonic()
            other_activity = self._other_activity()
            clients_to_disconnect = []
            for client_id, last_activity in list(self._last_activity_tracker.items()):
                if not last_activity or (now - last_activity) <= self.inactive_period:
                    continue
                if other_activity and (now - other_activity) <= self.inactive_period:
                    # The peer is still alive out of band (the panel is polling
                    # /scripts/update.php while it captures or catches up): keep the
                    # link and restart the inactivity window from that evidence.
                    self._last_activity_tracker[client_id] = other_activity
                    _LOGGER.info(
                        "Keeping %s %s: no socket traffic for %.0fs but the peer is "
                        "still polling",
                        self.name,
                        client_id,
                        now - last_activity,
                        extra=MsgLogLevel.L5,
                    )
                    continue
                clients_to_disconnect.append(client_id)

            for client_id in clients_to_disconnect:
                _LOGGER.info(
                    "WATCHDOG -> Disconnecting %s %s due to inactivity",
                    self.name,
                    client_id,
                    extra=MsgLogLevel.L1,
                )
                self.proxy.events.fire_event(
                    Event(self.name, EventType.REQUEST_DISCONNECT, client_id)
                )
                with contextlib.suppress(KeyError):
                    del self._last_activity_tracker[client_id]

        # Reschedule
        if self._run_watchdog:
            self._schedule_next_run()

        _LOGGER.debug("Finished %s Watchdog run", self.name)
