"""Helpers to read the configuration of a config entry."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import HomeAssistant

from .const import (
    CONF_BOOT_RETRIES,
    CONF_BOOT_TIMEOUT,
    CONF_CONTROLLER_ID,
    CONF_DEFAULT_LANGUAGE,
    CONF_ENABLED,
    CONF_HIDDEN,
    CONF_LANGUAGE_ENTITY,
    CONF_METADATA_ENTITY,
    CONF_MODEL,
    CONF_PICTURE,
    CONF_POLL_INTERVAL,
    CONF_POLL_START,
    CONF_RELAY_ENTITY,
    CONF_SOURCE_COUNT,
    CONF_SOURCES,
    CONF_ZONE_COUNT,
    CONF_ZONES,
    DEFAULT_BOOT_RETRIES,
    DEFAULT_LANGUAGE,
    LANGUAGES,
    MODEL_DEFAULTS,
    MODEL_OTHER,
    name_key,
)
from .controller import ControllerSettings

DEFAULT_ZONE_NAMES = {"de": "Zone {n}", "en": "Zone {n}", "it": "Zona {n}"}
DEFAULT_SOURCE_NAMES = {"de": "Quelle {n}", "en": "Source {n}", "it": "Sorgente {n}"}


def model_defaults(model: str) -> tuple[int, int, int, int, int]:
    """Return (zones, sources, poll_start, poll_interval, boot_timeout)."""
    return MODEL_DEFAULTS.get(model, MODEL_DEFAULTS[MODEL_OTHER])


def option(entry: ConfigEntry, key: str, default: Any = None) -> Any:
    """Read an option with fallback to the model default."""
    if key in entry.options:
        return entry.options[key]
    _, _, start, interval, timeout = model_defaults(entry.data.get(CONF_MODEL, MODEL_OTHER))
    return {
        CONF_POLL_START: start,
        CONF_POLL_INTERVAL: interval,
        CONF_BOOT_TIMEOUT: timeout,
        CONF_BOOT_RETRIES: DEFAULT_BOOT_RETRIES,
        CONF_DEFAULT_LANGUAGE: DEFAULT_LANGUAGE,
    }.get(key, default)


def zone_options(entry: ConfigEntry, zone: int) -> dict[str, Any]:
    """Options of a zone with defaults."""
    opts = dict(entry.options.get(CONF_ZONES, {}).get(str(zone), {}))
    opts.setdefault(CONF_ENABLED, True)
    for lang in LANGUAGES:
        opts.setdefault(name_key(lang), DEFAULT_ZONE_NAMES[lang].format(n=zone))
    return opts


def source_options(entry: ConfigEntry, source: int) -> dict[str, Any]:
    """Options of a source with defaults."""
    opts = dict(entry.options.get(CONF_SOURCES, {}).get(str(source), {}))
    opts.setdefault(CONF_HIDDEN, False)
    opts.setdefault(CONF_PICTURE, "")
    opts.setdefault(CONF_METADATA_ENTITY, "")
    for lang in LANGUAGES:
        opts.setdefault(name_key(lang), DEFAULT_SOURCE_NAMES[lang].format(n=source))
    return opts


def enabled_zones(entry: ConfigEntry) -> list[int]:
    """Zones that get entities."""
    count = entry.data[CONF_ZONE_COUNT]
    return [z for z in range(1, count + 1) if zone_options(entry, z)[CONF_ENABLED]]


def controller_settings(entry: ConfigEntry) -> ControllerSettings:
    """Build the controller settings from a config entry."""
    zones = enabled_zones(entry) or [1]
    return ControllerSettings(
        name=entry.data[CONF_NAME],
        host=entry.data[CONF_HOST],
        port=entry.data[CONF_PORT],
        controller_id=entry.data[CONF_CONTROLLER_ID],
        model=entry.data.get(CONF_MODEL, MODEL_OTHER),
        zones=zones,
        source_count=entry.data[CONF_SOURCE_COUNT],
        relay_entity=entry.options.get(CONF_RELAY_ENTITY) or None,
        poll_start=float(option(entry, CONF_POLL_START)),
        poll_interval=float(option(entry, CONF_POLL_INTERVAL)),
        boot_timeout=float(option(entry, CONF_BOOT_TIMEOUT)),
        boot_retries=int(option(entry, CONF_BOOT_RETRIES)),
    )


def current_language(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Language from the language entity (de/en/it) or the default."""
    default = option(entry, CONF_DEFAULT_LANGUAGE) or DEFAULT_LANGUAGE
    entity_id = entry.options.get(CONF_LANGUAGE_ENTITY)
    if entity_id and (state := hass.states.get(entity_id)):
        lang = state.state.strip().lower()[:2]
        if lang in LANGUAGES:
            return lang
    return default
