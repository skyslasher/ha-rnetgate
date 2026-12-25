"""Loudness per zone and transport controls per controller."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_ON, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import RNETGateConfigEntry
from . import protocol as p
from .entity import RNETGateEntity, RNETGateZoneEntity, controller_device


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
    entities.append(TransportControlsSwitch(entry))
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
