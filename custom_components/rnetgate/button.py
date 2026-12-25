"""Buttons to load or store the zone defaults."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RNETGateConfigEntry
from .defaults import async_save_defaults
from .entity import RNETGateEntity, controller_device


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RNETGateConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the buttons."""
    async_add_entities([ApplyDefaultsButton(entry), SaveDefaultsButton(entry)])


class _Button(RNETGateEntity, ButtonEntity):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry: RNETGateConfigEntry, key: str) -> None:
        super().__init__(entry)
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = controller_device(entry)

    async def async_added_to_hass(self) -> None:
        """Buttons have no state to follow."""


class ApplyDefaultsButton(_Button):
    """Load the defaults of all zones (tone, turn-on volume, default source)."""

    _attr_icon = "mdi:restore"

    def __init__(self, entry: RNETGateConfigEntry) -> None:
        """Initialize the button."""
        super().__init__(entry, "apply_defaults")

    async def async_press(self) -> None:
        """Apply the defaults."""
        await self._controller.async_apply_defaults()


class SaveDefaultsButton(_Button):
    """Store the current tone values and turn-on volumes as defaults."""

    _attr_icon = "mdi:content-save"

    def __init__(self, entry: RNETGateConfigEntry) -> None:
        """Initialize the button."""
        super().__init__(entry, "save_defaults")

    async def async_press(self) -> None:
        """Save the current values."""
        async_save_defaults(self.hass, self._entry)
