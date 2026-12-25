"""Config and options flow for RNETGate."""

from __future__ import annotations

import asyncio
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import selector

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
    DEFAULT_PORT,
    DOMAIN,
    LANGUAGES,
    MAX_SOURCES,
    MAX_ZONES,
    MODEL_DEFAULTS,
    MODEL_NAMES,
    name_key,
)
from .settings import model_defaults, option, source_options, zone_options

CONF_ZONE = "zone"
CONF_SOURCE = "source"


def _int_box(minimum: int, maximum: int, step: float = 1, unit: str | None = None):
    config = selector.NumberSelectorConfig(
        min=minimum, max=maximum, step=step, mode=selector.NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


async def _can_connect(host: str, port: int) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=5)
    except (OSError, TimeoutError):
        return False
    writer.close()
    return True


class RNETGateConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up one Russound controller."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._data: dict[str, Any] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Connection and model."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input[CONF_PORT] = int(user_input[CONF_PORT])
            user_input[CONF_CONTROLLER_ID] = int(user_input[CONF_CONTROLLER_ID])
            await self.async_set_unique_id(
                f"{user_input[CONF_HOST]}:{user_input[CONF_PORT]}:{user_input[CONF_CONTROLLER_ID]}"
            )
            self._abort_if_unique_id_configured()
            if await _can_connect(user_input[CONF_HOST], user_input[CONF_PORT]):
                self._data = user_input
                return await self.async_step_layout()
            errors["base"] = "cannot_connect"

        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default="Russound"): str,
                vol.Required(CONF_HOST, default="127.0.0.1"): str,
                vol.Required(CONF_PORT, default=DEFAULT_PORT): _int_box(1, 65535),
                vol.Required(CONF_MODEL, default="mca_c5"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(MODEL_DEFAULTS),
                        translation_key=CONF_MODEL,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(CONF_CONTROLLER_ID, default=1): _int_box(1, 6),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
        )

    async def async_step_layout(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Number of zones and sources, optional relay."""
        zones, sources, *_ = model_defaults(self._data[CONF_MODEL])
        if user_input is not None:
            data = {
                **self._data,
                CONF_ZONE_COUNT: int(user_input[CONF_ZONE_COUNT]),
                CONF_SOURCE_COUNT: int(user_input[CONF_SOURCE_COUNT]),
            }
            options: dict[str, Any] = {}
            if relay := user_input.get(CONF_RELAY_ENTITY):
                options[CONF_RELAY_ENTITY] = relay
            return self.async_create_entry(
                title=data[CONF_NAME], data=data, options=options
            )
        schema = vol.Schema(
            {
                vol.Required(CONF_ZONE_COUNT, default=zones): _int_box(1, MAX_ZONES),
                vol.Required(CONF_SOURCE_COUNT, default=sources): _int_box(1, MAX_SOURCES),
                vol.Optional(CONF_RELAY_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=["switch", "input_boolean"])
                ),
            }
        )
        return self.async_show_form(
            step_id="layout",
            data_schema=schema,
            description_placeholders={"model": MODEL_NAMES[self._data[CONF_MODEL]]},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> RNETGateOptionsFlow:
        """Return the options flow."""
        return RNETGateOptionsFlow()


class RNETGateOptionsFlow(OptionsFlow):
    """Relay, boot timing, language, zones and sources."""

    def __init__(self) -> None:
        """Initialize the flow."""
        self._options: dict[str, Any] | None = None
        self._zone = 1
        self._source = 1

    @property
    def _opts(self) -> dict[str, Any]:
        if self._options is None:
            self._options = {
                **self.config_entry.options,
                CONF_ZONES: dict(self.config_entry.options.get(CONF_ZONES, {})),
                CONF_SOURCES: dict(self.config_entry.options.get(CONF_SOURCES, {})),
            }
        return self._options

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["general", "zone_select", "source_select", "save"],
        )

    async def async_step_save(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Store all changes."""
        return self.async_create_entry(data=self._opts)

    # ------------------------------------------------------------ general

    async def async_step_general(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Relay, language and boot timing."""
        entry = self.config_entry
        if user_input is not None:
            opts = self._opts
            for key in (CONF_RELAY_ENTITY, CONF_LANGUAGE_ENTITY):
                if user_input.get(key):
                    opts[key] = user_input[key]
                else:
                    opts.pop(key, None)
            opts[CONF_DEFAULT_LANGUAGE] = user_input[CONF_DEFAULT_LANGUAGE]
            for key in (CONF_POLL_START, CONF_POLL_INTERVAL, CONF_BOOT_TIMEOUT):
                opts[key] = float(user_input[key])
            opts[CONF_BOOT_RETRIES] = int(user_input[CONF_BOOT_RETRIES])
            return await self.async_step_init()

        current = {**{k: option(entry, k) for k in (
            CONF_DEFAULT_LANGUAGE, CONF_POLL_START, CONF_POLL_INTERVAL,
            CONF_BOOT_TIMEOUT, CONF_BOOT_RETRIES)}, **self._opts}
        schema = vol.Schema(
            {
                vol.Optional(CONF_RELAY_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=["switch", "input_boolean"])
                ),
                vol.Optional(CONF_LANGUAGE_ENTITY): selector.EntitySelector(),
                vol.Required(CONF_DEFAULT_LANGUAGE): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(LANGUAGES),
                        translation_key=CONF_DEFAULT_LANGUAGE,
                    )
                ),
                vol.Required(CONF_POLL_START): _int_box(0, 300, 1, "s"),
                vol.Required(CONF_POLL_INTERVAL): _int_box(1, 60, 1, "s"),
                vol.Required(CONF_BOOT_TIMEOUT): _int_box(5, 600, 1, "s"),
                vol.Required(CONF_BOOT_RETRIES): _int_box(0, 10),
            }
        )
        return self.async_show_form(
            step_id="general",
            data_schema=self.add_suggested_values_to_schema(schema, current),
        )

    # ------------------------------------------------------------ zones

    async def async_step_zone_select(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose a zone to edit."""
        if user_input is not None:
            self._zone = int(user_input[CONF_ZONE])
            return await self.async_step_zone()
        count = self.config_entry.data[CONF_ZONE_COUNT]
        schema = vol.Schema(
            {
                vol.Required(CONF_ZONE, default="1"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(
                                value=str(z), label=f"{z}: {self._zone_label(z)}"
                            )
                            for z in range(1, count + 1)
                        ]
                    )
                )
            }
        )
        return self.async_show_form(step_id="zone_select", data_schema=schema)

    def _zone_label(self, zone: int) -> str:
        opts = {**zone_options(self.config_entry, zone), **self._opts[CONF_ZONES].get(str(zone), {})}
        lang = self._opts.get(CONF_DEFAULT_LANGUAGE) or option(self.config_entry, CONF_DEFAULT_LANGUAGE)
        return opts[name_key(lang)]

    async def async_step_zone(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Names and enable flag of a zone."""
        if user_input is not None:
            self._opts[CONF_ZONES][str(self._zone)] = {
                CONF_ENABLED: bool(user_input[CONF_ENABLED]),
                **{name_key(lang): user_input[name_key(lang)].strip() for lang in LANGUAGES},
            }
            return await self.async_step_init()
        current = {
            **zone_options(self.config_entry, self._zone),
            **self._opts[CONF_ZONES].get(str(self._zone), {}),
        }
        schema = vol.Schema(
            {
                vol.Required(CONF_ENABLED): selector.BooleanSelector(),
                **{vol.Required(name_key(lang)): selector.TextSelector() for lang in LANGUAGES},
            }
        )
        return self.async_show_form(
            step_id="zone",
            data_schema=self.add_suggested_values_to_schema(schema, current),
            description_placeholders={"zone": str(self._zone)},
        )

    # ------------------------------------------------------------ sources

    async def async_step_source_select(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose a source to edit."""
        if user_input is not None:
            self._source = int(user_input[CONF_SOURCE])
            return await self.async_step_source()
        count = self.config_entry.data[CONF_SOURCE_COUNT]
        lang = self._opts.get(CONF_DEFAULT_LANGUAGE) or option(self.config_entry, CONF_DEFAULT_LANGUAGE)

        def label(s: int) -> str:
            opts = {**source_options(self.config_entry, s), **self._opts[CONF_SOURCES].get(str(s), {})}
            return f"{s}: {opts[name_key(lang)]}"

        schema = vol.Schema(
            {
                vol.Required(CONF_SOURCE, default="1"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value=str(s), label=label(s))
                            for s in range(1, count + 1)
                        ]
                    )
                )
            }
        )
        return self.async_show_form(step_id="source_select", data_schema=schema)

    async def async_step_source(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Names, visibility, picture and metadata entity of a source."""
        if user_input is not None:
            self._opts[CONF_SOURCES][str(self._source)] = {
                CONF_HIDDEN: bool(user_input[CONF_HIDDEN]),
                CONF_PICTURE: (user_input.get(CONF_PICTURE) or "").strip(),
                CONF_METADATA_ENTITY: user_input.get(CONF_METADATA_ENTITY) or "",
                **{name_key(lang): user_input[name_key(lang)].strip() for lang in LANGUAGES},
            }
            return await self.async_step_init()
        current = {
            **source_options(self.config_entry, self._source),
            **self._opts[CONF_SOURCES].get(str(self._source), {}),
        }
        if not current.get(CONF_METADATA_ENTITY):
            current.pop(CONF_METADATA_ENTITY, None)
        schema = vol.Schema(
            {
                **{vol.Required(name_key(lang)): selector.TextSelector() for lang in LANGUAGES},
                vol.Required(CONF_HIDDEN): selector.BooleanSelector(),
                vol.Optional(CONF_PICTURE): selector.TextSelector(),
                vol.Optional(CONF_METADATA_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="media_player")
                ),
            }
        )
        return self.async_show_form(
            step_id="source",
            data_schema=self.add_suggested_values_to_schema(schema, current),
            description_placeholders={"source": str(self._source)},
        )
