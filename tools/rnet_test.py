#!/usr/bin/env python3
"""
RNET test tool for Russound controllers (MCA-C5, CAS4.4) via ser2net (raw TCP).

Encoding as in RNETGate (skyslasher/rnetgate):
  - target: controller cc, zone 0, keypad 0x7F (controller)
  - source: controller cc, zone = target zone - 1, keypad 0x70 (external, no handshake)
    -> with --mode zero, zone 0 is always the source like in the HA library
       "russound" (to reproduce "only zone 1 reacts").

Commands:
  listen   log everything received
  query    request "all zone info" and the turn-on volume of the zones
  power    switch zones on/off and verify the state by request
  boot     measure the boot (switch the relay on right after starting)

Examples:
  python3 rnet_test.py --port 5002 query --zones 1-8
  python3 rnet_test.py --port 5002 power --zones 1-8 --state cycle
  python3 rnet_test.py --port 5002 power --zones 2 --state cycle --mode zero
  python3 rnet_test.py --port 5002 boot --fallback 73 --timeout 150
  python3 rnet_test.py --port 5002 listen --duration 60
"""

import argparse
import asyncio
import sys
import time

START, END, ESC = 0xF0, 0xF7, 0xF1
KID_CONTROLLER, KID_EXTERNAL = 0x7F, 0x70
MT_SETDATA, MT_REQUEST, MT_HANDSHAKE, MT_EVENT, MT_STATUS = 0, 1, 2, 5, 6
MT_NAMES = {0: "SetData", 1: "Request", 2: "Handshake", 5: "Event", 6: "Status"}
SEND_GAP = 0.1  # s between two messages

T0 = time.monotonic()


def ts() -> str:
    return f"{time.monotonic() - T0:8.2f}s"


def hexs(b: bytes) -> str:
    return " ".join(f"{x:02X}" for x in b)


# ----------------------------------------------------------------- Kodierung

def invert(data: bytes) -> bytes:
    out = bytearray()
    for b in data:
        if b > 0x7F:
            out += bytes((ESC, b ^ 0xFF))
        else:
            out.append(b)
    return bytes(out)


def deinvert(data: bytes) -> bytes:
    out, i = bytearray(), 0
    while i < len(data):
        if data[i] == ESC and i + 1 < len(data):
            out.append(data[i + 1] ^ 0xFF)
            i += 2
        else:
            out.append(data[i])
            i += 1
    return bytes(out)


def checksum(data: bytes) -> int:
    return (sum(data) + len(data)) & 0x7F


def enc_path(path) -> bytes:
    return bytes([len(path), *path]) if path else b"\x00"


def lohi(v: int) -> bytes:
    return bytes((v & 0xFF, (v >> 8) & 0xFF))


def build(target, source, mtype: int, body: bytes) -> bytes:
    raw = bytes([START, *target, *source, mtype]) + invert(body)
    return raw + bytes([checksum(raw), END])


def addr(cid: int, zone: int, mode: str):
    """cid/zone 1-based -> (target, source) 0-based."""
    target = (cid - 1, 0, KID_CONTROLLER)
    szone = (zone - 1) if mode == "target" else 0
    source = (cid - 1, szone, KID_EXTERNAL)
    return target, source


def msg_event(cid, zone, mode, event_id, e_ts=0, e_data=0, prio=1) -> bytes:
    body = enc_path([2, 0]) + enc_path([]) + lohi(event_id) + lohi(e_ts) + lohi(e_data) + bytes([prio])
    return build(*addr(cid, zone, mode), MT_EVENT, body)


def msg_request(cid, zone, mode, path) -> bytes:
    body = enc_path(path) + enc_path([]) + b"\x00"
    return build(*addr(cid, zone, mode), MT_REQUEST, body)


def req_all(cid, zone, mode):        # 2.0.z.7
    return msg_request(cid, zone, mode, [2, 0, zone - 1, 7])


def req_power(cid, zone, mode):      # 2.0.z.6
    return msg_request(cid, zone, mode, [2, 0, zone - 1, 6])


def req_turnon_vol(cid, zone, mode):  # 2.0.z.0.4
    return msg_request(cid, zone, mode, [2, 0, zone - 1, 0, 4])


def ev_power(cid, zone, mode, on: bool):  # Event 0xDC, ts=1/0, data=zone-1
    return msg_event(cid, zone, mode, 0xDC, 1 if on else 0, zone - 1)


# --------------------------------------------------------------- Dekodierung

