"""End-to-end tests against a simulated controller."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.rnetgate.const import (
    CONF_BOOT_TIMEOUT,
    CONF_CONTROLLER_ID,
    CONF_LANGUAGE_ENTITY,
    CONF_MODEL,
    CONF_POLL_INTERVAL,
    CONF_POLL_START,
    CONF_RELAY_ENTITY,
    CONF_SOURCE_COUNT,
    CONF_SOURCES,
    CONF_ZONE_COUNT,
    CONF_ZONES,
    DOMAIN,
)

from .fake_controller import FakeController

ZONE1 = "media_player.residenza_room_1"


async def _wait(cond, timeout: float = 5.0) -> None:
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("condition not met")
        await asyncio.sleep(0.05)


@pytest.fixture
async def fake(socket_enabled):
    controller = FakeController()
    await controller.start()
    yield controller
    await controller.stop()


async def _setup(hass: HomeAssistant, fake: FakeController, relay: bool) -> MockConfigEntry:
    options = {
        CONF_POLL_START: 0.2,
        CONF_POLL_INTERVAL: 0.2,
        CONF_BOOT_TIMEOUT: 3,
        CONF_LANGUAGE_ENTITY: "input_select.language",
        CONF_ZONES: {"1": {"enabled": True, "name_de": "Zimmer 1", "name_en": "Room 1", "name_it": "Camera 1"}},
        CONF_SOURCES: {
            "5": {"hidden": False, "name_de": "AirPlay 1", "name_en": "AirPlay 1", "name_it": "AirPlay 1",
                  "picture": "/local/airplay.png", "metadata_entity": ""},
            "3": {"hidden": True, "name_de": "TV Salon", "name_en": "TV Salon", "name_it": "TV Salon",
                  "picture": "", "metadata_entity": ""},
        },
    }
    if relay:
        options[CONF_RELAY_ENTITY] = "input_boolean.relay"
    assert await async_setup_component(
        hass, "input_boolean", {"input_boolean": {"relay": {"initial": False}}}
    )
    assert await async_setup_component(
        hass, "input_select",
        {"input_select": {"language": {"options": ["de", "en", "it"], "initial": "de"}}},
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Residenza",
        data={CONF_NAME: "Residenza", CONF_HOST: "127.0.0.1", CONF_PORT: fake.port,
              CONF_CONTROLLER_ID: 1, CONF_MODEL: "mca_c5", CONF_ZONE_COUNT: 8, CONF_SOURCE_COUNT: 8},
        options=options,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_relay_off_zone_off_then_turn_on(hass: HomeAssistant, fake: FakeController) -> None:
    """Relay off: zone off and available; turn on powers relay, boots, switches zone on."""
    www = Path(hass.config.path("www"))
    www.mkdir(parents=True, exist_ok=True)
    (www / "airplay.png").write_bytes(b"PNGDATA")
    entry = await _setup(hass, fake, relay=True)
    controller = entry.runtime_data.controller
    state = hass.states.get(ZONE1)
    assert state.state == "off"
    assert state.attributes["controller_status"] == "off"
    assert "TV Salon" not in state.attributes["source_list"]

    # pre-select a source while off: not sent to the controller
    await hass.services.async_call(
        "media_player", "select_source", {"entity_id": ZONE1, "source": "AirPlay 1"}, blocking=True
    )
    assert hass.states.get(ZONE1).attributes["selected_source"] == "AirPlay 1"

    await hass.services.async_call("media_player", "turn_on", {"entity_id": ZONE1}, blocking=True)
    assert hass.states.get("input_boolean.relay").state == "on"
    await _wait(lambda: controller.ready and fake.zones[0]["power"] == 1)
    await _wait(lambda: hass.states.get(ZONE1).state == "on")
    await _wait(lambda: fake.zones[0]["source"] == 4)  # AirPlay 1 = source 5
    await _wait(lambda: hass.states.get(ZONE1).attributes.get("source") == "AirPlay 1")
    state = hass.states.get(ZONE1)
    assert state.attributes["source"] == "AirPlay 1"
    assert state.attributes["entity_picture"].startswith("/api/media_player_proxy/")
    data, _ = await controller.media_players[1].async_get_media_image()
    assert data == b"PNGDATA"
    assert state.attributes["power_state"] == "on"
    # other zones were not switched (zone taken from the source address)
    assert all(fake.zones[z]["power"] == 0 for z in range(1, 8))

    # relay off: zone shown off immediately
    await hass.services.async_call("input_boolean", "turn_off", {"entity_id": "input_boolean.relay"}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(ZONE1).state == "off"
    assert hass.states.get("sensor.residenza_status").state == "off"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_without_relay_volume_language_and_settings(hass: HomeAssistant, fake: FakeController) -> None:
    """No relay: ready at start; volume while off sets the turn-on volume; names follow language."""
    entry = await _setup(hass, fake, relay=False)
    controller = entry.runtime_data.controller
    await _wait(lambda: controller.ready)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.residenza_status").state == "standby"
    assert hass.states.get(ZONE1).attributes["friendly_name"] == "Zimmer 1"

    await hass.services.async_call(
        "media_player", "volume_set", {"entity_id": ZONE1, "volume_level": 0.3}, blocking=True
    )
    await _wait(lambda: fake.zones[0]["turn_on"] == 15)
    assert fake.zones[0]["power"] == 0

    await hass.services.async_call(
        "input_select", "select_option", {"entity_id": "input_select.language", "option": "it"}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(ZONE1).attributes["friendly_name"] == "Camera 1"

    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.residenza_room_1_bass", "value": 3}, blocking=True
    )
    await _wait(lambda: fake.zones[0]["bass"] == 13)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.residenza_room_1_loudness"}, blocking=True
    )
    await _wait(lambda: fake.zones[0]["loudness"] == 0)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_boot_error_when_unresponsive(hass: HomeAssistant, fake: FakeController) -> None:
    """No answer within the boot timeout: boot error."""
    fake.responsive = False
    entry = await _setup(hass, fake, relay=False)
    await _wait(lambda: hass.states.get("sensor.residenza_status").state == "boot_error", timeout=8)
    fake.responsive = True
    await hass.config_entries.async_unload(entry.entry_id)


async def _setup_features(hass: HomeAssistant, fake: FakeController) -> MockConfigEntry:
    assert await async_setup_component(
        hass, "input_select",
        {"input_select": {"language": {"options": ["de", "en", "it"], "initial": "en"}}},
    )
    hass.states.async_set("sensor.airplay_residenza_1", "idle", {"title": "", "artist": ""})
    names = lambda n: {"name_de": n, "name_en": n, "name_it": n}  # noqa: E731
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Residenza",
        data={CONF_NAME: "Residenza", CONF_HOST: "127.0.0.1", CONF_PORT: fake.port,
              CONF_CONTROLLER_ID: 1, CONF_MODEL: "mca_c5", CONF_ZONE_COUNT: 3, CONF_SOURCE_COUNT: 6},
        options={
            CONF_POLL_START: 0.2, CONF_POLL_INTERVAL: 0.2, CONF_BOOT_TIMEOUT: 3,
            CONF_LANGUAGE_ENTITY: "input_select.language",
            CONF_ZONES: {
                "1": {"enabled": True, **names("Room 1"), "default_source": "5",
                      "default_bass": 4, "default_turn_on_volume": 30, "default_loudness": "off"},
                "2": {"enabled": True, **names("Bath 1")},
                "3": {"enabled": True, **names("Salon"), "default_source": "5"},
            },
            CONF_SOURCES: {
                "1": {**names("TV Room 1"), "hidden": False, "lock_enabled": True, "lock_zones": ["1", "2"]},
                "5": {**names("AirPlay 1"), "hidden": False,
                      "metadata_entity": "sensor.airplay_residenza_1"},
            },
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _wait(lambda: entry.runtime_data.controller.ready)
    return entry


async def test_source_lock(hass: HomeAssistant, fake: FakeController) -> None:
    """A locked source is only offered and selectable in its zones; unlocking releases it."""
    from homeassistant.exceptions import ServiceValidationError

    entry = await _setup_features(hass, fake)
    lock = "switch.residenza_lock_tv_room_1"
    assert hass.states.get(lock).state == "on"
    assert "TV Room 1" in hass.states.get("media_player.residenza_room_1").attributes["source_list"]
    assert "TV Room 1" not in hass.states.get("media_player.residenza_salon").attributes["source_list"]
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "media_player", "select_source",
            {"entity_id": "media_player.residenza_salon", "source": "TV Room 1"}, blocking=True,
        )
    await hass.services.async_call("switch", "turn_off", {"entity_id": lock}, blocking=True)
    await hass.async_block_till_done()
    assert "TV Room 1" in hass.states.get("media_player.residenza_salon").attributes["source_list"]

    # Salon plays TV Room 1, then the lock is switched on again -> back to its default source
    await hass.services.async_call("media_player", "turn_on", {"entity_id": "media_player.residenza_salon"}, blocking=True)
    await hass.services.async_call(
        "media_player", "select_source",
        {"entity_id": "media_player.residenza_salon", "source": "TV Room 1"}, blocking=True,
    )
    await _wait(lambda: fake.zones[2]["source"] == 0)
    await hass.services.async_call("switch", "turn_on", {"entity_id": lock}, blocking=True)
    await _wait(lambda: fake.zones[2]["source"] == 4)  # AirPlay 1
    await hass.config_entries.async_unload(entry.entry_id)


async def test_defaults_metadata_activity(hass: HomeAssistant, fake: FakeController) -> None:
    """Defaults are applied and saved, sensor metadata shows up, activity is tracked."""
    entry = await _setup_features(hass, fake)
    controller = entry.runtime_data.controller
    await hass.services.async_call(
        DOMAIN, "apply_defaults", {"config_entry_id": entry.entry_id}, blocking=True
    )
    await _wait(lambda: fake.zones[0]["bass"] == 14 and fake.zones[0]["turn_on"] == 15)
    await _wait(lambda: fake.zones[0]["loudness"] == 0)
    assert hass.states.get("media_player.residenza_room_1").attributes["selected_source"] == "AirPlay 1"

    # shairport-sync style sensor provides the metadata while AirPlay 1 plays
    await hass.services.async_call("media_player", "turn_on", {"entity_id": "media_player.residenza_room_1"}, blocking=True)
    await _wait(lambda: fake.zones[0]["power"] == 1 and fake.zones[0]["source"] == 4)
    hass.states.async_set("sensor.airplay_residenza_1", "playing", {"title": "Song", "artist": "Band"})
    await _wait(lambda: hass.states.get("media_player.residenza_room_1").state == "playing")
    state = hass.states.get("media_player.residenza_room_1")
    assert state.attributes["media_title"] == "Song"
    assert state.attributes["media_artist"] == "Band"
    assert hass.states.get("sensor.residenza_last_activity").state not in ("unknown", None)
    assert hass.states.get("sensor.residenza_last_activity").attributes["streaming"] is True

    # save current values as defaults without a reload
    fake.zones[1]["bass"] = 7  # -3
    await controller.async_refresh_zone(2)
    await hass.services.async_call(
        DOMAIN, "save_defaults", {"config_entry_id": entry.entry_id}, blocking=True
    )
    await hass.async_block_till_done()
    assert entry.options["zones"]["2"]["default_bass"] == -3
    assert entry.runtime_data.controller is controller  # not reloaded
    await hass.config_entries.async_unload(entry.entry_id)


async def test_cover_url_follows_picture_content(hass: HomeAssistant, fake: FakeController) -> None:
    """Same cover file for a new track: the URL only changes when the picture content changes."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    folder = Path(hass.config.path("www", "airplay"))
    folder.mkdir(parents=True, exist_ok=True)
    cover = folder / "airplay_residenza_1.jpg"
    cover.write_bytes(b"COVER-A")
    entry = await _setup_features(hass, fake)
    player = "media_player.residenza_room_1"
    image = "image.residenza_room_1_cover"
    await hass.services.async_call("media_player", "turn_on", {"entity_id": player}, blocking=True)
    await hass.services.async_call(
        "media_player", "select_source", {"entity_id": player, "source": "AirPlay 1"}, blocking=True
    )
    await _wait(lambda: fake.zones[0]["power"] == 1 and fake.zones[0]["source"] == 4)
    pic = "/local/airplay/airplay_residenza_1.jpg?v=1"
    hass.states.async_set("sensor.airplay_residenza_1", "playing", {"title": "A", "entity_picture": pic})
    await _wait(lambda: hass.states.get(player).attributes.get("media_title") == "A")
    await hass.async_block_till_done(wait_background_tasks=True)
    first = hass.states.get(player).attributes["entity_picture"]
    cover_first = hass.states.get(image).state
    picture_first = hass.states.get(image).attributes["entity_picture"]

    # new track, cover file not yet rewritten (identical content): no change
    hass.states.async_set("sensor.airplay_residenza_1", "playing", {"title": "B", "entity_picture": pic})
    await _wait(lambda: hass.states.get(player).attributes.get("media_title") == "B")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(player).attributes["entity_picture"] == first
    assert hass.states.get(image).state == cover_first

    # the cover is written a moment later: picked up by the delayed check
    cover.write_bytes(b"COVER-B")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=4))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(player).attributes["entity_picture"] != first
    assert hass.states.get(image).state != cover_first
    assert hass.states.get(image).attributes["entity_picture"] != picture_first
    await hass.config_entries.async_unload(entry.entry_id)


