"""Config and options flow."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.rnetgate.const import DOMAIN

from .fake_controller import FakeController


async def test_user_flow_and_options(hass: HomeAssistant, socket_enabled) -> None:
    """Create an entry, then rename a zone and hide a source."""
    fake = FakeController()
    await fake.start()
    try:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"name": "Torre", "host": "127.0.0.1", "port": fake.port, "model": "cas44", "controller_id": 1},
        )
        assert result["step_id"] == "layout"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"zone_count": 4, "source_count": 4}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        entry = result["result"]
        assert entry.data["zone_count"] == 4
        await hass.async_block_till_done()

        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] is FlowResultType.MENU
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "zone_select"})
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"zone": "2"})
        assert result["step_id"] == "zone"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"enabled": True, "name_de": "Bad", "name_en": "Bathroom", "name_it": "Bagno"}
        )
        assert result["type"] is FlowResultType.MENU
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "source_select"})
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"source": "4"})
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {"name_de": "Musik-Eingang", "name_en": "Music In", "name_it": "Ingresso musica", "hidden": True},
        )
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "save"})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert entry.options["zones"]["2"]["name_it"] == "Bagno"
        assert entry.options["sources"]["4"]["hidden"] is True
        await hass.async_block_till_done()
        await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await fake.stop()


async def test_reconfigure_adds_zone_and_keeps_options(hass: HomeAssistant, socket_enabled) -> None:
    """Zone count can be raised later; names and options stay."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    fake = FakeController()
    await fake.start()
    try:
        entry = MockConfigEntry(
            domain=DOMAIN, title="Residenza", unique_id=f"127.0.0.1:{fake.port}:1",
            data={"name": "Residenza", "host": "127.0.0.1", "port": fake.port, "controller_id": 1,
                  "model": "mca_c5", "zone_count": 7, "source_count": 8},
            options={"zones": {"1": {"enabled": True, "name_de": "Zimmer 1", "name_en": "Room 1", "name_it": "Camera 1"}}},
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        result = await entry.start_reconfigure_flow(hass)
        assert result["step_id"] == "reconfigure"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"host": "127.0.0.1", "port": fake.port, "zone_count": 8, "source_count": 8},
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()
        assert entry.data["zone_count"] == 8
        assert entry.options["zones"]["1"]["name_en"] == "Room 1"
        assert 8 in entry.runtime_data.controller.settings.zones
        assert hass.states.get("media_player.residenza_zone_8") is not None
        await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await fake.stop()


async def test_zone_devices_linked_to_controller(hass: HomeAssistant, socket_enabled) -> None:
    """Zone devices hang below the controller device (via_device_id)."""
    from homeassistant.helpers import device_registry as dr
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    fake = FakeController()
    await fake.start()
    try:
        entry = MockConfigEntry(
            domain=DOMAIN, title="Torre",
            data={"name": "Torre", "host": "127.0.0.1", "port": fake.port, "controller_id": 1,
                  "model": "cas44", "zone_count": 2, "source_count": 4},
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        registry = dr.async_get(hass)
        parent = registry.async_get_device(identifiers={(DOMAIN, entry.entry_id)})
        zone = registry.async_get_device(identifiers={(DOMAIN, f"{entry.entry_id}_zone_1")})
        assert parent is not None and zone is not None
        assert zone.via_device_id == parent.id
        await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await fake.stop()
