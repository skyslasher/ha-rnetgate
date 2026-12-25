"""A simulated Russound controller behind a raw-TCP serial gateway.

Behaves like the MCA-C5 as observed on the real device: zone events are
executed for the zone in the *source* address, requests are answered with
set-data messages, nothing is answered while "booting" or "off".
"""

from __future__ import annotations

import asyncio

from custom_components.rnetgate import protocol as p


class FakeController:
    """Simulated controller."""

    def __init__(self, zones: int = 8, controller_id: int = 1) -> None:
        """Initialize."""
        self.cid = controller_id - 1
        self.zones = {
            z: {"power": 0, "source": 0, "volume": 20, "bass": 10, "treble": 10,
                "loudness": 1, "balance": 10, "turn_on": 10}
            for z in range(zones)
        }
        self.responsive = True
        self.received: list[p.Frame] = []
        self._server: asyncio.base_events.Server | None = None
        self._writers: list[asyncio.StreamWriter] = []
        self.port = 0

    async def start(self) -> None:
        """Listen on a free local port."""
        self._server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        """Stop the server."""
        for w in self._writers:
            w.close()
        if self._server:
            self._server.close()
            await self._server.wait_closed()

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.append(writer)
        parser = p.FrameParser()
        try:
            while data := await reader.read(1024):
                for frame in parser.feed(data):
                    self.received.append(frame)
                    for out in self._handle(frame):
                        writer.write(out)
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError):
            pass

    def _answer(self, zone: int, param: list[int], data: bytes) -> bytes:
        body = (
            p.enc_path([])
            + p.enc_path([2, 0, zone, *param])
            + p.lohi(0) + p.lohi(1) + p.lohi(len(data)) + data
        )
        return p.build((self.cid, 0, 0x70), (self.cid, 0, 0x7F), p.MT_SET_DATA, body)

    def _handle(self, frame: p.Frame) -> list[bytes]:
        if not frame.valid or not self.responsive:
            return []
        zone = frame.source[1]  # zone of the sending "keypad"
        if zone not in self.zones:
            return []
        z = self.zones[zone]
        if frame.mtype == p.MT_EVENT:
            if frame.event_id == p.EV_POWER:
                z["power"] = 1 if frame.event_ts else 0
                if z["power"]:
                    z["volume"] = z["turn_on"]
            elif frame.event_id == p.EV_SOURCE:
                z["source"] = frame.event_data
            elif frame.event_id == p.EV_VOLUME:
                z["volume"] = frame.event_ts
            return []
        if frame.mtype == p.MT_SET_DATA:
            param = tuple(frame.target_path[3:])
            key = {p.P_BASS: "bass", p.P_TREBLE: "treble", p.P_LOUDNESS: "loudness",
                   p.P_BALANCE: "balance", p.P_TURN_ON_VOLUME: "turn_on"}.get(param)
            if key:
                z[key] = frame.data[0]
            return []
        if frame.mtype == p.MT_REQUEST:
            param = tuple(frame.target_path[3:])
            values = {
                p.P_POWER: [z["power"]], p.P_SOURCE: [z["source"]], p.P_VOLUME: [z["volume"]],
                p.P_BASS: [z["bass"]], p.P_TREBLE: [z["treble"]], p.P_LOUDNESS: [z["loudness"]],
                p.P_BALANCE: [z["balance"]], p.P_TURN_ON_VOLUME: [z["turn_on"]],
                p.P_ALL: [z["power"], z["source"], z["volume"], z["bass"], z["treble"],
                          z["loudness"], z["balance"], 0, 0x44, 0x44, 0, 0],
            }.get(param)
            if values is None:
                return []
            return [self._answer(zone, list(param), bytes(values))]
        return []