def split_paths(body: bytes):
    tpl = body[0]
    tp = list(body[1:1 + tpl])
    spl = body[1 + tpl]
    sp = list(body[2 + tpl:2 + tpl + spl])
    return tp, sp, body[2 + tpl + spl:]


def pstr(p):
    return ".".join(map(str, p)) if p else "-"


class Frame:
    def __init__(self, raw: bytes):
        self.raw = raw
        self.valid = len(raw) >= 10 and checksum(raw[:-2]) == raw[-2]
        self.tgt = tuple(raw[1:4]) if len(raw) >= 8 else ()
        self.src = tuple(raw[4:7]) if len(raw) >= 8 else ()
        self.mtype = raw[7] if len(raw) >= 8 else -1
        self.body = deinvert(raw[8:-2]) if len(raw) >= 10 else b""
        self.tp = self.sp = []
        self.info = {}
        try:
            self._decode()
        except (IndexError, ValueError) as e:
            self.info["fehler"] = str(e)

    def _decode(self):
        b = self.body
        if self.mtype in (MT_SETDATA, MT_EVENT, MT_REQUEST):
            self.tp, self.sp, rest = split_paths(b)
            if self.mtype == MT_SETDATA:
                n = rest[4] + 256 * rest[5]
                self.info["data"] = list(rest[6:6 + n])
            elif self.mtype == MT_EVENT:
                self.info["event"] = rest[0] + 256 * rest[1]
                self.info["ts"] = rest[2] + 256 * rest[3]
                self.info["edata"] = rest[4] + 256 * rest[5]
                self.info["prio"] = rest[6]
        elif self.mtype == MT_STATUS:
            self.info["raw"] = list(b)

    # answer to a request? -> (controller 1-based, zone 1-based, parameter path)
    def response_key(self):
        if self.mtype == MT_SETDATA and len(self.sp) >= 4 and self.sp[:2] == [2, 0]:
            return (self.src[0] + 1, self.sp[2] + 1, tuple(self.sp[3:]))
        return None

    def describe(self) -> str:
        t = MT_NAMES.get(self.mtype, f"Typ{self.mtype}")
        head = (f"{t:9} {'OK ' if self.valid else 'CHK!'} "
                f"von {self.src[0]:02X}/{self.src[1]:02X}/{self.src[2]:02X} "
                f"an {self.tgt[0]:02X}/{self.tgt[1]:02X}/{self.tgt[2]:02X}")
        d = ""
        if self.mtype == MT_SETDATA:
            d = f" Pfad {pstr(self.sp)} -> {pstr(self.tp)} Daten {self.info.get('data')}"
            key = self.response_key()
            if key and key[2] == (7,):
                d += "  " + fmt_all(self.info["data"])
            if self.sp == [1, 1] and self.tgt[0] == 0x7F:
                txt = bytes(x for x in self.info.get("data", []) if 32 <= x < 127).decode()
                d += f"  << announcement/firmware '{txt}'"
        elif self.mtype == MT_EVENT:
            e = self.info["event"]
            d = (f" Pfad {pstr(self.tp)} Event 0x{e:03X} ts={self.info['ts']} "
                 f"data={self.info['edata']} prio={self.info['prio']}")
            d += {0x155: "  << BOOT START", 0x166: "  << 0x166 (boot done / alive)",
                  0xDC: "  (zone power)", 0xDE: "  (volume)",
                  0xC1: "  (source)"}.get(e, "")
        elif self.mtype == MT_REQUEST:
            d = f" Pfad {pstr(self.tp)}"
        elif self.mtype == MT_STATUS:
            d = f" roh {self.info.get('raw')}"
        return head + d


def fmt_all(data) -> str:
    if len(data) < 7:
        return f"(short: {data})"
    return (f"on={data[0]} source={data[1] + 1} vol={data[2]}/50 bass={data[3] - 10} "
            f"treble={data[4] - 10} loud={data[5]} bal={data[6] - 10}"
            + (f" sys={data[7]}" if len(data) > 7 else ""))


# ---------------------------------------------------------------- Verbindung

