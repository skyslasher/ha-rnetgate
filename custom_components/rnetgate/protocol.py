"""Russound RNET protocol: framing, encoding, decoding and a TCP client.

This module has no Home Assistant dependency so it can be tested on its own.

Encoding follows RNETGate (github.com/skyslasher/rnetgate), verified on an
MCA-C5 and a CAS4.4:

* Target device:  controller, zone 0, keypad 0x7F (the controller itself).
* Source device:  controller, *target zone*, keypad 0x70 (external system,
  no handshake required). The MCA-C5 executes zone events for the zone given
  in the source address and ignores the zone in the event data.
* Bytes >= 0x80 in the body are sent as 0xF1 followed by the inverted byte.
* Checksum: sum of all bytes from 0xF0 to the last body byte plus the byte
  count, masked with 0x7F.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import Any

_LOGGER = logging.getLogger(__name__)

START = 0xF0
END = 0xF7
ESC = 0xF1

KID_CONTROLLER = 0x7F
KID_EXTERNAL = 0x70

MT_SET_DATA = 0
MT_REQUEST = 1
MT_HANDSHAKE = 2
MT_EVENT = 5
MT_STATUS = 6

# Events
EV_POWER = 0xDC  # timestamp = 1/0, data = zone - 1
EV_VOLUME = 0xDE  # timestamp = volume 0..50, data = zone - 1
EV_SOURCE = 0xC1  # data = source - 1
EV_BOOT_START = 0x155  # MCA-C5
EV_ALIVE = 0x166  # MCA-C5, also sent when the serial port is opened

# Request / set-data parameter paths below 2.0.<zone>
P_VOLUME = (1,)
P_SOURCE = (2,)
P_POWER = (6,)
P_ALL = (7,)
P_BASS = (0, 0)
P_TREBLE = (0, 1)
P_LOUDNESS = (0, 2)
P_BALANCE = (0, 3)
P_TURN_ON_VOLUME = (0, 4)

VOLUME_MAX = 50  # raw RNET volume steps


# --------------------------------------------------------------- encoding


def invert(data: bytes) -> bytes:
    """Escape body bytes >= 0x80."""
    out = bytearray()
    for byte in data:
        if byte > 0x7F:
            out += bytes((ESC, byte ^ 0xFF))
        else:
            out.append(byte)
    return bytes(out)


def deinvert(data: bytes) -> bytes:
    """Undo the escaping of body bytes."""
    out = bytearray()
    i = 0
    while i < len(data):
        if data[i] == ESC and i + 1 < len(data):
            out.append(data[i + 1] ^ 0xFF)
            i += 2
        else:
            out.append(data[i])
            i += 1
    return bytes(out)


def checksum(data: bytes) -> int:
    """Calculate the RNET checksum."""
    return (sum(data) + len(data)) & 0x7F


def enc_path(path: tuple[int, ...] | list[int]) -> bytes:
    """Encode a path (length byte + elements)."""
    return bytes([len(path), *path]) if path else b"\x00"


def lohi(value: int) -> bytes:
    """Encode a 16 bit value little endian."""
    return bytes((value & 0xFF, (value >> 8) & 0xFF))


def build(
    target: tuple[int, int, int], source: tuple[int, int, int], mtype: int, body: bytes
) -> bytes:
    """Build a complete RNET frame."""
    raw = bytes([START, *target, *source, mtype]) + invert(body)
    return raw + bytes([checksum(raw), END])


def addresses(
    controller: int, zone: int
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Return (target, source) device ids; controller and zone are 1-based."""
    return (controller - 1, 0, KID_CONTROLLER), (controller - 1, zone - 1, KID_EXTERNAL)


def zone_path(zone: int, param: tuple[int, ...]) -> list[int]:
    """Return the path 2.0.<zone-1>.<param...>."""
    return [2, 0, zone - 1, *param]


def build_event(
    controller: int, zone: int, event_id: int, ts: int = 0, data: int = 0, prio: int = 1
) -> bytes:
    """Build an event message (sent as if from a keypad in the zone)."""
    body = (
        enc_path([2, 0])
        + enc_path([])
        + lohi(event_id)
        + lohi(ts)
        + lohi(data)
        + bytes([prio])
    )
    return build(*addresses(controller, zone), MT_EVENT, body)


