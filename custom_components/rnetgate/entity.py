"""Base entities for RNETGate."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from . import RNETGateConfigEntry
from .const import (
    CONF_MODEL,
    DOMAIN,
    MODEL_NAMES,
    MODEL_OTHER,
    name_key,
)
from .controller import RNETController, ZoneState
from .settings import zone_options


def controller_device(entry: RNETGateConfigEntry) -> DeviceInfo:
    """Device of the controller."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer="Russound",
        model=MODEL_NAMES.get(entry.data.get(CONF_MODEL, MODEL_OTHER)),
    )


def zone_device(entry: RNETGateConfigEntry, zone: int) -> DeviceInfo:
    """Device of a zone (English name, so entity ids are English).

    The link to the controller device is set in async_setup_entry with
    via_device_id (the via_device parameter of DeviceInfo is deprecated).
    """
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry.entry_id}_zone_{zone}")},
        name=f"{entry.title} {zone_options(entry, zone)[name_key('en')]}",
        manufacturer="Russound",
        model=f"{MODEL_NAMES.get(entry.data.get(CONF_MODEL, MODEL_OTHER))} zone {zone}",
    )


class RNETGateEntity(Entity):
    """Entity bound to a controller; updates on every controller change."""

    _attr_should_poll = False

    def __init__(self, entry: RNETGateConfigEntry) -> None:
        """Initialize the entity."""
        self._entry = entry
        self._controller: RNETController = entry.runtime_data.controller

    async def async_added_to_hass(self) -> None:
        """Register for controller updates."""
        self.async_on_remove(self._controller.add_listener(self.async_write_ha_state))


class RNETGateZoneEntity(RNETGateEntity):
    """Entity of a zone (number/switch). Changes made while the controller is off are sent once it is ready."""

    _attr_has_entity_name = True

    def __init__(self, entry: RNETGateConfigEntry, zone: int, key: str) -> None:
        """Initialize the entity."""
        super().__init__(entry)
        self._zone = zone
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_zone_{zone}_{key}"
        self._attr_device_info = zone_device(entry, zone)

    @property
    def zone_state(self) -> ZoneState:
        """Raw zone state."""
        return self._controller.zones[self._zone]
