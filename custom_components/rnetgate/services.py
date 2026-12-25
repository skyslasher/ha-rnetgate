"""Services of RNETGate."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_POWER_ON,
    DOMAIN,
    SERVICE_APPLY_DEFAULTS,
    SERVICE_SAVE_DEFAULTS,
)
from .defaults import async_save_defaults

SCHEMA_APPLY = vol.Schema(
    {
        vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Optional(ATTR_POWER_ON, default=False): cv.boolean,
    }
)
SCHEMA_SAVE = vol.Schema({vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string})


def _entry(hass: HomeAssistant, call: ServiceCall):
    entry = hass.config_entries.async_get_entry(call.data[ATTR_CONFIG_ENTRY_ID])
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="entry_not_loaded"
        )
    return entry


def async_setup_services(hass: HomeAssistant) -> None:
    """Register the services."""

    async def apply_defaults(call: ServiceCall) -> None:
        entry = _entry(hass, call)
        await entry.runtime_data.controller.async_apply_defaults(call.data[ATTR_POWER_ON])

    async def save_defaults(call: ServiceCall) -> None:
        async_save_defaults(hass, _entry(hass, call))

    hass.services.async_register(DOMAIN, SERVICE_APPLY_DEFAULTS, apply_defaults, SCHEMA_APPLY)
    hass.services.async_register(DOMAIN, SERVICE_SAVE_DEFAULTS, save_defaults, SCHEMA_SAVE)
