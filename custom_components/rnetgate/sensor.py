"""Controller status sensor."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RNETGateConfigEntry
from .const import STATUSES
from .entity import RNETGateEntity, controller_device

ICONS = {
    "off": "mdi:power-plug-off",
    "booting": "mdi:timer-sand",
    "standby": "mdi:power-sleep",
    "on": "mdi:speaker-multiple",
    "boot_error": "mdi:alert-circle",
    "disconnected": "mdi:lan-disconnect",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RNETGateConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the status sensor."""
    async_add_entities([ControllerStatusSensor(entry)])


class ControllerStatusSensor(RNETGateEntity, SensorEntity):
    """Off / booting / standby / on / boot error / disconnected."""

    _attr_has_entity_name = True
    _attr_translation_key = "status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUSES

    def __init__(self, entry: RNETGateConfigEntry) -> None:
        """Initialize the sensor."""
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_status"
        self._attr_device_info = controller_device(entry)

    @property
    def native_value(self) -> str:
        """Current status."""
        return self._controller.status

    @property
    def icon(self) -> str:
        """Icon by status."""
        return ICONS.get(self._controller.status, "mdi:speaker")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Diagnostic attributes."""
        c = self._controller
        return {
            "relay_entity": c.settings.relay_entity,
            "dropped_frames": c.parser_errors,
        }
