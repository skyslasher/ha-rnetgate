"""Loudness per zone and transport controls per controller."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_ON, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from . import RNETGateConfigEntry
from . import protocol as p
from .const import (
    CONF_LOCK_ZONES,
    CONF_MIN_UNLOCK,
    CONF_RELOCK_TIME,
    name_key,
)
from .entity import RNETGateEntity, RNETGateZoneEntity, controller_device
from .settings import source_options


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RNETGateConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switches."""
    controller = entry.runtime_data.controller
    entities: list[SwitchEntity] = [
        LoudnessSwitch(entry, zone) for zone in controller.settings.zones
    ]
    entities += [MuteSwitch(entry, zone) for zone in controller.settings.zones]
    entities.append(TransportControlsSwitch(entry))
    entities += [SourceLockSwitch(entry, source) for source in controller.locks]
    async_add_entities(entities)


class LoudnessSwitch(RNETGateZoneEntity, SwitchEntity):
    """Loudness of a zone."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:equalizer"

    def __init__(self, entry: RNETGateConfigEntry, zone: int) -> None:
        """Initialize the switch."""
        super().__init__(entry, zone, "loudness")

    @property
    def is_on(self) -> bool | None:
        """Loudness state."""
        return self.zone_state.loudness

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable loudness."""
        await self._controller.async_set_user_value(self._zone, p.P_LOUDNESS, 1)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable loudness."""
        await self._controller.async_set_user_value(self._zone, p.P_LOUDNESS, 0)


class MuteSwitch(RNETGateZoneEntity, SwitchEntity):
    """Mute of a zone (volume 0, previous volume restored on unmute)."""

    _attr_icon = "mdi:volume-off"

    def __init__(self, entry: RNETGateConfigEntry, zone: int) -> None:
        """Initialize the switch."""
        super().__init__(entry, zone, "mute")

    @property
    def is_on(self) -> bool:
        """Muted."""
        return bool(self.zone_state.power) and self._controller.is_muted(self._zone)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Mute."""
        await self._controller.async_mute(self._zone, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Unmute."""
        await self._controller.async_mute(self._zone, False)


class TransportControlsSwitch(RNETGateEntity, SwitchEntity, RestoreEntity):
    """Enables play/pause/next/previous on the zone media players.

    The transport commands are forwarded to the metadata media player of the
    active source (e.g. an AirPlay receiver). Typically switched by an
    automation, e.g. on for the owner's stay and off for guests.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "transport_controls"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:play-pause"

    def __init__(self, entry: RNETGateConfigEntry) -> None:
        """Initialize the switch."""
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_transport_controls"
        self._attr_device_info = controller_device(entry)
        self._attr_is_on = False

    async def async_added_to_hass(self) -> None:
        """Restore the last state."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            self._attr_is_on = last.state == STATE_ON
        self._controller.transport_controls = bool(self._attr_is_on)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Allow transport controls."""
        self._attr_is_on = True
        self._controller.transport_controls = True
        self._controller.notify_listeners()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disallow transport controls."""
        self._attr_is_on = False
        self._controller.transport_controls = False
        self._controller.notify_listeners()


class SourceLockSwitch(RNETGateEntity, SwitchEntity, RestoreEntity):
    """Lock a source to the zones selected in the options.

    While on, only the allowed zones can select the source; zones that play
    it otherwise are switched to their default (or first allowed) source.
    Optionally the lock switches itself on again at a time of day, but not
    before a minimum unlocked duration.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "source_lock"
    _attr_icon = "mdi:lock"

    def __init__(self, entry: RNETGateConfigEntry, source: int) -> None:
        """Initialize the switch."""
        super().__init__(entry)
        self._source = source
        opts = source_options(entry, source)
        self._attr_translation_placeholders = {"source": opts[name_key("en")]}
        self._attr_unique_id = f"{entry.entry_id}_source_{source}_lock"
        self._attr_device_info = controller_device(entry)
        self._relock_time = opts.get(CONF_RELOCK_TIME) or ""
        self._min_unlock = float(opts.get(CONF_MIN_UNLOCK) or 0)
        self._relock_at: datetime | None = None
        self._unsub_relock: Callable[[], None] | None = None

    @property
    def is_on(self) -> bool:
        """Locked."""
        return bool(self._controller.locks.get(self._source, True))

    @property
    def icon(self) -> str:
        """Lock icon."""
        return "mdi:lock" if self.is_on else "mdi:lock-open-variant"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Allowed zones and the scheduled re-lock."""
        allowed = source_options(self._entry, self._source).get(CONF_LOCK_ZONES, [])
        return {
            "source_id": self._source,
            "allowed_zones": [int(z) for z in allowed],
            "relock_at": self._relock_at.isoformat() if self._relock_at else None,
        }

    async def async_added_to_hass(self) -> None:
        """Restore the lock state and a pending re-lock."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None and last.state == "off":
            self._controller.locks[self._source] = False
            if (at := last.attributes.get("relock_at")) and (when := dt_util.parse_datetime(at)):
                if when <= dt_util.utcnow():
                    self._controller.set_lock(self._source, True)
                else:
                    self._schedule_relock(when)
        self.async_on_remove(self._cancel_relock)

    def _cancel_relock(self) -> None:
        if self._unsub_relock:
            self._unsub_relock()
            self._unsub_relock = None
        self._relock_at = None

    def _schedule_relock(self, when: datetime) -> None:
        self._cancel_relock()
        self._relock_at = when

        @callback
        def _relock(_now: datetime) -> None:
            self._unsub_relock = None
            self._relock_at = None
            self._controller.set_lock(self._source, True)

        self._unsub_relock = async_track_point_in_utc_time(self.hass, _relock, when)

    def _next_relock(self) -> datetime | None:
        if not self._relock_time:
            return None
        parsed = dt_util.parse_time(self._relock_time)
        if parsed is None:
            return None
        earliest = dt_util.now() + timedelta(minutes=self._min_unlock)
        when = earliest.replace(
            hour=parsed.hour, minute=parsed.minute, second=parsed.second, microsecond=0
        )
        if when < earliest:
            when += timedelta(days=1)
        return dt_util.as_utc(when)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Lock the source."""
        self._cancel_relock()
        self._controller.set_lock(self._source, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Release the source for all zones (until the re-lock time, if set)."""
        if when := self._next_relock():
            self._schedule_relock(when)
        self._controller.set_lock(self._source, False)
