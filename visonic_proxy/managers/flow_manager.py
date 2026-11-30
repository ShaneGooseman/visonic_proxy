"""Handles flow control."""

import asyncio
from collections.abc import Callable
import contextlib
from dataclasses import dataclass
import datetime as dt
import itertools
import logging
import time
import traceback

from ..const import (
    ADM_ACK,
    ADM_CID,
    NAK,
    VIS_ACK,
    VIS_BBA,
    ConnectionName,
    ConnectionStatus,
    MsgLogLevel,
)
from ..events import ALL_CLIENTS, Event, EventType
from ..message import QueuedMessage, QueuedReceivedMessage, RoutableMessage
from ..proxy import Proxy
from ..transcoders.builder import MessageBuilder, NonPowerLink31Message
from ..transcoders.pl31_decoder import PowerLink31Message, PowerLink31MessageDecoder
from .message_id_mapper import MessageIdMapper
from .message_router import MessageRouter

_LOGGER = logging.getLogger(__name__)

# Fixed wire lengths (including 0x0d header, checksum, and 0x0a footer) for
# non-PowerLink3.1 binary frames sent by Alarm Monitor (e.g. davesmeghead/visonic).
_RAW_FIXED_FRAME_LENGTHS: dict[int, int] = {
    0x06: 4,  # HELLO
    0x08: 4,  # OUT_OF_DOWNLOAD_MODE
    0x09: 4,  # BUMP / DOWNLOAD
    0x0A: 4,  # START
    0x0B: 4,  # STOP
    0x0F: 4,  # EXIT
    0x24: 14,  # DOWNLOAD_DL / PANEL_DETAILS / DOWNLOAD_TIME
    0x3D: 14,  # WRITE
    0x3E: 14,  # DL
    0x46: 14,  # SETTIME
    0x5A: 14,  # SER_TYPE
    0xA0: 15,  # EVENTLOG
    0xA1: 15,  # ARM / MUTE_SIREN
    0xA2: 15,  # STATUS / STATUS_SEN / BYPASSTAT
    0xA3: 15,  # ZONENAME
    0xA4: 15,  # X10PGM
    0xA6: 15,  # ZONETYPE
    0xAA: 15,  # BYPASSEN / BYPASSDI
    0xAB: 15,  # GETTIME / ALIVE / RESTORE / ENROL / INIT
    0xAC: 15,  # X10NAMES
    0xAD: 15,  # GET_IMAGE / DISCONNECT
    0xE0: 11,  # PROXY STATUS
    0xE1: 7,  # PROXY ACTION COMMAND
}


@dataclass
class WaitingAck:
    """Class to hold waiting ack info."""

    source: ConnectionName
    source_client_id: str
    desination: ConnectionName
    destination_client_id: str
    msg_id: int


class QID:
    """Hold queue id."""

    id_iter = itertools.count()

    @staticmethod
    def get_next():
        """Get next queue_id."""
        return next(QID.id_iter)


@dataclass
class ConnectionInfo:
    """Store connection info."""

    name: ConnectionName
    client_id: int
    status: ConnectionStatus
    connection_priority: int
    requires_ack: bool
    send_non_pl31_messages: bool
    last_received: dt.datetime = None
    last_sent: dt.datetime = None


@dataclass
class _LinkSendPipeline:
    """Independent per-link send queue and ACK state."""

    name: ConnectionName
    queue: asyncio.PriorityQueue
    rts: asyncio.Event
    ack_awaiter: WaitingAck | None = None
    task: asyncio.Task | None = None


