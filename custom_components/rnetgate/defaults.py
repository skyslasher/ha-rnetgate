"""Storing the current zone values as defaults."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

from .const import CONF_ZONES


@callback
def async_save_defaults(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Write the current tone values and turn-on volumes of all zones to the options.

    Only defaults change, so the entry is not reloaded (see the update listener).
    """
    controller = entry.runtime_data.controller
    zones = {k: dict(v) for k, v in entry.options.get(CONF_ZONES, {}).items()}
    for zone in controller.settings.zones:
        values = controller.current_values(zone)
        if not values:
            continue
        zones.setdefault(str(zone), {}).update(values)
        controller.settings.zone_options.setdefault(zone, {}).update(values)
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_ZONES: zones})
