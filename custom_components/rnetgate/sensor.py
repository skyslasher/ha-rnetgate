"""Controller status sensor."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
)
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
    async_add_entities([ControllerStatusSensor(entry), LastActivitySensor(entry)])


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


class LastActivitySensor(RNETGateEntity, RestoreSensor):
    """Time of the last operation: any zone change, command or running stream.

    Meant for an automatic power-off automation; the attribute ``streaming``
    is true while a metadata source (e.g. AirPlay) of this controller plays.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "last_activity"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:gesture-tap"

    def __init__(self, entry: RNETGateConfigEntry) -> None:
        """Initialize the sensor."""
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_last_activity"
        self._attr_device_info = controller_device(entry)

    async def async_added_to_hass(self) -> None:
        """Restore the last value."""
        await super().async_added_to_hass()
        if self._controller.last_activity is None and (
            last := await self.async_get_last_sensor_data()
        ) is not None and isinstance(last.native_value, datetime):
            self._controller.last_activity = last.native_value

    @property
    def native_value(self) -> datetime | None:
        """Last activity."""
        return self._controller.last_activity

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Streaming flag."""
        return {"streaming": self._controller.streaming}
