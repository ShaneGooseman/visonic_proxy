"""Tests for the stealth mode guard against download retry loops."""

import asyncio
import time
import unittest

try:
    from tests._stubs import install_missing_stubs
except ImportError:
    from _stubs import install_missing_stubs

install_missing_stubs()

from visonic_proxy.connections.manager import ConnectionManager
from visonic_proxy.proxy import Proxy


class TestStealthReentryGuard(unittest.IsolatedAsyncioTestCase):
    """A looping HA download must not keep tearing down the PowerManage session."""

    async def asyncSetUp(self):
        self.loop = asyncio.get_running_loop()
        self.proxy = Proxy(self.loop, None)
        self.proxy.config.PROXY_MODE = True
        self.manager = ConnectionManager(self.proxy)

    async def asyncTearDown(self):
        if self.manager.stealth_timeout_task and not self.manager.stealth_timeout_task.done():
            self.manager.stealth_timeout_task.cancel()
            with self.suppress_cancel():
                await self.manager.stealth_timeout_task

    def suppress_cancel(self):
        import contextlib

        return contextlib.suppress(asyncio.CancelledError)

    async def test_reentry_right_after_exit_is_ignored(self):
        """A retry loop (`0x0B`/`0x24`/`0x0F` every few seconds) must keep the cloud link."""
        await self.manager.set_stealth_mode(True)
        self.assertTrue(self.proxy.status.stealth_mode)

        await self.manager.set_stealth_mode(False)
        self.assertFalse(self.proxy.status.stealth_mode)

        # Same retry, 1 s later: still inside STEALTH_REENTRY_MIN_SECONDS
        await self.manager.set_stealth_mode(True)
        self.assertFalse(self.proxy.status.stealth_mode)
        self.assertTrue(self.manager.connect_visonic)

    async def test_reentry_after_window_is_honoured(self):
        """A legitimate later download must still isolate PowerManage."""
        self.proxy.config.STEALTH_REENTRY_MIN_SECONDS = 60
        await self.manager.set_stealth_mode(True)
        await self.manager.set_stealth_mode(False)

        # Pretend the previous cycle ended long ago
        self.manager._stealth_exited_at = time.monotonic() - 120

        await self.manager.set_stealth_mode(True)
        self.assertTrue(self.proxy.status.stealth_mode)

    async def test_guard_can_be_disabled(self):
        """STEALTH_REENTRY_MIN_SECONDS = 0 restores the previous behaviour."""
        self.proxy.config.STEALTH_REENTRY_MIN_SECONDS = 0
        await self.manager.set_stealth_mode(True)
        await self.manager.set_stealth_mode(False)
        await self.manager.set_stealth_mode(True)
        self.assertTrue(self.proxy.status.stealth_mode)


if __name__ == "__main__":
    unittest.main()
