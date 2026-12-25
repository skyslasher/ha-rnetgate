"""Tone and turn-on volume settings per zone."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RNETGateConfigEntry
from . import protocol as p
from .entity import RNETGateZoneEntity


@dataclass(frozen=True)
class ZoneNumber:
    """Description of a zone number."""

    key: str
    param: tuple[int, ...]
    attr: str
    min_value: float
    max_value: float
    step: float
    scale: float = 1  # entity value = raw * scale
    unit: str | None = None
    icon: str | None = None


NUMBERS = (
    ZoneNumber("bass", p.P_BASS, "bass", -10, 10, 1, icon="mdi:speaker"),
    ZoneNumber("treble", p.P_TREBLE, "treble", -10, 10, 1, icon="mdi:sine-wave"),
    ZoneNumber("balance", p.P_BALANCE, "balance", -10, 10, 1, icon="mdi:scale-balance"),
    ZoneNumber(
        "turn_on_volume", p.P_TURN_ON_VOLUME, "turn_on_volume", 0, 100, 2,
        scale=2, unit=PERCENTAGE, icon="mdi:volume-medium",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RNETGateConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the numbers."""
    async_add_entities(
        ZoneNumberEntity(entry, zone, desc)
        for zone in entry.runtime_data.controller.settings.zones
        for desc in NUMBERS
    )


class ZoneNumberEntity(RNETGateZoneEntity, NumberEntity):
    """A tone setting of a zone."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.SLIDER

    def __init__(self, entry: RNETGateConfigEntry, zone: int, desc: ZoneNumber) -> None:
        """Initialize the number."""
        super().__init__(entry, zone, desc.key)
        self._desc = desc
        self._attr_native_min_value = desc.min_value
        self._attr_native_max_value = desc.max_value
        self._attr_native_step = desc.step
        self._attr_native_unit_of_measurement = desc.unit
        self._attr_icon = desc.icon

    @property
    def native_value(self) -> float | None:
        """Current value."""
        raw = getattr(self.zone_state, self._desc.attr)
        return None if raw is None else raw * self._desc.scale

    async def async_set_native_value(self, value: float) -> None:
        """Set the value."""
        raw = round(value / self._desc.scale)
        await self._controller.async_set_user_value(self._zone, self._desc.param, raw)
