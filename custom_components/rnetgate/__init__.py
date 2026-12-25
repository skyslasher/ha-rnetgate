"""RNETGate: Russound RNET controllers (MCA-C5, CAS4.4, CAV6.6, ...) via a serial gateway."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .controller import RNETController
from .settings import controller_settings

PLATFORMS: list[Platform] = [
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]


@dataclass
class RNETGateData:
    """Runtime data of a config entry."""

    controller: RNETController


type RNETGateConfigEntry = ConfigEntry[RNETGateData]


async def async_setup_entry(hass: HomeAssistant, entry: RNETGateConfigEntry) -> bool:
    """Set up a controller from a config entry."""
    controller = RNETController(hass, controller_settings(entry))
    entry.runtime_data = RNETGateData(controller)
    # controller device first: zone devices refer to it via via_device
    from .entity import controller_device  # noqa: PLC0415 - avoid import cycle

    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, **controller_device(entry)
    )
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
    """Reload after options changed."""
    await hass.config_entries.async_reload(entry.entry_id)