class FlowManager:
    """Manages message flow.

    Maintains independent send pipelines and ACK state per destination link
    (ALARM, VISONIC, ALARM_MONITOR) so WAN latency on one link does not stall
    LAN traffic on another.
    """

    def __init__(self, proxy: Proxy):
        """Initialise."""

        self.proxy = proxy
        self.cb_send_message: Callable
        self.cb_connection_ready: Callable

        self.connection_info: dict[str, dict[int, ConnectionInfo]] = {}
        self.connections = []

        self.receive_queue = asyncio.PriorityQueue()
        self._pipelines: dict[ConnectionName, _LinkSendPipeline] = {
            conn_name: _LinkSendPipeline(
                name=conn_name,
                queue=asyncio.PriorityQueue(),
                rts=asyncio.Event(),
            )
            for conn_name in (
                ConnectionName.ALARM,
                ConnectionName.VISONIC,
                ConnectionName.ALARM_MONITOR,
            )
        }
        for pipeline in self._pipelines.values():
            pipeline.rts.set()

        # Kept for backwards compatibility with callers/tests inspecting sender_queue
        self.sender_queue = self._pipelines[ConnectionName.ALARM].queue
        self.pending_has_connected = asyncio.Event()
        self.transaction_idle = asyncio.Event()
        self.transaction_idle.set()

        self.message_receiver_task: asyncio.Task | None = None
        self._deferred_tasks: set[asyncio.Task] = set()

        self.message_router = MessageRouter(self.proxy)
        self.message_id_mapper = MessageIdMapper()

        self.active_alarm_owner: ConnectionName | None = None
        self.active_alarm_owner_until: float = 0.0
        self._image_transfer_hold_logged: bool = False
        self._rx_buffers: dict[tuple[ConnectionName, int | str], bytearray] = {}
        self._consecutive_ack_timeouts: dict[tuple[ConnectionName, int | str], int] = {}
        self._pl31_decoder = PowerLink31MessageDecoder()
        self._message_builder = MessageBuilder(self.proxy)

        self._unsubscribe_listeners: list[Callable] = []

    @property
    def ack_awaiter(self) -> WaitingAck | None:
        """Return active ACK awaiter (ALARM link first, then any active link)."""
        alarm_awaiter = self._pipelines[ConnectionName.ALARM].ack_awaiter
        if alarm_awaiter is not None:
            return alarm_awaiter
        for pipeline in self._pipelines.values():
            if pipeline.ack_awaiter is not None:
                return pipeline.ack_awaiter
        return None

    @ack_awaiter.setter
    def ack_awaiter(self, value: WaitingAck | None):
        """Set or clear ACK awaiter on the corresponding link pipeline."""
        if value is None:
            for pipeline in self._pipelines.values():
                pipeline.ack_awaiter = None
        elif pipeline := self._pipelines.get(value.source):
            pipeline.ack_awaiter = value

    def clear_ack_awaiter(self, source: ConnectionName, client_id: int | str):
        """Clear ACK awaiter and release RTS for a disconnected link."""
        pipeline = self._pipelines.get(source)
        if (
            pipeline
            and pipeline.ack_awaiter
            and pipeline.ack_awaiter.source_client_id == client_id
        ):
            pipeline.ack_awaiter = None
            pipeline.rts.set()

    async def start(self, send_message_callback: Callable):
        """Start flow manager."""
        self.cb_send_message = send_message_callback

        await self.message_router.start(self.queue_message)

        # Subscribe to ack timeout events
        self._unsubscribe_listeners = [
            self.proxy.events.subscribe(
                ALL_CLIENTS, EventType.ACK_TIMEOUT, self.ack_timeout
            )
        ]

        # Start message queue processors (1 receiver + 1 sender per link)
        self.message_receiver_task = self.proxy.loop.create_task(
            self._receive_queue_processor(), name="Flow Manager Receive Queue Processor"
        )
        for conn_name, pipeline in self._pipelines.items():
            pipeline.rts.set()
            pipeline.task = self.proxy.loop.create_task(
                self._send_queue_processor(pipeline),
                name=f"Flow Manager Send Queue Processor ({conn_name})",
            )

        self.pending_has_connected.set()

        _LOGGER.info("Started Flow Manager")

    async def stop(self):
        """Shutdown flow manager."""
        await self.message_router.stop()

        for unsub in self._unsubscribe_listeners:
            unsub()

        for task in list(self._deferred_tasks):
            if not task.done():
                task.cancel()
        self._deferred_tasks.clear()

        for pipeline in self._pipelines.values():
            if pipeline.task and not pipeline.task.done():
                pipeline.task.cancel()

        if self.message_receiver_task and not self.message_receiver_task.done():
            self.message_receiver_task.cancel()

        _LOGGER.info("Stopped Flow Manager")

    def set_panel_data(self, panel_id: str, account_id: str):
        """Set panel data in message builder."""
        if not self.proxy.panel_id:
            self.proxy.panel_id = panel_id
        if not self.proxy.account_id:
            self.proxy.account_id = account_id

    def data_received(
        self, source_name: ConnectionName, source_client_id: str, data: bytes
    ):
        """Receive data and add to receive queue."""

        self.receive_queue.put_nowait(
            (QID.get_next(), QueuedReceivedMessage(source_name, source_client_id, data))
        )
        _LOGGER.debug(
            "Queued Received Data: %s %s %s",
            source_name,
            source_client_id,
            data,
        )

    def clear_rx_buffer(self, source: ConnectionName, client_id: int | str):
        """Discard buffered partial TCP bytes for a disconnected client."""
        self._rx_buffers.pop((source, client_id), None)
        self._consecutive_ack_timeouts.pop((source, client_id), None)

    def _extract_pl31_frames(
        self, source: ConnectionName, client_id: int | str, data: bytes
    ) -> list[bytes]:
        """Reassemble complete PowerLink 3.1 frames from an arbitrary TCP byte stream."""
        max_buffer_size = 65536
        buf = self._rx_buffers.setdefault((source, client_id), bytearray())
        buf.extend(data)

        frames: list[bytes] = []
        while buf:
            start = buf.find(b"\n")
            if start == -1:
                if len(buf) > max_buffer_size:
                    _LOGGER.warning(
                        "Clearing oversized garbage RX buffer for %s %s",
                        source,
                        client_id,
                    )
                    buf.clear()
                break
            if start > 0:
                del buf[:start]

            # Minimum header: \n (1) + CRC16 (4) + LENGTH (4)
            if len(buf) < 9:
                break

            try:
                body_len = int(buf[5:9].decode("ascii"), 16)
            except (UnicodeDecodeError, ValueError):
                _LOGGER.warning(
                    "Invalid PowerLink 3.1 length header from %s %s; resyncing",
                    source,
                    client_id,
                )
                del buf[:1]
                continue

            if body_len <= 0 or body_len > max_buffer_size:
                _LOGGER.warning(
                    "Out-of-range PowerLink 3.1 length %s from %s %s; resyncing",
                    body_len,
                    source,
                    client_id,
                )
                del buf[:1]
                continue

            total_len = 10 + body_len  # \n + 4 CRC + 4 LEN + body + \r
            if len(buf) < total_len:
                break

            if buf[total_len - 1] != 0x0D:
                _LOGGER.warning(
                    "Missing CR terminator in PowerLink 3.1 frame from %s %s; resyncing",
                    source,
                    client_id,
                )
                del buf[:1]
                continue

            frames.append(bytes(buf[:total_len]))
            del buf[:total_len]

        return frames

    def _extract_raw_frames(
        self, source: ConnectionName, client_id: int | str, data: bytes
    ) -> list[bytes]:
        """Reassemble and split raw 0x0d..0x0a Visonic binary frames from TCP."""
        max_buffer_size = 65536
        buf = self._rx_buffers.setdefault((source, client_id), bytearray())
        buf.extend(data)

        frames: list[bytes] = []
        while buf:
            start = buf.find(b"\x0d")
            if start == -1:
                if len(buf) > max_buffer_size:
                    _LOGGER.warning(
                        "Clearing oversized garbage raw RX buffer for %s %s",
                        source,
                        client_id,
                    )
                    buf.clear()
                break
            if start > 0:
                del buf[:start]

            # Minimum binary frame: 0x0d + cmd + checksum + 0x0a (4 bytes)
            if len(buf) < 4:
                break

            cmd = buf[1]
            if cmd == 0x02:
                # Standard ACK (0d 02 fd 0a = 4B) or PowerLink ACK (0d 02 43 ba 0a = 5B)
                total_len = 5 if buf[2] == 0x43 else 4
                if len(buf) < total_len:
                    break
                if buf[total_len - 1] != 0x0A:
                    _LOGGER.warning(
                        "Invalid ACK frame terminator from %s %s; resyncing",
                        source,
                        client_id,
                    )
                    del buf[:1]
                    continue
            elif cmd == 0xB0:
                # PowerMaster B0 frame: 0d b0 <dir> <subcmd> <len> <payload> 43 <cs> 0a
                if len(buf) < 5:
                    break
                total_len = 8 + buf[4]
                if len(buf) < total_len:
                    break
                if buf[total_len - 1] != 0x0A:
                    _LOGGER.warning(
                        "Invalid B0 frame terminator from %s %s; resyncing",
                        source,
                        client_id,
                    )
                    del buf[:1]
                    continue
            elif cmd in _RAW_FIXED_FRAME_LENGTHS:
                total_len = _RAW_FIXED_FRAME_LENGTHS[cmd]
                if len(buf) < total_len:
                    break
                if buf[total_len - 1] != 0x0A:
                    _LOGGER.warning(
                        "Invalid fixed frame (0x%02x) terminator from %s %s; resyncing",
                        cmd,
                        source,
                        client_id,
                    )
                    del buf[:1]
                    continue
            else:
                end = buf.find(b"\x0a", 3)
                if end == -1:
                    if len(buf) > max_buffer_size:
                        _LOGGER.warning(
                            "Clearing oversized unterminated raw RX buffer for %s %s",
                            source,
                            client_id,
                        )
                        buf.clear()
                    break
                total_len = end + 1

            frames.append(bytes(buf[:total_len]))
            del buf[:total_len]

        return frames

    async def _receive_queue_processor(self):
        """Process receive queue."""
        while True:
            queued_message = await self.receive_queue.get()
            try:
                message: QueuedReceivedMessage = queued_message[1]

                source = message.source
                client_id = message.source_client_id
                data = message.data

                _LOGGER.debug("Retrieved from Receive Queue: %s", message)

                connection_info = self.proxy.clients.get_client(source, client_id)

                if not connection_info:
                    # This connection is not being managed by flow manager.
                    # Do nothing
                    _LOGGER.warning(
                        "Flow Manager received from an unregistered connection: %s",
                        message,
                    )
                    continue

                # Update client last received and reset consecutive ACK timeout counter
                connection_info.last_received = dt.datetime.now()
                self.proxy.clients.update(source, client_id, connection_info)
                self._consecutive_ack_timeouts.pop((source, client_id), None)

                decoded_messages: list[PowerLink31Message | NonPowerLink31Message] = []

                if connection_info.send_non_pl31_messages:
                    # Reassemble/split concatenated or fragmented raw 0x0d..0x0a frames
                    raw_frames = self._extract_raw_frames(source, client_id, data)
                    for raw_frame in raw_frames:
                        try:
                            decoded_messages.append(
                                self._message_builder.message_preprocessor(raw_frame)
                            )
                        except (ValueError, IndexError) as ex:
                            _LOGGER.warning(
                                "Skipping malformed raw frame from %s %s: %s",
                                source,
                                client_id,
                                ex,
                            )
                else:
                    raw_frames = self._extract_pl31_frames(source, client_id, data)
                    for raw_frame in raw_frames:
                        try:
                            decoded_messages.append(
                                self._pl31_decoder.decode_powerlink31_message(raw_frame)
                            )
                        except (ValueError, IndexError, UnicodeDecodeError) as ex:
                            _LOGGER.warning(
                                "Skipping malformed PowerLink 3.1 frame from %s %s: %s",
                                source,
                                client_id,
                                ex,
                            )

                # Now log and raise events for each message
                for decoded_message in decoded_messages:
                    destination = None
                    destination_client_id = None
                    _LOGGER.info(
                        "REC << %s %s - %s %s %s",
                        source,
                        client_id,
                        f"{decoded_message.msg_id:0>4}",
                        decoded_message.msg_type,
                        decoded_message.data.hex(" "),
                        extra=MsgLogLevel.L4,
                    )
                    if source == ConnectionName.ALARM:
                        # Set panel info
                        self.set_panel_data(
                            decoded_message.panel_id, decoded_message.account_id
                        )

                        # Update tracking info
                        try:
                            message_no = decoded_message.msg_id
                            timestamp = dt.datetime.now(dt.UTC)
                            if message_no != 0 and decoded_message.msg_type in [
                                VIS_BBA,
                                VIS_ACK,
                            ]:
                                self.proxy.message_tracker.last_message_no = message_no
                                self.proxy.message_tracker.last_message_timestamp = (
                                    timestamp
                                )
                                self.message_id_mapper.observe_alarm_msg_id(message_no)
                                _LOGGER.debug(
                                    "Tracking Info: msg_id: %s, timestamp: %s",
                                    message_no,
                                    timestamp,
                                )
                        except ValueError:
                            _LOGGER.warning(
                                "Unrecognised message format from %s %s.  Skipping decoding",
                                source,
                                client_id,
                            )
                            _LOGGER.warning("Message: %s", data)
                            _LOGGER.warning("Powerlink: %s", decoded_message)
                            continue

                    elif source == ConnectionName.VISONIC:
                        # PowerManage is asking the panel for PIR camera images/video:
                        # keep Home Assistant out of the panel link while it captures
                        # and uploads the film.
                        if self.is_image_request(decoded_message):
                            self.start_image_transfer(decoded_message)

                        if decoded_message.msg_id != 0 and decoded_message.msg_type in [
                            VIS_BBA,
                            VIS_ACK,
                        ]:
                            self.message_id_mapper.observe_visonic_msg_id(
                                decoded_message.msg_id
                            )
                        if (
                            decoded_message.msg_type in [VIS_ACK, ADM_ACK, NAK]
                            and self.get_active_alarm_owner() == ConnectionName.VISONIC
                        ):
                            # Visonic acknowledged the alarm response; release turn for HA
                            self.release_alarm_transaction()

                    source_pipeline = self._pipelines.get(source)
                    current_awaiter = (
                        source_pipeline.ack_awaiter if source_pipeline else None
                    )

                    # EXPERIMENTAL - If waiting ack from a connection and get a message, release ACK wait
                    if (
                        current_awaiter
                        and current_awaiter.source == source
                        and current_awaiter.source_client_id == client_id
                        and decoded_message.msg_type in [VIS_BBA, ADM_CID]
                    ):
                        _LOGGER.info(
                            "Skip waiting ack from %s as received new message",
                            source,
                            extra=MsgLogLevel.L5,
                        )
                        source_pipeline.ack_awaiter = None
                        self.release_send_queue(source)

                    # If waiting ack and receive ack, set RTS
                    elif (
                        source_pipeline
                        and not source_pipeline.rts.is_set()  # Waiting for ACK
                        and decoded_message.msg_type
                        in [VIS_ACK, ADM_ACK, NAK]  # And this is an ACK message
                    ):
                        # Is it our awaited ACK?
                        if (
                            current_awaiter
                            and source == current_awaiter.source
                            and client_id == current_awaiter.source_client_id
                            and (
                                (
                                    # Only match msg id if MATCH_ACK_MSG_ID is true - EXPERIMENTAL
                                    decoded_message.msg_id == current_awaiter.msg_id
                                    or not self.proxy.config.MATCH_ACK_MSG_ID
                                )
                                or (
                                    # Sometimes Visonic gets out of sync and Alarm sends ACK 1 higher than Visonic waiting for
                                    source == ConnectionName.ALARM
                                    and current_awaiter.desination
                                    == ConnectionName.VISONIC
                                    and decoded_message.msg_id > current_awaiter.msg_id
                                )
                                or (
                                    # ACKs comming from the Alarm Monitor are not Powerlink messages and therefore have no message id
                                    # This overcomes that
                                    source == ConnectionName.ALARM_MONITOR
                                    and current_awaiter.desination
                                    == ConnectionName.ALARM
                                    and decoded_message.msg_id == 0
                                )
                                or (
                                    # Sometimes HA sent messages get out of sync and Alarm sends ACK 1 higher than HA waiting for
                                    source == ConnectionName.ALARM
                                    and current_awaiter.desination
                                    == ConnectionName.ALARM_MONITOR
                                    and decoded_message.msg_id > current_awaiter.msg_id
                                )
                            )
                        ):
                            # Set the destination info for the DATA RECEIVED event
                            # So the router knows where to forward it to
                            destination = current_awaiter.desination
                            destination_client_id = (
                                current_awaiter.destination_client_id
                            )

                            _LOGGER.info(
                                "Received awaited ACK for %s %s from %s %s for msg id %s",
                                current_awaiter.desination,
                                current_awaiter.destination_client_id,
                                source,
                                client_id,
                                decoded_message.msg_id,
                                extra=MsgLogLevel.L5,
                            )
                            # If ACK and Waiter out of sync, log message
                            # This is accepted above if 1 out
                            # It is expected that ACKs from Alarm Monitor will have a message id of 0 as non powerlink message
                            # so dont log if that is the case
                            if decoded_message.msg_id != current_awaiter.msg_id and not (
                                source == ConnectionName.ALARM_MONITOR
                                and decoded_message.msg_id == 0
                            ):
                                _LOGGER.info(
                                    "ACK was out of sync with awaiter. ACK: %s, WAITER: %s",
                                    decoded_message.msg_id,
                                    current_awaiter.msg_id,
                                    extra=MsgLogLevel.L5,
                                )
                            # Reset awaiting ack
                            source_pipeline.ack_awaiter = None

                    # Send message to listeners
                    self.proxy.events.fire_event(
                        Event(
                            name=source,
                            event_type=EventType.DATA_RECEIVED,
                            client_id=client_id,
                            event_data=decoded_message,
                            destination=destination,
                            destination_client_id=destination_client_id,
                        )
                    )

                    origin_owner = (
                        self.get_active_alarm_owner()
                        if source == ConnectionName.ALARM
                        else None
                    )

                    # Route message
                    await self.message_router.route_message(
                        RoutableMessage(
                            source=source,
                            source_client_id=client_id,
                            destination=destination,
                            destination_client_id=destination_client_id,
                            message=decoded_message,
                            origin_owner=origin_owner,
                        )
                    )

                    if (
                        source == ConnectionName.ALARM
                        and origin_owner == ConnectionName.ALARM_MONITOR
                        and decoded_message.msg_type == VIS_BBA
                        and self.get_active_alarm_owner()
                        == ConnectionName.ALARM_MONITOR
                    ):
                        # Release HA transaction ownership once the panel reply has been routed
                        # so subsequent unsolicited panel events are not hidden from Visonic.
                        self.release_alarm_transaction()

                    if source_pipeline and not source_pipeline.ack_awaiter:
                        self.release_send_queue(source)
            except asyncio.CancelledError:
                raise
            except Exception as ex:  # noqa: BLE001
                _LOGGER.error(
                    "Unhandled error in receive queue processor: %s\n%s",
                    ex,
                    traceback.format_exc(),
                )
            finally:
                self.receive_queue.task_done()

    async def _requeue_after_transaction(
        self, pipeline: _LinkSendPipeline, priority: int, queue_entry: QueuedMessage
    ):
        """Wait for active Visonic transaction to finish without blocking other messages."""
        remaining = self.active_alarm_owner_until - time.monotonic()
        if remaining > 0:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.transaction_idle.wait(), timeout=remaining)
        await pipeline.queue.put((priority, queue_entry))

    async def queue_message(
        self,
        message: RoutableMessage,
        requires_ack: bool = True,
    ):
        """Add message to destination link send queue (or fast-send ACKs)."""

        _LOGGER.debug(
            "Queuing Message to %s: %s",
            message.destination,
            message,
        )

        is_ack = message.message.msg_type in (VIS_ACK, ADM_ACK, NAK)
        priority = (
            0
            if is_ack
            else self.proxy.clients.get_connection_priority(
                message.source, message.source_client_id
            )
        )

        queue_entry = QueuedMessage(
            q_id=QID.get_next(),
            source=message.source,
            source_client_id=message.source_client_id,
            destination=message.destination,
            destination_client_id=message.destination_client_id,
            message=message.message,
            origin_owner=message.origin_owner,
            requires_ack=requires_ack,
        )

        # Fast-path ACKs directly when destination is already CONNECTED so they are
        # never delayed behind outbound VIS_BBA traffic or an active ACK wait.
        if is_ack:
            connection_info = self.proxy.clients.get_client(
                queue_entry.destination, queue_entry.destination_client_id
            )
            if connection_info and connection_info.status == ConnectionStatus.CONNECTED:
                if queue_entry.destination_client_id == 0:
                    queue_entry.destination_client_id = connection_info.id
                await self._send_message(queue_entry)
                self.proxy.events.fire_event(
                    Event(
                        queue_entry.destination,
                        EventType.DATA_SENT,
                        queue_entry.destination_client_id,
                        queue_entry.message.data,
                    )
                )
                return True

        pipeline = self._pipelines.get(
            message.destination, self._pipelines[ConnectionName.ALARM]
        )
        await pipeline.queue.put((priority, queue_entry))
        return True

    async def _send_queue_processor(self, pipeline: _LinkSendPipeline):
        """Process send queue for a single destination link."""
        while True:
            # Wait until this link's RTS is set
            await pipeline.rts.wait()

            priority, message = await pipeline.queue.get()
            try:
                _LOGGER.debug("Retrieved from Send Queue (%s): %s", pipeline.name, message)
                # A destination client id of 0 is send to first connection
                # get_connection_info will return the first client connection is passed 0 as client_id
                connection_info = self.proxy.clients.get_client(
                    message.destination, message.destination_client_id
                )

                if connection_info:
                    # If we did have a desintaiotn client_id of 0
                    # Update the destination client_id in the message from our connection info
                    # Which should now be our first client
                    if message.destination_client_id == 0:
                        message.destination_client_id = connection_info.id

                    # Here we wait if the message is destined for a pending connection until
                    # it has connected (bounded to avoid deadlocking the send queue).
                    if connection_info.status == ConnectionStatus.CONNECTING:
                        self.pending_has_connected.clear()
                        try:
                            await asyncio.wait_for(
                                self.pending_has_connected.wait(), timeout=15
                            )
                        except TimeoutError:
                            _LOGGER.warning(
                                "Timed out waiting for %s %s to finish connecting",
                                message.destination,
                                message.destination_client_id,
                            )
                            self.pending_has_connected.set()
                            continue

                        # Re-fetch client state after connection attempt completes or fails
                        connection_info = self.proxy.clients.get_client(
                            message.destination, message.destination_client_id
                        )
                        if (
                            not connection_info
                            or connection_info.status != ConnectionStatus.CONNECTED
                        ):
                            continue

                    # Avoid interleaving HA requests into an active Visonic/mobile app transaction
                    # without blocking Visonic->Alarm or ACKs in the Alarm pipeline.
                    if (
                        message.source == ConnectionName.ALARM_MONITOR
                        and message.destination == ConnectionName.ALARM
                        and message.message.msg_type == VIS_BBA
                        and self.get_active_alarm_owner() == ConnectionName.VISONIC
                    ):
                        task = self.proxy.loop.create_task(
                            self._requeue_after_transaction(pipeline, priority, message),
                            name="Defer HA->Alarm during Visonic transaction",
                        )
                        self._deferred_tasks.add(task)
                        task.add_done_callback(self._deferred_tasks.discard)
                        continue

                    # Home Assistant is a complement to the Visonic app: while PowerManage
                    # is collecting PIR images/video, its requests are discarded so the
                    # panel link is free for the capture and the film upload.
                    if self.should_drop_for_image_transfer(message):
                        if not self._image_transfer_hold_logged:
                            self._image_transfer_hold_logged = True
                            _LOGGER.info(
                                "Holding Home Assistant requests to the panel until the "
                                "image transfer window closes"
                            )
                        continue

                    if (
                        message.destination == ConnectionName.ALARM
                        and message.message.msg_type == VIS_BBA
                    ):
                        self.claim_alarm_transaction(
                            message.origin_owner or message.source
                        )

                    msg_id = await self._send_message(message)

                    # Send message to listeners
                    self.proxy.events.fire_event(
                        Event(
                            message.destination,
                            EventType.DATA_SENT,
                            message.destination_client_id,
                            message.message.data,
                        )
                    )

                    if (
                        message.message.msg_type in [VIS_BBA, ADM_CID]
                        and message.requires_ack
                        and connection_info.requires_ack
                    ):
                        # Hold which connection requires the ACK we receive on this link
                        pipeline.ack_awaiter = WaitingAck(
                            message.destination,
                            message.destination_client_id,
                            message.source,
                            message.source_client_id,
                            msg_id,
                        )
                        _LOGGER.info(
                            "Waiting ACK: From %s %s for %s %s for msg id %s",
                            message.destination,
                            message.destination_client_id,
                            message.source,
                            message.source_client_id,
                            message.message.msg_id,
                            extra=MsgLogLevel.L5,
                        )
                        await self.wait_for_ack(
                            message.destination, message.destination_client_id, msg_id
                        )
            except asyncio.CancelledError:
                raise
            except Exception as ex:  # noqa: BLE001
                _LOGGER.error(
                    "Unhandled error in send queue processor (%s): %s\n%s",
                    pipeline.name,
                    ex,
                    traceback.format_exc(),
                )
            finally:
                # Message done even if not sent due to no clients
                pipeline.queue.task_done()

    async def _send_message(self, queued_message: QueuedMessage) -> int | None:
        """Send message.

        return message id for ack tracker
        """
        if self.cb_send_message:
            try:
                # _LOGGER.info("Q: %s", queued_message)
                if isinstance(queued_message.message, NonPowerLink31Message):
                    # Need to build powerlink message before we send
                    if (
                        queued_message.message.msg_id == 0
                        and queued_message.destination != ConnectionName.ALARM_MONITOR
                        and queued_message.message.msg_type == VIS_BBA
                    ):
                        if (
                            self.proxy.config.ENABLE_MSG_ID_TRANSLATION
                            and queued_message.destination == ConnectionName.ALARM
                        ):
                            msg_id = self.message_id_mapper.next_alarm_msg_id()
                            self.proxy.message_tracker.last_message_no = msg_id
                        else:
                            msg_id = self.proxy.message_tracker.get_next_message_id()
                    else:
                        # msgid will be populated if this is an ACK from CM
                        msg_id = queued_message.message.msg_id

                    if queued_message.source == ConnectionName.CM:
                        _LOGGER.debug("Sending : %s", queued_message)

                    queued_message.message = self._message_builder.build_powerlink31_message(
                        msg_id,
                        queued_message.message.data,
                        queued_message.message.msg_type == VIS_ACK,
                        account_id="0"
                        if queued_message.destination == ConnectionName.ALARM
                        else None,
                    )
                elif (
                    isinstance(queued_message.message, PowerLink31Message)
                    and self.proxy.config.ENABLE_MSG_ID_TRANSLATION
                    and queued_message.message.msg_type in [VIS_BBA, VIS_ACK]
                ):
                    pl_msg = queued_message.message
                    translated_id: int | None = None

                    if (
                        queued_message.source == ConnectionName.VISONIC
                        and queued_message.destination == ConnectionName.ALARM
                    ):
                        if pl_msg.msg_type == VIS_BBA:
                            translated_id = (
                                self.message_id_mapper.map_visonic_to_alarm(
                                    pl_msg.msg_id
                                )
                            )
                            self.proxy.message_tracker.last_message_no = translated_id
                        elif pl_msg.msg_type == VIS_ACK:
                            translated_id = (
                                self.message_id_mapper.resolve_visonic_ack_for_alarm(
                                    pl_msg.msg_id
                                )
                            )
                    elif (
                        queued_message.source == ConnectionName.ALARM
                        and queued_message.destination == ConnectionName.VISONIC
                    ):
                        if pl_msg.msg_type == VIS_BBA:
                            translated_id = (
                                self.message_id_mapper.map_alarm_to_visonic(
                                    pl_msg.msg_id
                                )
                            )
                        elif pl_msg.msg_type == VIS_ACK:
                            translated_id = (
                                self.message_id_mapper.resolve_alarm_ack_for_visonic(
                                    pl_msg.msg_id
                                )
                            )

                    if translated_id is not None and translated_id != pl_msg.msg_id:
                        queued_message.message = self._message_builder.build_powerlink31_message(
                            translated_id,
                            pl_msg.data,
                            is_ack=pl_msg.msg_type == VIS_ACK,
                            account_id=pl_msg.account_id,
                            panel_id=pl_msg.panel_id,
                            message_class=pl_msg.message_class,
                        )

                await self.cb_send_message(queued_message)
            except Exception as ex:  # noqa: BLE001
                _LOGGER.error(
                    "Error sending message to connection manager.  Error is: %s\n%s",
                    ex,
                    traceback.format_exc(),
                )
            else:
                return queued_message.message.msg_id

            await asyncio.sleep(0.1)

    # Semaphore: PowerManage image (PIR camera) transfer
    # PowerManage requests images/video with 0xAD 0x0B (zone, frame count). The panel
    # then stops answering on the PowerLink link while it captures and uploads the film
    # over HTTPS, so Home Assistant requests are held back until the window closes.

    @staticmethod
    def is_image_request(message: PowerLink31Message) -> bool:
        """Return whether the message is a PowerManage 0xAD 0x0B image request."""
        return (
            message.msg_type == VIS_BBA
            and message.message_class == "ad"
            and len(message.data) > 2
            and message.data[2] == 0x0B
        )

    def image_transfer_active(self) -> bool:
        """Return whether the image transfer quiet window is still open."""
        return self.proxy.image_transfer_active()

    def should_drop_for_image_transfer(self, queue_entry: QueuedMessage) -> bool:
        """Return whether a queued Home Assistant request is dropped for the window.

        Home Assistant polls the panel periodically, so its PowerLink requests are
        discarded (not queued) while PowerManage collects images: queueing them would
        release a burst of stale requests the moment the window closes and saturate the
        panel's link again. ACKs and cloud traffic are never dropped.
        """
        return (
            self.image_transfer_active()
            and queue_entry.source == ConnectionName.ALARM_MONITOR
            and queue_entry.destination == ConnectionName.ALARM
            and queue_entry.message.msg_type == VIS_BBA
        )

    def start_image_transfer(self, message: PowerLink31Message) -> None:
        """Open the quiet window for a PowerManage image/film transfer."""
        quiet_seconds = self.proxy.config.IMAGE_TRANSFER_QUIET_SECONDS
        if quiet_seconds <= 0:
            return

        requested_at = time.monotonic()
        self.proxy.image_transfer_until = requested_at + quiet_seconds
        self._image_transfer_hold_logged = False
        zone = message.data[3] if len(message.data) > 3 else 0
        frames = message.data[4] if len(message.data) > 4 else 0
        _LOGGER.info(
            "IMAGE REQUEST: zone %s, %s frame(s). Holding Home Assistant traffic to "
            "the panel for %ss",
            zone,
            frames,
            quiet_seconds,
        )

        task = self.proxy.loop.create_task(
            self._warn_if_no_film(requested_at),
            name="Image transfer watchdog",
        )
        self._deferred_tasks.add(task)
        task.add_done_callback(self._deferred_tasks.discard)

    async def _warn_if_no_film(self, requested_at: float) -> None:
        """Warn once when an image request produced no film frames in time."""
        warn_seconds = max(self.proxy.config.IMAGE_TRANSFER_WARN_SECONDS, 1)
        deadline = requested_at + warn_seconds
        while time.monotonic() < deadline:
            if self.proxy.last_film_frame > requested_at:
                return
            await asyncio.sleep(0.5)

        if self.proxy.last_film_frame > requested_at:
            return

        _LOGGER.warning(
            "No film frames received %.0fs after the image request: the panel/module "
            "is not uploading to this proxy. Check that its film traffic reaches this "
            "host (ports %s and %s) and that the panel is not busy reporting elsewhere.",
            warn_seconds,
            self.proxy.config.WEBSERVER_ALT_PORT,
            self.proxy.config.WEBSERVER_PORT,
        )

    @property
    def is_rts(self):
        """Return if all link pipelines are ready to send."""
        return all(pipeline.rts.is_set() for pipeline in self._pipelines.values())

    def is_rts_for(self, name: ConnectionName) -> bool:
        """Return if a specific link pipeline is ready to send."""
        pipeline = self._pipelines.get(name)
        return pipeline.rts.is_set() if pipeline else True

    def hold_send_queue(self, name: ConnectionName | None = None):
        """Hold send queue for a specific link (or ALARM by default)."""
        target = name or ConnectionName.ALARM
        if pipeline := self._pipelines.get(target):
            pipeline.rts.clear()

    def release_send_queue(self, name: ConnectionName | None = None):
        """Release send queue for a specific link (or all links if None)."""
        if name is not None:
            if pipeline := self._pipelines.get(name):
                pipeline.rts.set()
        else:
            for pipeline in self._pipelines.values():
                pipeline.rts.set()

    async def wait_for_ack(self, name: ConnectionName, client_id: str, message_id: int):
        """Wait for ack notification on the target link pipeline."""
        pipeline = self._pipelines.get(name)
        if not pipeline:
            return
        self.hold_send_queue(name)

        # Create timeout event
        timeout = self.proxy.events.fire_event_later(
            self.proxy.config.ACK_TIMEOUT,
            Event(
                name,
                EventType.ACK_TIMEOUT,
                client_id,
                event_data={"msg_id": message_id},
            ),
        )
        await pipeline.rts.wait()
        timeout.cancel()

    def get_active_alarm_owner(self) -> ConnectionName | None:
        """Return current active alarm transaction owner if window has not expired."""
        if self.active_alarm_owner and time.monotonic() <= self.active_alarm_owner_until:
            return self.active_alarm_owner
        if self.active_alarm_owner is not None:
            self.release_alarm_transaction()
        return None

    def claim_alarm_transaction(self, owner: ConnectionName):
        """Claim alarm channel ownership for the configured transaction window."""
        self.active_alarm_owner = owner
        self.active_alarm_owner_until = (
            time.monotonic() + self.proxy.config.TRANSACTION_WINDOW_SECONDS
        )
        self.transaction_idle.clear()

    def release_alarm_transaction(self):
        """Release alarm channel ownership so queued clients can proceed."""
        self.active_alarm_owner = None
        self.active_alarm_owner_until = 0.0
        self.transaction_idle.set()

    def _alarm_quiet_seconds(self, client_id: int | str) -> float:
        """Seconds since the panel last showed any sign of life (TCP traffic or HTTPS)."""
        candidates: list[float] = []
        if info := self.proxy.clients.get_client(ConnectionName.ALARM, client_id):
            if info.last_received:
                candidates.append((dt.datetime.now() - info.last_received).total_seconds())
        if last_http := getattr(self.proxy, "last_panel_http_request", 0.0):
            candidates.append(time.monotonic() - last_http)
        return min(candidates) if candidates else float("inf")

    async def ack_timeout(self, event: Event):
        """ACK timeout callback."""

        _LOGGER.warning(
            "ACK Timeout: Waiting for ACK from %s for msg id %s",
            event.name,
            event.event_data.get("msg_id", "UNKOWN"),
            extra=MsgLogLevel.L3,
        )
        if pipeline := self._pipelines.get(event.name):
            pipeline.ack_awaiter = None
        self.release_send_queue(event.name)

        if event.name == ConnectionName.ALARM and event.client_id is not None:
            key = (event.name, event.client_id)
            count = self._consecutive_ack_timeouts.get(key, 0) + 1
            self._consecutive_ack_timeouts[key] = count
            if count >= self.proxy.config.ACK_TIMEOUT_DISCONNECT_THRESHOLD:
                quiet = self._alarm_quiet_seconds(event.client_id)
                if quiet < self.proxy.config.ACK_TIMEOUT_QUIET_SECONDS:
                    # The panel is alive (it still polls /scripts/update.php) but busy,
                    # e.g. capturing PIR camera images. Closing the link here aborts that
                    # work, so keep it and let the watchdog handle a truly dead link.
                    _LOGGER.info(
                        "Alarm %s has %s unacknowledged messages but was active %.1f s ago; "
                        "keeping the link",
                        event.client_id,
                        count,
                        quiet,
                        extra=MsgLogLevel.L1,
                    )
                    return
                _LOGGER.warning(
                    "Alarm %s failed to ACK %s consecutive messages and has been silent "
                    "for %.0f s; disconnecting stale connection",
                    event.client_id,
                    count,
                    quiet if quiet != float("inf") else -1,
                    extra=MsgLogLevel.L1,
                )
                self._consecutive_ack_timeouts.pop(key, None)
                self.proxy.events.fire_event(
                    Event(
                        name=ConnectionName.ALARM,
                        event_type=EventType.REQUEST_DISCONNECT,
                        client_id=event.client_id,
                    )
                )