def build_request(controller: int, zone: int, param: tuple[int, ...]) -> bytes:
    """Build a request for a zone parameter."""
    body = enc_path(zone_path(zone, param)) + enc_path([]) + b"\x00"
    return build(*addresses(controller, zone), MT_REQUEST, body)


def build_set_data(
    controller: int, zone: int, param: tuple[int, ...], data: bytes
) -> bytes:
    """Build a set-data message for a zone parameter."""
    body = (
        enc_path(zone_path(zone, param))
        + enc_path([])
        + lohi(0)
        + lohi(1)
        + lohi(len(data))
        + data
    )
    return build(*addresses(controller, zone), MT_SET_DATA, body)


def power(controller: int, zone: int, on: bool) -> bytes:
    """Zone on/off."""
    return build_event(controller, zone, EV_POWER, 1 if on else 0, zone - 1)


def select_source(controller: int, zone: int, source: int) -> bytes:
    """Select a source (1-based)."""
    return build_event(controller, zone, EV_SOURCE, 0, source - 1)


def set_volume(controller: int, zone: int, volume: int) -> bytes:
    """Set the zone volume (raw 0..50)."""
    volume = max(0, min(VOLUME_MAX, volume))
    return build_event(controller, zone, EV_VOLUME, volume, zone - 1)


# --------------------------------------------------------------- decoding


class Frame:
    """A received RNET frame."""

    def __init__(self, raw: bytes) -> None:
        """Decode a frame including the start and end byte."""
        self.raw = raw
        self.valid = len(raw) >= 10 and checksum(raw[:-2]) == raw[-2]
        self.target: tuple[int, ...] = tuple(raw[1:4]) if len(raw) >= 8 else ()
        self.source: tuple[int, ...] = tuple(raw[4:7]) if len(raw) >= 8 else ()
        self.mtype = raw[7] if len(raw) >= 8 else -1
        self.body = deinvert(raw[8:-2]) if len(raw) >= 10 else b""
        self.target_path: list[int] = []
        self.source_path: list[int] = []
        self.data: bytes = b""
        self.event_id = self.event_ts = self.event_data = self.event_prio = 0
        if self.valid:
            try:
                self._decode()
            except IndexError:
                self.valid = False

    def _decode(self) -> None:
        body = self.body
        if self.mtype in (MT_SET_DATA, MT_EVENT, MT_REQUEST):
            tpl = body[0]
            self.target_path = list(body[1 : 1 + tpl])
            spl = body[1 + tpl]
            self.source_path = list(body[2 + tpl : 2 + tpl + spl])
            rest = body[2 + tpl + spl :]
            if self.mtype == MT_SET_DATA:
                count = rest[4] + 256 * rest[5]
                self.data = bytes(rest[6 : 6 + count])
            elif self.mtype == MT_EVENT:
                self.event_id = rest[0] + 256 * rest[1]
                self.event_ts = rest[2] + 256 * rest[3]
                self.event_data = rest[4] + 256 * rest[5]
                self.event_prio = rest[6]
        elif self.mtype == MT_STATUS:
            self.data = body

    def zone_response(self) -> tuple[int, int, tuple[int, ...]] | None:
        """Return (controller, zone, param) for answers to zone requests (1-based)."""
        if (
            self.valid
            and self.mtype == MT_SET_DATA
            and len(self.source_path) >= 4
            and self.source_path[:2] == [2, 0]
        ):
            return (self.source[0] + 1, self.source_path[2] + 1, tuple(self.source_path[3:]))
        return None

    def __repr__(self) -> str:
        """Return a compact description for logging."""
        return (
            f"<Frame type={self.mtype} valid={self.valid} "
            f"src={self.source} tgt={self.target} sp={self.source_path} "
            f"tp={self.target_path} data={self.data.hex()} ev=0x{self.event_id:X}>"
        )


