"""Controller model: connection, state, boot detection and relay handling."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from . import protocol as p
from .const import (
    BOOT_ERROR_POLL_INTERVAL,
    CONF_DEFAULT_BALANCE,
    CONF_DEFAULT_BASS,
    CONF_DEFAULT_LOUDNESS,
    CONF_DEFAULT_SOURCE,
    CONF_DEFAULT_TREBLE,
    CONF_DEFAULT_TURN_ON_VOLUME,
    CONF_HIDDEN,
    CONF_LOCK_ENABLED,
    CONF_LOCK_ZONES,
    CONF_METADATA_ENTITY,
    DEFAULT_SOURCE_LAST,
    EVENT_BOOT_ERROR,
    LOUDNESS_OFF,
    LOUDNESS_ON,
    MISSED_BEFORE_REDETECT,
    RECONNECT_MAX,
    RECONNECT_MIN,
    REFRESH_INTERVAL,
    RELAY_CYCLE_OFF_TIME,
    REQUEST_RETRIES,
    REQUEST_TIMEOUT,
    SEND_GAP,
    STATUS_BOOT_ERROR,
    STATUS_BOOTING,
    STATUS_DISCONNECTED,
    STATUS_OFF,
    STATUS_ON,
    STATUS_STANDBY,
    ZONE_REFRESH_GAP,
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class ControllerSettings:
    """Static settings of one controller."""

    name: str
    host: str
    port: int
    controller_id: int
    model: str
    zones: list[int]
    source_count: int
    relay_entity: str | None
    poll_start: float
    poll_interval: float
    boot_timeout: float
    boot_retries: int
    notify_boot_error: bool = True
    zone_options: dict[int, dict[str, Any]] = field(default_factory=dict)
    source_options: dict[int, dict[str, Any]] = field(default_factory=dict)


@dataclass
class ZoneState:
    """Last known state of a zone (raw RNET values)."""

    power: bool | None = None
    source: int | None = None  # 1-based
    volume: int | None = None  # 0..50
    bass: int | None = None  # -10..10
    treble: int | None = None  # -10..10
    balance: int | None = None  # -10..10
    loudness: bool | None = None
    turn_on_volume: int | None = None  # 0..50
    extra: dict[str, Any] = field(default_factory=dict)


class RNETController:
    """One Russound controller reached through a serial gateway."""

    def __init__(self, hass: HomeAssistant, settings: ControllerSettings) -> None:
        """Initialize the controller."""
        self.hass = hass
        self.settings = settings
        self.zones: dict[int, ZoneState] = {z: ZoneState() for z in settings.zones}
        self._client = p.RNETClient(
            settings.host,
            settings.port,
            self._on_frame,
            self._on_connection,
            send_gap=SEND_GAP,
            reconnect_min=RECONNECT_MIN,
            reconnect_max=RECONNECT_MAX,
        )
        self._listeners: list[Callable[[], None]] = []
        self._waiters: dict[tuple[int, tuple[int, ...]], list[asyncio.Future[p.Frame]]] = {}
        self._ready = False
        self._booting = False
        self._boot_error = False
        self._boot_task: asyncio.Task[Any] | None = None
        self._boot_hint = asyncio.Event()
        self._refresh_task: asyncio.Task[Any] | None = None
        self._refresh_pending: set[int] = set()
        self._missed = 0
        self._retries_left = settings.boot_retries
        self._repairing = False
        self._pending_on: dict[int, int | None] = {}  # zone -> source to select
        self._pending_values: dict[tuple[int, tuple[int, ...]], int] = {}
        self._unsub: list[Callable[[], None]] = []
        self._periodic: asyncio.TimerHandle | None = None
        self._last_status: str | None = None
        self.transport_controls = False  # set by the transport controls switch
        self.preselected: dict[int, int | None] = {z: None for z in settings.zones}
        # zone -> volume (raw 0..50) to restore; present only while muted
        self.muted: dict[int, int] = {}
        # source -> locked; only sources with lock enabled are present
        self.locks: dict[int, bool] = {
            s: True
            for s, o in settings.source_options.items()
            if o.get(CONF_LOCK_ENABLED)
        }
        self.last_activity: datetime | None = None
        self.media_players: dict[int, Any] = {}  # zone -> media player entity
        self._lock_task: asyncio.Task[Any] | None = None

    # ------------------------------------------------------------ lifecycle

    async def async_start(self) -> None:
        """Connect and start boot detection."""
        if self.settings.relay_entity:
            self._unsub.append(
                async_track_state_change_event(
                    self.hass, [self.settings.relay_entity], self._relay_changed
                )
            )
        metadata = [
            o[CONF_METADATA_ENTITY]
            for o in self.settings.source_options.values()
            if o.get(CONF_METADATA_ENTITY)
        ]
        if metadata:
            self._unsub.append(
                async_track_state_change_event(self.hass, metadata, self._metadata_changed)
            )
        self._client.start()
        if self.relay_state is False:
            self._notify()
        else:
            # Controller may already be running (HA restart): probe right away.
            self._start_boot(after_power_on=False)

    async def async_stop(self) -> None:
        """Disconnect and cancel all tasks."""
        for unsub in self._unsub:
            unsub()
        self._unsub.clear()
        if self._periodic:
            self._periodic.cancel()
        for task in (self._boot_task, self._refresh_task):
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        await self._client.stop()

    # ------------------------------------------------------------ listeners

    @callback
    def add_listener(self, update: Callable[[], None]) -> Callable[[], None]:
        """Register a state listener; returns a remove function."""
        self._listeners.append(update)

        def remove() -> None:
            self._listeners.remove(update)

        return remove

    @callback
    def notify_listeners(self) -> None:
        """Push the current state to all entities."""
        self._notify()

    # ------------------------------------------------------------ activity

    @callback
    def touch(self) -> None:
        """Record an operation (zone change or running stream)."""
        self.last_activity = dt_util.utcnow()

    @property
    def streaming(self) -> bool:
        """True while a metadata source of this controller is playing."""
        for opts in self.settings.source_options.values():
            entity = opts.get(CONF_METADATA_ENTITY)
            if entity and (state := self.hass.states.get(entity)) and state.state == "playing":
                return True
        return False

    @callback
    def _metadata_changed(self, event: Event[EventStateChangedData]) -> None:
        new = event.data["new_state"]
        if new is not None and new.state in ("playing", "paused"):
            self.touch()
        self._notify()

    # ------------------------------------------------------------ sources

    def source_allowed(self, zone: int, source: int) -> bool:
        """False if the source is locked to other zones."""
        if not self.locks.get(source):
            return True
        allowed = self.settings.source_options[source].get(CONF_LOCK_ZONES, [])
        return str(zone) in [str(z) for z in allowed]

    def fallback_source(self, zone: int, avoid: int | None = None) -> int | None:
        """Default source of the zone, else the first visible allowed source."""
        default = self.settings.zone_options.get(zone, {}).get(CONF_DEFAULT_SOURCE)
        candidates: list[int] = []
        if default not in (None, "", DEFAULT_SOURCE_LAST):
            candidates.append(int(default))
        candidates += [
            s for s, o in sorted(self.settings.source_options.items()) if not o.get(CONF_HIDDEN)
        ]
        for source in candidates:
            if source != avoid and self.source_allowed(zone, source):
                return source
        return None

    @callback
    def set_lock(self, source: int, locked: bool) -> None:
        """Lock or unlock a source; running zones that may not use it switch away."""
        if source not in self.locks:
            return
        self.locks[source] = locked
        self._notify()
        self._schedule_lock_check()

    @callback
    def _schedule_lock_check(self) -> None:
        if not self._ready or (self._lock_task and not self._lock_task.done()):
            return
        self._lock_task = self.hass.async_create_background_task(
            self._enforce_locks(), f"rnetgate locks {self.settings.name}"
        )

    async def _enforce_locks(self) -> None:
        await asyncio.sleep(0.3)
        for zone, state in self.zones.items():
            if state.power and state.source and not self.source_allowed(zone, state.source):
                target = self.fallback_source(zone, avoid=state.source)
                _LOGGER.info(
                    "%s: source %s is locked for zone %s, switching to %s",
                    self.settings.name, state.source, zone, target,
                )
                if target:
                    await self.async_select_source(zone, target)
        for zone, pre in self.preselected.items():
            if pre and not self.source_allowed(zone, pre):
                self.preselected[zone] = self.fallback_source(zone, avoid=pre)
        self._notify()

    # ------------------------------------------------------------ defaults

    async def async_apply_defaults(self, power_on: bool = False) -> None:
        """Load the configured defaults of all zones (sent once ready)."""
        for zone in self.settings.zones:
            opts = self.settings.zone_options.get(zone, {})
            for key, param in (
                (CONF_DEFAULT_BASS, p.P_BASS),
                (CONF_DEFAULT_TREBLE, p.P_TREBLE),
                (CONF_DEFAULT_BALANCE, p.P_BALANCE),
            ):
                if opts.get(key) is not None:
                    await self.async_set_user_value(zone, param, int(opts[key]))
            if opts.get(CONF_DEFAULT_TURN_ON_VOLUME) is not None:
                await self.async_set_user_value(
                    zone, p.P_TURN_ON_VOLUME, round(float(opts[CONF_DEFAULT_TURN_ON_VOLUME]) / 2)
                )
            loud = opts.get(CONF_DEFAULT_LOUDNESS)
            if loud in (LOUDNESS_ON, LOUDNESS_OFF):
                await self.async_set_user_value(zone, p.P_LOUDNESS, 1 if loud == LOUDNESS_ON else 0)
            default = opts.get(CONF_DEFAULT_SOURCE)
            if default not in (None, "", DEFAULT_SOURCE_LAST):
                source = int(default)
                if self.source_allowed(zone, source):
                    self.preselected[zone] = source
        self._notify()
        if power_on:
            await self.async_power_up()

    def current_values(self, zone: int) -> dict[str, Any]:
        """Current tone values of a zone in the format of the zone defaults."""
        state = self.zones[zone]
        values: dict[str, Any] = {}
        if state.bass is not None:
            values[CONF_DEFAULT_BASS] = state.bass
        if state.treble is not None:
            values[CONF_DEFAULT_TREBLE] = state.treble
        if state.balance is not None:
            values[CONF_DEFAULT_BALANCE] = state.balance
        if state.turn_on_volume is not None:
            values[CONF_DEFAULT_TURN_ON_VOLUME] = state.turn_on_volume * 2
        if state.loudness is not None:
            values[CONF_DEFAULT_LOUDNESS] = LOUDNESS_ON if state.loudness else LOUDNESS_OFF
        return values

    @callback
    def _notify(self) -> None:
        status = self.status
        if status != self._last_status:
            _LOGGER.debug("%s: status %s -> %s", self.settings.name, self._last_status, status)
            self._last_status = status
        for update in list(self._listeners):
            update()

    # ------------------------------------------------------------ status

    @property
    def relay_state(self) -> bool | None:
        """True/False for the relay, None if not configured or unknown."""
        if not self.settings.relay_entity:
            return None
        state = self.hass.states.get(self.settings.relay_entity)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        return state.state == STATE_ON

    @property
    def ready(self) -> bool:
        """True when the controller answers requests."""
        return self._ready

    @property
    def status(self) -> str:
        """Overall controller status."""
        if self.relay_state is False:
            return STATUS_OFF
        if self._booting:
            return STATUS_BOOTING
        if self._boot_error:
            return STATUS_BOOT_ERROR
        if not self._client.connected:
            return STATUS_DISCONNECTED
        if not self._ready:
            return STATUS_BOOTING
        if any(z.power for z in self.zones.values()):
            return STATUS_ON
        return STATUS_STANDBY

    def is_starting(self, zone: int) -> bool:
        """True while a power-on of this zone waits for the controller."""
        return zone in self._pending_on

    @property
    def parser_errors(self) -> int:
        """Number of truncated frames dropped so far."""
        return self._client.parser.broken

    # ------------------------------------------------------------ relay

    @callback
    def _relay_changed(self, event: Event[EventStateChangedData]) -> None:
        new = event.data["new_state"]
        old = event.data["old_state"]
        if new is None or (old is not None and old.state == new.state):
            return
        if new.state == STATE_ON:
            _LOGGER.debug("%s: relay on, waiting for boot", self.settings.name)
            self._start_boot(after_power_on=True)
        elif new.state == STATE_OFF:
            self._cancel_boot()
            self._ready = False
            self._booting = False
            if not self._repairing:
                self._boot_error = False
                self._pending_on.clear()
                self._retries_left = self.settings.boot_retries
            for zone in self.zones.values():
                zone.power = False
            self._notify()

    async def _relay(self, on: bool) -> None:
        if not self.settings.relay_entity:
            return
        await self.hass.services.async_call(
            self.settings.relay_entity.split(".", 1)[0],
            "turn_on" if on else "turn_off",
            {"entity_id": self.settings.relay_entity},
            blocking=True,
        )

    # ------------------------------------------------------------ boot

    def _cancel_boot(self) -> None:
        if self._boot_task and not self._boot_task.done():
            self._boot_task.cancel()
        self._boot_task = None

    @callback
    def _start_boot(self, after_power_on: bool) -> None:
        self._cancel_boot()
        self._ready = False
        self._booting = True
        self._boot_error = False
        self._boot_hint.clear()
        self._notify()
        self._boot_task = self.hass.async_create_background_task(
            self._boot(after_power_on), f"rnetgate boot {self.settings.name}"
        )

    async def _sleep_or_hint(self, seconds: float) -> None:
        self._boot_hint.clear()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._boot_hint.wait(), timeout=seconds)

    async def _boot(self, after_power_on: bool) -> None:
        s = self.settings
        started = time.monotonic()
        if after_power_on:
            await self._sleep_or_hint(s.poll_start)
        first_zone = s.zones[0]
        while True:
            if self.relay_state is False:
                return
            if self._client.connected and await self._request(
                first_zone, p.P_POWER, retries=0, timeout=1.0, count_miss=False
            ):
                break
            elapsed = time.monotonic() - started
            if not self._boot_error and elapsed > s.boot_timeout:
                _LOGGER.warning(
                    "%s: no answer %.0f s after start, boot error", s.name, elapsed
                )
                self._boot_error = True
                self._booting = False
                self._notify()
                final = not (self._retries_left > 0 and s.relay_entity)
                self.hass.bus.async_fire(
                    EVENT_BOOT_ERROR,
                    {"controller": s.name, "retries_left": self._retries_left, "final": final},
                )
                if final and s.notify_boot_error:
                    persistent_notification.async_create(
                        self.hass,
                        f"{s.name}: no answer from the controller {s.boot_timeout:.0f} s after start"
                        + (f" and after {s.boot_retries} repair attempts." if s.boot_retries else "."),
                        title=f"RNETGate {s.name}: boot error",
                        notification_id=f"rnetgate_boot_error_{s.name}",
                    )
                if self._retries_left > 0 and s.relay_entity:
                    self._retries_left -= 1
                    _LOGGER.warning(
                        "%s: repair attempt (relay off/on), %d left",
                        s.name,
                        self._retries_left,
                    )
                    self.hass.async_create_background_task(
                        self._repair(), f"rnetgate repair {s.name}"
                    )
                    return
                self._repairing = False
            await self._sleep_or_hint(
                BOOT_ERROR_POLL_INTERVAL if self._boot_error else s.poll_interval
            )
        # ready
        _LOGGER.info(
            "%s: ready after %.1f s", s.name, time.monotonic() - started
        )
        self._ready = True
        self._booting = False
        self._boot_error = False
        self._repairing = False
        self._missed = 0
        self._retries_left = s.boot_retries
        persistent_notification.async_dismiss(self.hass, f"rnetgate_boot_error_{s.name}")
        self._notify()
        await self._refresh_all()
        await self._run_pending()
        self._schedule_periodic()

    async def _repair(self) -> None:
        self._repairing = True
        try:
            await self._relay(False)
            await asyncio.sleep(RELAY_CYCLE_OFF_TIME)
            await self._relay(True)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("%s: repair attempt failed", self.settings.name)
            self._repairing = False

    def _schedule_periodic(self) -> None:
        if self._periodic:
            self._periodic.cancel()

        def _tick() -> None:
            if self.streaming:
                self.touch()
            if self._ready:
                self.hass.async_create_background_task(
                    self._refresh_all(), f"rnetgate refresh {self.settings.name}"
                )
            self._schedule_periodic()

        self._periodic = self.hass.loop.call_later(REFRESH_INTERVAL, _tick)

    # ------------------------------------------------------------ connection

    @callback
    def _on_connection(self, connected: bool) -> None:
        _LOGGER.debug("%s: connection %s", self.settings.name, connected)
        if connected and self.relay_state is not False and not self._booting:
            self._start_boot(after_power_on=False)
        if not connected:
            self._ready = False
        self._notify()

    # ------------------------------------------------------------ requests

    async def _request(
        self,
        zone: int,
        param: tuple[int, ...],
        retries: int = REQUEST_RETRIES,
        timeout: float = REQUEST_TIMEOUT,
        count_miss: bool = True,
    ) -> p.Frame | None:
        """Request a zone parameter and wait for the answer."""
        key = (zone, param)
        for _ in range(retries + 1):
            if not self._client.connected:
                return None
            fut: asyncio.Future[p.Frame] = self.hass.loop.create_future()
            self._waiters.setdefault(key, []).append(fut)
            self._client.send(p.build_request(self.settings.controller_id, zone, param))
            try:
                frame = await asyncio.wait_for(fut, timeout)
            except TimeoutError:
                continue
            finally:
                waiters = self._waiters.get(key, [])
                if fut in waiters:
                    waiters.remove(fut)
            self._missed = 0
            return frame
        if count_miss and self._ready:
            self._missed += 1
            if self._missed >= MISSED_BEFORE_REDETECT:
                _LOGGER.warning(
                    "%s: %d requests unanswered, re-detecting controller",
                    self.settings.name,
                    self._missed,
                )
                self._missed = 0
                self._start_boot(after_power_on=False)
        return None

    async def async_refresh_zone(self, zone: int) -> None:
        """Read all values of a zone."""
        await self._request(zone, p.P_ALL)
        await self._request(zone, p.P_TURN_ON_VOLUME)

    async def _refresh_all(self) -> None:
        for zone in self.settings.zones:
            if not self._ready:
                return
            await self.async_refresh_zone(zone)
            await asyncio.sleep(ZONE_REFRESH_GAP)

    @callback
    def _schedule_zone_refresh(self, zone: int | None) -> None:
        """Debounced refresh after unsolicited messages."""
        if not self._ready:
            return
        if zone is None:
            self._refresh_pending.update(self.settings.zones)
        elif zone in self.zones:
            self._refresh_pending.add(zone)
        else:
            return
        if self._refresh_task and not self._refresh_task.done():
            return

        async def _run() -> None:
            await asyncio.sleep(0.3)
            while self._refresh_pending:
                z = self._refresh_pending.pop()
                await self.async_refresh_zone(z)

        self._refresh_task = self.hass.async_create_background_task(
            _run(), f"rnetgate zone refresh {self.settings.name}"
        )

    # ------------------------------------------------------------ incoming

    @callback
    def _on_frame(self, frame: p.Frame) -> None:
        if not frame.valid:
            return
        cid = self.settings.controller_id - 1
        if frame.source and frame.source[0] != cid and frame.source[0] < 0x7D:
            return  # other controller on the same bus
        if self._booting:
            # any traffic from the controller: probe immediately
            if frame.mtype == p.MT_EVENT and frame.event_id == p.EV_ALIVE:
                self._boot_hint.set()
            elif frame.mtype == p.MT_SET_DATA and frame.source_path == [1, 1]:
                self._boot_hint.set()  # version announcement (CAS4.4)
        changed = False
        response = frame.zone_response()
        if response:
            _, zone, param = response
            changed = self._apply_response(zone, param, frame.data)
            for fut in self._waiters.pop((zone, param), []):
                if not fut.done():
                    fut.set_result(frame)
        elif frame.mtype == p.MT_EVENT:
            changed = self._apply_event(frame)
        elif frame.mtype == p.MT_STATUS:
            zone = frame.target[1] + 1 if frame.target else None
            self._schedule_zone_refresh(zone if zone in self.zones else None)
        if changed:
            self.touch()
            for zone, state in self.zones.items():
                if state.power and state.source and self._ready:
                    if self.source_allowed(zone, state.source):
                        self.preselected[zone] = state.source
                    else:
                        self._schedule_lock_check()
            self._notify()

    def _apply_response(self, zone: int, param: tuple[int, ...], data: bytes) -> bool:
        state = self.zones.get(zone)
        if state is None or not data:
            return False
        before = (
            state.power, state.source, state.volume, state.bass, state.treble,
            state.balance, state.loudness, state.turn_on_volume,
        )
        b = data[0]
        if param == p.P_ALL and len(data) >= 7:
            state.power = bool(data[0])
            state.source = data[1] + 1
            state.volume = data[2]
            state.bass = data[3] - 10
            state.treble = data[4] - 10
            state.loudness = bool(data[5])
            state.balance = data[6] - 10
        elif param == p.P_POWER:
            state.power = bool(b)
        elif param == p.P_VOLUME:
            state.volume = b
        elif param == p.P_SOURCE:
            state.source = b + 1
        elif param == p.P_BASS:
            state.bass = b - 10
        elif param == p.P_TREBLE:
            state.treble = b - 10
        elif param == p.P_BALANCE:
            state.balance = b - 10
        elif param == p.P_LOUDNESS:
            state.loudness = bool(b)
        elif param == p.P_TURN_ON_VOLUME:
            state.turn_on_volume = b
        after = (
            state.power, state.source, state.volume, state.bass, state.treble,
            state.balance, state.loudness, state.turn_on_volume,
        )
        self._check_mute(zone)
        return before != after

    def _apply_event(self, frame: p.Frame) -> bool:
        if frame.event_id == p.EV_POWER:
            zone = frame.event_data + 1
            state = self.zones.get(zone)
            if state is not None:
                new = frame.event_ts != 0
                if state.power != new:
                    state.power = new
                    self._check_mute(zone)
                    return True
        elif frame.event_id == p.EV_VOLUME:
            zone = frame.event_data + 1
            state = self.zones.get(zone)
            if state is not None and state.volume != frame.event_ts:
                state.volume = frame.event_ts
                self._check_mute(zone)
                return True
        elif frame.event_id == p.EV_SOURCE:
            zone = frame.target[1] + 1 if frame.target else None
            self._schedule_zone_refresh(zone if zone in self.zones else None)
        return False

    def _check_mute(self, zone: int) -> None:
        """End a mute when the zone is off or its volume was changed elsewhere."""
        if zone not in self.muted:
            return
        state = self.zones[zone]
        if state.power is False or (state.volume is not None and state.volume != 0):
            del self.muted[zone]

    def is_muted(self, zone: int) -> bool:
        """True while the zone is muted."""
        return zone in self.muted

    def restore_mute(self, zone: int, volume: int) -> None:
        """Restore a mute after a restart (unless the zone is known to be unmuted)."""
        state = self.zones[zone]
        if state.power is False or (state.volume is not None and state.volume != 0):
            return
        self.muted[zone] = max(0, min(p.VOLUME_MAX, volume))

    async def async_mute(self, zone: int, mute: bool) -> None:
        """Mute (volume 0, remembering the volume) or unmute (restore it).

        RNET only knows mute as a toggle key without readable status, so the
        integration mutes by volume and keeps the state itself.
        """
        self.touch()
        state = self.zones[zone]
        if mute:
            if zone in self.muted or not self._ready or not state.power:
                return
            self.muted[zone] = state.volume or 0
            await self._send_volume(zone, 0)
        else:
            volume = self.muted.pop(zone, None)
            if volume is None:
                return
            if self._ready and state.power:
                await self._send_volume(zone, volume)
            else:
                self._notify()

    # ------------------------------------------------------------ commands

    def _send(self, data: bytes) -> None:
        self._client.send(data)

    async def _confirm(self, zone: int, param: tuple[int, ...], delay: float = 0.5) -> None:
        await asyncio.sleep(delay)
        await self._request(zone, param)

    async def async_power_on(self, zone: int, source: int | None = None) -> None:
        """Switch a zone on; powers the relay and waits for boot if needed."""
        self.touch()
        if not self._ready:
            self._pending_on[zone] = source
            self._notify()
            if self.relay_state is False:
                await self._relay(True)
            return
        await self._power_on_now(zone, source)

    async def _power_on_now(self, zone: int, source: int | None) -> None:
        cid = self.settings.controller_id
        self._send(p.power(cid, zone, True))
        self.zones[zone].power = True
        self._notify()
        await asyncio.sleep(0.5)
        if source is not None:
            self._send(p.select_source(cid, zone, source))
        await asyncio.sleep(0.5)
        await self.async_refresh_zone(zone)

    async def async_power_up(self) -> None:
        """Switch the relay on (the controller boots, no zone is switched on)."""
        if self.relay_state is False:
            await self._relay(True)

    async def _run_pending(self) -> None:
        values = dict(self._pending_values)
        self._pending_values.clear()
        for (zone, param), value in values.items():
            await self.async_set_user_value(zone, param, value)
        pending = dict(self._pending_on)
        self._pending_on.clear()
        for zone, source in pending.items():
            await self._power_on_now(zone, source)
            await asyncio.sleep(ZONE_REFRESH_GAP)
        if pending:
            self._notify()

    async def async_power_off(self, zone: int) -> None:
        """Switch a zone off."""
        self.touch()
        self._pending_on.pop(zone, None)
        self.muted.pop(zone, None)
        if self._ready:
            self._send(p.power(self.settings.controller_id, zone, False))
            self.zones[zone].power = False
            self._notify()
            await self._confirm(zone, p.P_POWER)
        else:
            self._notify()

    async def async_select_source(self, zone: int, source: int) -> None:
        """Select a source on a running zone."""
        self.touch()
        if not self._ready:
            return
        self._send(p.select_source(self.settings.controller_id, zone, source))
        self.zones[zone].source = source
        self._notify()
        await self._confirm(zone, p.P_SOURCE)

    async def async_set_volume(self, zone: int, volume: int) -> None:
        """Set the volume (raw 0..50) of a running zone."""
        self.touch()
        if not self._ready:
            return
        self.muted.pop(zone, None)  # changing the volume ends a mute
        await self._send_volume(zone, volume)

    async def _send_volume(self, zone: int, volume: int) -> None:
        volume = max(0, min(p.VOLUME_MAX, volume))
        self._send(p.set_volume(self.settings.controller_id, zone, volume))
        self.zones[zone].volume = volume
        self._notify()
        await self._confirm(zone, p.P_VOLUME)

    async def async_set_user_value(self, zone: int, param: tuple[int, ...], value: int) -> None:
        """Set bass/treble/balance (-10..10), loudness (0/1) or turn-on volume (0..50).

        While the controller is not ready the value is stored and sent once it is.
        """
        if not self._ready:
            self._pending_values[(zone, param)] = value
            raw = value + 10 if param in (p.P_BASS, p.P_TREBLE, p.P_BALANCE) else value
            self._apply_response(zone, param, bytes([max(0, min(0x7F, raw))]))
            self._notify()
            return
        raw = value + 10 if param in (p.P_BASS, p.P_TREBLE, p.P_BALANCE) else value
        raw = max(0, min(0x7F, raw))
        self._send(
            p.build_set_data(self.settings.controller_id, zone, param, bytes([raw]))
        )
        self._apply_response(zone, param, bytes([raw]))
        self._notify()
        await self._confirm(zone, param)
