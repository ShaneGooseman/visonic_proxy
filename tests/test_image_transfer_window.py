"""Tests for the PowerManage image/video transfer quiet window."""

import asyncio
import time
import unittest

from visonic_proxy.const import VIS_ACK, VIS_BBA, ConnectionName
from visonic_proxy.managers.flow_manager import FlowManager
from visonic_proxy.message import QueuedMessage
from visonic_proxy.proxy import Proxy
from visonic_proxy.transcoders.pl31_decoder import PowerLink31Message


def make_image_request(zone: int = 2, frames: int = 10) -> PowerLink31Message:
    """Build a PowerManage 0xAD 0x0B image request as decoded from the wire."""
    data = bytes.fromhex(f"0d ad 0b {zone:02x} {frames:02x} ff ff 00 00 00 00 00 43 f7 0a")
    return PowerLink31Message(
        crc16="F7AA",
        length="001D",
        msg_type=VIS_BBA,
        msg_id=1198,
        account_id="001234",
        panel_id="11408B",
        message_class="ad",
        data=data,
        raw_data=b"",
    )


def make_disconnect() -> PowerLink31Message:
    """Build the 0xAD 0x0A disconnect request that shares the message class."""
    data = bytes.fromhex("0d ad 0a 00 00 00 00 00 00 00 00 00 43 05 0a")
    return PowerLink31Message(
        crc16="05AA",
        length="001D",
        msg_type=VIS_BBA,
        msg_id=7900,
        account_id="001234",
        panel_id="11408B",
        message_class="ad",
        data=data,
        raw_data=b"",
    )


def make_status_request() -> PowerLink31Message:
    """Build an unrelated b0 status request."""
    data = bytes.fromhex("0d b0 01 17 06 01 ff 08 ff 01 24 43 bf 0a")
    return PowerLink31Message(
        crc16="BFAA",
        length="0022",
        msg_type=VIS_BBA,
        msg_id=7937,
        account_id="001234",
        panel_id="11408B",
        message_class="b0",
        data=data,
        raw_data=b"",
    )


def make_queued(message: PowerLink31Message, source, destination) -> QueuedMessage:
    """Wrap a message as a queued send entry."""
    return QueuedMessage(
        q_id=1,
        source=source,
        source_client_id=2,
        destination=destination,
        destination_client_id=1,
        message=message,
        requires_ack=True,
    )


class TestImageRequestDetection(unittest.TestCase):
    """Detection of the PowerManage image request message."""

    def test_detects_0xad_0x0b_image_request(self):
        """0xAD 0x0B from PowerManage is the image/video request."""
        self.assertTrue(FlowManager.is_image_request(make_image_request()))

    def test_ignores_disconnect_and_other_messages(self):
        """0xAD 0x0A (disconnect) and b0 traffic are not image requests."""
        self.assertFalse(FlowManager.is_image_request(make_disconnect()))
        self.assertFalse(FlowManager.is_image_request(make_status_request()))


class TestImageTransferWindow(unittest.IsolatedAsyncioTestCase):
    """Quiet window opened when PowerManage asks for images."""

    async def asyncSetUp(self):
        """Create a proxy and flow manager."""
        self.loop = asyncio.get_running_loop()
        self.proxy = Proxy(self.loop, None)
        self.flow_manager = FlowManager(self.proxy)

    async def test_image_request_opens_window(self):
        """An image request opens the window and logs zone and frame count."""
        self.proxy.config.IMAGE_TRANSFER_QUIET_SECONDS = 30
        self.assertFalse(self.flow_manager.image_transfer_active())

        with self.assertLogs("visonic_proxy.managers.flow_manager", level="INFO") as log:
            self.flow_manager.start_image_transfer(make_image_request(zone=2, frames=10))

        self.assertTrue(self.flow_manager.image_transfer_active())
        self.assertTrue(
            any("IMAGE REQUEST: zone 2, 10 frame(s)" in line for line in log.output)
        )

    async def test_window_disabled_when_configured_to_zero(self):
        """Setting the quiet window to 0 restores the previous behaviour."""
        self.proxy.config.IMAGE_TRANSFER_QUIET_SECONDS = 0
        self.flow_manager.start_image_transfer(make_image_request())
        self.assertFalse(self.flow_manager.image_transfer_active())

    async def test_ha_requests_are_dropped_only_during_window(self):
        """Only HA PowerLink requests to the panel are dropped, and only while open."""
        self.proxy.config.IMAGE_TRANSFER_QUIET_SECONDS = 30
        ha_request = make_queued(
            make_status_request(), ConnectionName.ALARM_MONITOR, ConnectionName.ALARM
        )
        self.assertFalse(self.flow_manager.should_drop_for_image_transfer(ha_request))

        self.flow_manager.start_image_transfer(make_image_request())
        self.assertTrue(self.flow_manager.should_drop_for_image_transfer(ha_request))

        # ACKs must never be dropped
        ack = make_queued(make_status_request(), ConnectionName.ALARM_MONITOR, ConnectionName.ALARM)
        ack.message.msg_type = VIS_ACK
        self.assertFalse(self.flow_manager.should_drop_for_image_transfer(ack))

        # Traffic to the cloud is not affected
        to_cloud = make_queued(
            make_status_request(), ConnectionName.ALARM, ConnectionName.VISONIC
        )
        self.assertFalse(self.flow_manager.should_drop_for_image_transfer(to_cloud))

    async def test_film_frame_releases_window_early(self):
        """A film frame shortens the window so HA is only paused during the transfer."""
        self.proxy.config.IMAGE_TRANSFER_QUIET_SECONDS = 90
        self.flow_manager.start_image_transfer(make_image_request())
        self.assertGreater(self.proxy.image_transfer_until - time.monotonic(), 80)

        self.proxy.end_image_transfer(grace_seconds=5)
        self.assertTrue(self.flow_manager.image_transfer_active())
        self.assertLessEqual(self.proxy.image_transfer_until - time.monotonic(), 5)

    async def test_film_frame_without_request_does_not_open_window(self):
        """A film frame (e.g. alarm triggered) must not start a quiet window by itself."""
        self.proxy.end_image_transfer()
        self.assertFalse(self.flow_manager.image_transfer_active())

    async def test_warns_when_no_film_arrives(self):
        """A request with no film frames logs one actionable warning."""
        self.proxy.config.IMAGE_TRANSFER_WARN_SECONDS = 1
        self.proxy.config.IMAGE_TRANSFER_QUIET_SECONDS = 30

        with self.assertLogs("visonic_proxy.managers.flow_manager", level="WARNING") as log:
            self.flow_manager.start_image_transfer(make_image_request())
            await asyncio.sleep(1.3)

        self.assertTrue(
            any("No film frames received" in line for line in log.output),
            log.output,
        )

    async def test_no_warning_when_film_arrives(self):
        """A request that produced film frames does not warn."""
        self.proxy.config.IMAGE_TRANSFER_WARN_SECONDS = 1
        self.proxy.config.IMAGE_TRANSFER_QUIET_SECONDS = 30

        with self.assertNoLogs(
            "visonic_proxy.managers.flow_manager", level="WARNING"
        ):
            self.flow_manager.start_image_transfer(make_image_request())
            await asyncio.sleep(0.2)
            self.proxy.last_film_frame = time.monotonic()
            await asyncio.sleep(1.2)


if __name__ == "__main__":
    unittest.main()