class FrameParser:
    """Reassemble frames from a byte stream."""

    def __init__(self) -> None:
        """Initialize the parser."""
        self._buf = bytearray()
        self.broken = 0

    def feed(self, chunk: bytes) -> list[Frame]:
        """Add bytes and return all complete frames."""
        self._buf += chunk
        frames: list[Frame] = []
        while True:
            start = self._buf.find(START)
            if start < 0:
                self._buf.clear()
                break
            end = self._buf.find(END, start)
            if end < 0:
                del self._buf[:start]
                break
            # 0xF0 only occurs at the start of a valid frame (bytes >= 0x80 are
            # escaped). Another 0xF0 before the end byte means the previous frame
            # was cut off; drop it and resync on the last start byte.
            restart = self._buf.rfind(START, start, end)
            if restart > start:
                self.broken += 1
                _LOGGER.debug("Dropped truncated frame: %s", self._buf[start:restart].hex())
                start = restart
            frames.append(Frame(bytes(self._buf[start : end + 1])))
            del self._buf[: end + 1]
        return frames


# ----------------------------------------------------------------- client


class RNETClient:
    """Persistent TCP connection to a serial gateway (e.g. ser2net, raw TCP)."""

    def __init__(
        self,
        host: str,
        port: int,
        on_frame: Callable[[Frame], None],
        on_connection: Callable[[bool], None],
        send_gap: float = 0.1,
        reconnect_min: float = 5,
        reconnect_max: float = 60,
    ) -> None:
        """Initialize the client."""
        self.host = host
        self.port = port
        self._on_frame = on_frame
        self._on_connection = on_connection
        self._send_gap = send_gap
        self._reconnect_min = reconnect_min
        self._reconnect_max = reconnect_max
        self._queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._writer: asyncio.StreamWriter | None = None
        self._task: asyncio.Task[Any] | None = None
        self._connected = False
        self._closing = False
        self.parser = FrameParser()

    @property
    def connected(self) -> bool:
        """Return True while the TCP connection is up."""
        return self._connected

    def start(self) -> None:
        """Start connecting (runs until stop())."""
        self._closing = False
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._run())

    async def stop(self) -> None:
        """Close the connection."""
        self._closing = True
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self._set_connected(False)

    def send(self, data: bytes) -> None:
        """Queue a frame for sending (dropped while disconnected)."""
        if self._connected:
            self._queue.put_nowait(data)

    def _set_connected(self, value: bool) -> None:
        if value != self._connected:
            self._connected = value
            self._on_connection(value)

    async def _run(self) -> None:
        delay = self._reconnect_min
        logged = False
        while not self._closing:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port), timeout=10
                )
            except (OSError, TimeoutError) as err:
                if not logged:
                    _LOGGER.warning(
                        "Cannot connect to %s:%s (%s), retrying", self.host, self.port, err
                    )
                    logged = True
                await asyncio.sleep(delay)
                delay = min(delay * 2, self._reconnect_max)
                continue
            if logged:
                _LOGGER.info("Connected to %s:%s", self.host, self.port)
            logged = False
            delay = self._reconnect_min
            self._writer = writer
            while not self._queue.empty():
                self._queue.get_nowait()
            self._set_connected(True)
            sender = asyncio.get_running_loop().create_task(self._sender(writer))
            try:
                while True:
                    chunk = await reader.read(1024)
                    if not chunk:
                        break
                    for frame in self.parser.feed(chunk):
                        try:
                            self._on_frame(frame)
                        except Exception:  # noqa: BLE001 - never kill the reader
                            _LOGGER.exception("Error handling %s", frame)
            except OSError as err:
                _LOGGER.warning("Connection to %s:%s lost: %s", self.host, self.port, err)
            finally:
                sender.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await sender
                writer.close()
                self._writer = None
                self._set_connected(False)
            if not self._closing:
                await asyncio.sleep(self._reconnect_min)

    async def _sender(self, writer: asyncio.StreamWriter) -> None:
        while True:
            data = await self._queue.get()
            writer.write(data)
            await writer.drain()
            await asyncio.sleep(self._send_gap)
