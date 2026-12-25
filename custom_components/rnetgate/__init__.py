"""RNETGate: Russound RNET controllers (MCA-C5, CAS4.4, CAV6.6, ...) via a serial gateway."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .controller import RNETController
from .settings import controller_settings, structural_options, zone_options

PLATFORMS: list[Platform] = [
    Platform.BUTTON,
    Platform.IMAGE,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class RNETGateData:
    """Runtime data of a config entry."""

    controller: RNETController
    options: dict[str, Any] = field(default_factory=dict)


type RNETGateConfigEntry = ConfigEntry[RNETGateData]


def _device_kwargs(info: Any) -> dict[str, Any]:
    """Keyword arguments for the device registry from a DeviceInfo.

    Newer Home Assistant versions make DeviceInfo a dataclass (unpacking it is
    deprecated, use as_dict()); older versions use a TypedDict.
    """
    if hasattr(info, "as_dict"):
        return info.as_dict()
    return dict(info)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services."""
    from .services import async_setup_services  # noqa: PLC0415

    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: RNETGateConfigEntry) -> bool:
    """Set up a controller from a config entry."""
    from .entity import controller_device, zone_device  # noqa: PLC0415 - avoid import cycle

    controller = RNETController(hass, controller_settings(entry))
    entry.runtime_data = RNETGateData(controller, structural_options(dict(entry.options)))
    # controller device first, then the zone devices linked to it
    registry = dr.async_get(hass)
    parent = registry.async_get_or_create(
        config_entry_id=entry.entry_id, **_device_kwargs(controller_device(entry))
    )
    for zone in controller.settings.zones:
        device = registry.async_get_or_create(
            config_entry_id=entry.entry_id, **_device_kwargs(zone_device(entry, zone))
        )
        if device.via_device_id != parent.id:
            registry.async_update_device(device.id, via_device_id=parent.id)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await controller.async_start()
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: RNETGateConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.controller.async_stop()
    return unloaded


async def _async_update_listener(hass: HomeAssistant, entry: RNETGateConfigEntry) -> None:
    """Reload after options changed; changed zone defaults alone need no reload."""
    new = structural_options(dict(entry.options))
    if new == entry.runtime_data.options:
        controller = entry.runtime_data.controller
        for zone in controller.settings.zones:
            controller.settings.zone_options[zone] = zone_options(entry, zone)
        return
    await hass.config_entries.async_reload(entry.entry_id)