class RNET:
    def __init__(self, host, port, verbose=True):
        self.host, self.port, self.verbose = host, port, verbose
        self.buf = bytearray()
        self.responses = {}           # key -> (time, frame)
        self.frames = []              # all received frames (time, frame)
        self.first_rx = None
        self.broken = 0               # dropped truncated frames
        self.changed = asyncio.Event()

    async def connect(self):
        self.reader, self.writer = await asyncio.open_connection(self.host, self.port)
        print(f"{ts()} connected to {self.host}:{self.port}")
        self.task = asyncio.create_task(self._rx())

    async def close(self):
        ev = [(t, f.info.get("edata")) for t, f in self.frames
              if f.valid and f.mtype == MT_EVENT and f.info.get("event") == 0x166]
        print(f"\n[stats] frames: {len(self.frames)}, bad checksum: "
              f"{sum(1 for _, f in self.frames if not f.valid)}, truncated dropped: {self.broken}")
        if ev:
            print("[stats] event 0x166 (time / data): "
                  + ", ".join(f"{t:.1f}s/{d}" for t, d in ev))
        self.task.cancel()
        self.writer.close()

    async def send(self, data: bytes, label=""):
        if self.verbose:
            print(f"{ts()} TX {label:24} {hexs(data)}")
        self.writer.write(data)
        await self.writer.drain()
        await asyncio.sleep(SEND_GAP)

    async def _rx(self):
        while True:
            chunk = await self.reader.read(1024)
            if not chunk:
                print(f"{ts()} connection closed")
                return
            if self.first_rx is None:
                self.first_rx = time.monotonic() - T0
            self.buf += chunk
            while True:
                s = self.buf.find(START)
                if s < 0:
                    self.buf.clear()
                    break
                e = self.buf.find(END, s)
                if e < 0:
                    del self.buf[:s]
                    break
                # F0 only starts a valid frame (bytes >= 0x80 are escaped with F1).
                # Another F0 before F7 means the previous frame was cut off:
                # drop it and resync on the last F0.
                s2 = self.buf.rfind(START, s, e)
                if s2 > s:
                    if self.verbose:
                        print(f"{ts()} RX dropped (truncated): {hexs(bytes(self.buf[s:s2]))}")
                    self.broken += 1
                    s = s2
                raw = bytes(self.buf[s:e + 1])
                del self.buf[:e + 1]
                self._handle(Frame(raw))

    def _handle(self, f: Frame):
        now = time.monotonic() - T0
        self.frames.append((now, f))
        if self.verbose:
            print(f"{ts()} RX {f.describe()}")
            if not f.valid:
                print(f"{' ' * 13}raw: {hexs(f.raw)}")
        key = f.response_key()
        if key and f.valid:
            self.responses[key] = (now, f)
        self.changed.set()

    async def wait_response(self, key, timeout=1.5, since=0.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            r = self.responses.get(key)
            if r and r[0] >= since:
                return r[1]
            self.changed.clear()
            try:
                await asyncio.wait_for(self.changed.wait(), max(0.01, end - time.monotonic()))
            except asyncio.TimeoutError:
                pass
        return None

    def seen_event(self, event_id):
        for t, f in self.frames:
            if f.valid and f.mtype == MT_EVENT and f.info.get("event") == event_id:
                return t
        return None


# ------------------------------------------------------------------- Befehle

def parse_zones(s: str):
    zones = []
    for part in s.split(","):
        if "-" in part:
            a, b = part.split("-")
            zones += range(int(a), int(b) + 1)
        else:
            zones.append(int(part))
    return zones


async def cmd_listen(r: RNET, a):
    print(f"{ts()} listening {a.duration} s ...")
    await asyncio.sleep(a.duration)


async def cmd_query(r: RNET, a):
    results = {}
    for z in a.zones:
        t = time.monotonic() - T0
        await r.send(req_all(a.controller, z, a.mode), f"zone {z} all info")
        await r.send(req_turnon_vol(a.controller, z, a.mode), f"zone {z} turn-on vol")
        fa = await r.wait_response((a.controller, z, (7,)), since=t)
        fv = await r.wait_response((a.controller, z, (0, 4)), timeout=0.8, since=t)
        results[z] = (fa, fv)
        await asyncio.sleep(0.25)
    print("\n=== query result (controller %d, source mode %s) ===" % (a.controller, a.mode))
    for z, (fa, fv) in results.items():
        info = fmt_all(fa.info["data"]) if fa else "NO ANSWER"
        tv = f" turn_on_vol={fv.info['data'][0]}/50" if fv and fv.info.get("data") else ""
        print(f"zone {z}: {info}{tv}")


async def cmd_power(r: RNET, a):
    steps = {"on": [True], "off": [False], "cycle": [True, False]}[a.state]
    rows = []
    for z in a.zones:
        for on in steps:
            await r.send(ev_power(a.controller, z, a.mode, on), f"zone {z} {'ON' if on else 'OFF'}")
            await asyncio.sleep(a.settle)
            t = time.monotonic() - T0
            await r.send(req_power(a.controller, z, a.mode), f"zone {z} status?")
            f = await r.wait_response((a.controller, z, (6,)), since=t)
            got = f.info["data"][0] if f and f.info.get("data") else None
            ok = (got == (1 if on else 0))
            rows.append((z, "ON" if on else "OFF", got, ok))
        await asyncio.sleep(0.25)
    print("\n=== power result (controller %d, source mode %s) ===" % (a.controller, a.mode))
    for z, want, got, ok in rows:
        g = "no answer" if got is None else ("on" if got else "off")
        print(f"zone {z}: expected {want:3}  reported {g:13} {'OK' if ok else '<< MISMATCH'}")
    print("Note: listening/looking counts more than the reported state.")


async def cmd_boot(r: RNET, a):
    print(f"{ts()} switch the relay on NOW. Waiting for boot events, "
          f"fallback after {a.fallback} s, timeout {a.timeout} s.")
    done_at = None
    if a.poll_from is not None:
        # measure the earliest readiness: probe every second from poll_from
        while time.monotonic() - T0 < a.poll_from:
            await asyncio.sleep(0.2)
        print(f"{ts()} probing every second from now")
        while time.monotonic() - T0 < a.timeout:
            t = time.monotonic() - T0
            await r.send(req_power(a.controller, a.poll_zone, a.mode), f"Zone {a.poll_zone} Status?")
            if await r.wait_response((a.controller, a.poll_zone, (6,)), timeout=1.0, since=t):
                done_at = time.monotonic() - T0
                break
        a.timeout = 0  # skip the sequence below
    while time.monotonic() - T0 < a.timeout:
        if r.seen_event(0x166) is not None:
            await asyncio.sleep(1.0)  # like RNETGate: 1 s after boot done
            break
        if time.monotonic() - T0 >= a.fallback:
            print(f"{ts()} no 0x166 until the fallback time, probing now")
            break
        await asyncio.sleep(0.2)
    while time.monotonic() - T0 < a.timeout:
        t = time.monotonic() - T0
        await r.send(req_power(a.controller, a.poll_zone, a.mode), f"Zone {a.poll_zone} Status?")
        if await r.wait_response((a.controller, a.poll_zone, (6,)), timeout=2.0, since=t):
            done_at = time.monotonic() - T0
            break
    print("\n=== boot result ===")
    fr = r.first_rx
    print(f"first byte received : {fr:.2f} s" if fr is not None else "first byte: -")
    for eid, name in ((0x155, "event 0x155 (boot start)"), (0x166, "event 0x166 (boot done)")):
        t = r.seen_event(eid)
        print(f"{name:27}: {t:.2f} s" if t is not None else f"{name:27}: not seen")
    print(f"first answer        : {done_at:.2f} s" if done_at else "first answer        : NONE (boot error?)")


async def main():
    p = argparse.ArgumentParser(description="RNET test tool (ser2net raw TCP)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=5002, help="TCP port of the serial gateway")
    p.add_argument("--controller", type=int, default=1, help="controller id (1-based)")
    p.add_argument("--mode", choices=["target", "zero"], default="target",
                   help="source zone: target = target zone (RNETGate), zero = always zone 1 (HA library)")
    p.add_argument("-q", "--quiet", action="store_true", help="no TX/RX lines")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("listen"); s.add_argument("--duration", type=float, default=60)
    s = sub.add_parser("query"); s.add_argument("--zones", type=parse_zones, default=parse_zones("1-8"))
    s = sub.add_parser("power")
    s.add_argument("--zones", type=parse_zones, default=parse_zones("1-8"))
    s.add_argument("--state", choices=["on", "off", "cycle"], default="cycle")
    s.add_argument("--settle", type=float, default=1.5, help="wait after a power command in s")
    s = sub.add_parser("boot")
    s.add_argument("--fallback", type=float, default=73)
    s.add_argument("--timeout", type=float, default=150)
    s.add_argument("--poll-zone", type=int, default=1)
    s.add_argument("--poll-from", type=float, default=None,
                   help="probe every second from this second on (earliest readiness)")
    for sp in sub.choices.values():  # allow --mode after the command too
        sp.add_argument("--mode", choices=["target", "zero"], default=argparse.SUPPRESS)
    a = p.parse_args()

    r = RNET(a.host, a.port, verbose=not a.quiet)
    try:
        await r.connect()
    except OSError as e:
        sys.exit(f"connection to {a.host}:{a.port} failed: {e}")
    try:
        await {"listen": cmd_listen, "query": cmd_query, "power": cmd_power, "boot": cmd_boot}[a.cmd](r, a)
    finally:
        await r.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