async def test_volume_number(hass: HomeAssistant, fake: FakeController) -> None:
    """Volume slider: turn-on volume while off, zone volume while on."""
    entry = await _setup_features(hass, fake)
    number = "number.residenza_room_1_volume"
    value = lambda: float(hass.states.get(number).state or "nan")  # noqa: E731
    await _wait(lambda: hass.states.get(number).state not in ("unknown", "unavailable") and value() == 20)
    await hass.services.async_call("number", "set_value", {"entity_id": number, "value": 40}, blocking=True)
    await _wait(lambda: fake.zones[0]["turn_on"] == 20)
    assert fake.zones[0]["power"] == 0
    await hass.services.async_call(
        "media_player", "turn_on", {"entity_id": "media_player.residenza_room_1"}, blocking=True
    )
    await _wait(lambda: fake.zones[0]["power"] == 1)
    await hass.services.async_call("number", "set_value", {"entity_id": number, "value": 60}, blocking=True)
    await _wait(lambda: fake.zones[0]["volume"] == 30)
    await _wait(lambda: value() == 60)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_mute(hass: HomeAssistant, fake: FakeController) -> None:
    """Mute sets volume 0 and restores it; a volume change ends the mute."""
    entry = await _setup_features(hass, fake)
    player = "media_player.residenza_room_1"
    switch = "switch.residenza_room_1_mute"
    await hass.services.async_call("media_player", "turn_on", {"entity_id": player}, blocking=True)
    await _wait(lambda: fake.zones[0]["power"] == 1)
    await hass.services.async_call(
        "media_player", "volume_set", {"entity_id": player, "volume_level": 0.5}, blocking=True
    )
    await _wait(lambda: fake.zones[0]["volume"] == 25)
    await hass.services.async_call(
        "media_player", "volume_mute", {"entity_id": player, "is_volume_muted": True}, blocking=True
    )
    await _wait(lambda: fake.zones[0]["volume"] == 0)
    await _wait(lambda: hass.states.get(switch).state == "on")
    state = hass.states.get(player)
    assert state.attributes["is_volume_muted"] is True
    assert state.attributes["volume_level"] == 0.5
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    await _wait(lambda: fake.zones[0]["volume"] == 25)
    await _wait(lambda: hass.states.get(switch).state == "off")
    # mute, then change the volume: ends the mute
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    await _wait(lambda: fake.zones[0]["volume"] == 0)
    await hass.services.async_call(
        "media_player", "volume_set", {"entity_id": player, "volume_level": 0.2}, blocking=True
    )
    await _wait(lambda: fake.zones[0]["volume"] == 10)
    await _wait(lambda: hass.states.get(switch).state == "off")
    # mute, then switch off: mute ends
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    await _wait(lambda: hass.states.get(switch).state == "on")
    await hass.services.async_call("media_player", "turn_off", {"entity_id": player}, blocking=True)
    await _wait(lambda: fake.zones[0]["power"] == 0)
    await _wait(lambda: hass.states.get(switch).state == "off")
    assert not entry.runtime_data.controller.is_muted(1)
    await hass.config_entries.async_unload(entry.entry_id)
