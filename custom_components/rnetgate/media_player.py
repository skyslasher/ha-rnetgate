"""Zone media players.

The media player is the entity for dashboards (e.g. Kiosk Satellite):

* Zone and source names follow the language entity (de/en/it).
* Never unavailable: while the controller is off the zone is shown as off.
* Turning a zone on powers the relay if needed and switches the zone on once
  the controller has booted (attribute ``power_state`` = ``starting`` meanwhile).
* Selecting a source while the zone is off only pre-selects it; it is used
  on the next power on. Otherwise the zone starts with its last source.
* While off, the volume shows (and sets) the turn-on volume.
* Title, artist and cover come from a metadata media player per source
  (e.g. an AirPlay receiver); otherwise the source's default picture is used.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.const import STATE_PAUSED, STATE_PLAYING
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.restore_state import RestoreEntity

from . import RNETGateConfigEntry
from . import protocol as p
from .const import (
    CONF_HIDDEN,
    CONF_LANGUAGE_ENTITY,
    CONF_METADATA_ENTITY,
    CONF_PICTURE,
    POWER_OFF,
    POWER_ON,
    POWER_STARTING,
    name_key,
)
from .entity import RNETGateEntity, zone_device
from .settings import current_language, source_options, zone_options

BASE_FEATURES = (
    MediaPlayerEntityFeature.TURN_ON
    | MediaPlayerEntityFeature.TURN_OFF
    | MediaPlayerEntityFeature.SELECT_SOURCE
    | MediaPlayerEntityFeature.VOLUME_SET
    | MediaPlayerEntityFeature.VOLUME_STEP
)
TRANSPORT_FEATURES = (
    MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.NEXT_TRACK
    | MediaPlayerEntityFeature.PREVIOUS_TRACK
)
ATTR_PRESELECTED = "preselected_source_id"
ICONS = {POWER_OFF: "mdi:speaker-off", POWER_STARTING: "mdi:timer-sand", POWER_ON: "mdi:speaker"}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RNETGateConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the zone media players."""
    async_add_entities(
        ZoneMediaPlayer(entry, zone)
        for zone in entry.runtime_data.controller.settings.zones
    )


class ZoneMediaPlayer(RNETGateEntity, MediaPlayerEntity, RestoreEntity):
    """A zone of a Russound controller."""

    _attr_has_entity_name = False
    _attr_volume_step = 1 / p.VOLUME_MAX

    def __init__(self, entry: RNETGateConfigEntry, zone: int) -> None:
        """Initialize the media player."""
        super().__init__(entry)
        self._zone = zone
        self._attr_unique_id = f"{entry.entry_id}_zone_{zone}_media_player"
        self._attr_device_info = zone_device(entry, zone)
        self._source_count = self._controller.settings.source_count
        self._preselected: int | None = None
        self._zone_opts = zone_options(entry, zone)
        self._sources = {s: source_options(entry, s) for s in range(1, self._source_count + 1)}

    # ------------------------------------------------------------ lifecycle

    async def async_added_to_hass(self) -> None:
        """Restore the pre-selected source and track related entities."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            pre = last.attributes.get(ATTR_PRESELECTED)
            if isinstance(pre, int) and 1 <= pre <= self._source_count:
                self._preselected = pre
        self.async_on_remove(self._controller.add_listener(self._remember_source))
        tracked = [
            o[CONF_METADATA_ENTITY] for o in self._sources.values() if o[CONF_METADATA_ENTITY]
        ]
        if lang_entity := self._entry.options.get(CONF_LANGUAGE_ENTITY):
            tracked.append(lang_entity)
        if tracked:
            self.async_on_remove(
                async_track_state_change_event(self.hass, tracked, self._related_changed)
            )

    @callback
    def _remember_source(self) -> None:
        """The last source of a running zone is used on the next power on."""
        state = self._controller.zones[self._zone]
        if state.power and state.source and self._controller.ready:
            self._preselected = state.source

    @callback
    def _related_changed(self, event: Event[EventStateChangedData]) -> None:
        self.async_write_ha_state()

    # ------------------------------------------------------------ helpers

    @property
    def _lang(self) -> str:
        return current_language(self.hass, self._entry)

    def _source_name(self, source: int | None) -> str | None:
        if source is None or source not in self._sources:
            return None
        return self._sources[source][name_key(self._lang)]

    def _source_by_name(self, name: str) -> int | None:
        for number, opts in self._sources.items():
            if name in (opts[name_key(lang)] for lang in ("de", "en", "it")):
                return number
        return None

    @property
    def _running(self) -> bool:
        return bool(self._controller.ready and self._controller.zones[self._zone].power)

    @property
    def _power_state(self) -> str:
        if self._controller.is_starting(self._zone):
            return POWER_STARTING
        return POWER_ON if self._running else POWER_OFF

    @property
    def _active_source(self) -> int | None:
        if self._running:
            return self._controller.zones[self._zone].source or self._preselected
        return self._preselected

    def _metadata_state(self) -> State | None:
        if not self._running:
            return None
        source = self._active_source
        if source is None or not (entity := self._sources[source][CONF_METADATA_ENTITY]):
            return None
        return self.hass.states.get(entity)

    # ------------------------------------------------------------ properties

    @property
    def name(self) -> str:
        """Zone name in the current language."""
        return self._zone_opts[name_key(self._lang)]

    @property
    def available(self) -> bool:
        """Zones are never shown as unavailable."""
        return True

    @property
    def state(self) -> MediaPlayerState:
        """Off, on, or playing/paused when the metadata source reports it."""
        if not self._running:
            return MediaPlayerState.OFF
        if (meta := self._metadata_state()) is not None:
            if meta.state == STATE_PLAYING:
                return MediaPlayerState.PLAYING
            if meta.state == STATE_PAUSED:
                return MediaPlayerState.PAUSED
        return MediaPlayerState.ON

    @property
    def icon(self) -> str:
        """Icon by power state."""
        return ICONS[self._power_state]

    @property
    def supported_features(self) -> MediaPlayerEntityFeature:
        """Transport controls only when allowed and a metadata source is active."""
        if self._controller.transport_controls and self._metadata_state() is not None:
            return BASE_FEATURES | TRANSPORT_FEATURES
        return BASE_FEATURES

    @property
    def source_list(self) -> list[str]:
        """Visible sources in the current language."""
        return [
            opts[name_key(self._lang)]
            for opts in self._sources.values()
            if not opts[CONF_HIDDEN]
        ]

    @property
    def source(self) -> str | None:
        """Current source, or the pre-selected one while off."""
        return self._source_name(self._active_source)

    def _display_volume(self) -> float | None:
        state = self._controller.zones[self._zone]
        raw = state.volume if self._running else state.turn_on_volume
        return None if raw is None else raw / p.VOLUME_MAX

    @property
    def volume_level(self) -> float | None:
        """Volume; while off the turn-on volume."""
        return self._display_volume()

    @property
    def media_content_type(self) -> MediaType | None:
        """Music while metadata is available."""
        return MediaType.MUSIC if self._metadata_state() is not None else None

    @property
    def media_title(self) -> str | None:
        """Title of the metadata source."""
        meta = self._metadata_state()
        return meta.attributes.get("media_title") if meta else None

    @property
    def media_artist(self) -> str | None:
        """Artist of the metadata source."""
        meta = self._metadata_state()
        return meta.attributes.get("media_artist") if meta else None

    @property
    def media_album_name(self) -> str | None:
        """Album of the metadata source."""
        meta = self._metadata_state()
        return meta.attributes.get("media_album_name") if meta else None

    @property
    def entity_picture(self) -> str | None:
        """Cover of the metadata source, else the default picture of the source."""
        meta = self._metadata_state()
        if meta is not None and (picture := meta.attributes.get("entity_picture")):
            return picture
        source = self._active_source
        if source is None:
            return None
        return self._sources[source][CONF_PICTURE] or None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Additional state for dashboards and automations."""
        state = self._controller.zones[self._zone]
        return {
            "power_state": self._power_state,
            "controller_status": self._controller.status,
            "zone_id": self._zone,
            "source_id": self._active_source,
            # standard media player attributes are hidden while off; these are not
            "selected_source": self._source_name(self._active_source),
            "display_volume": self._display_volume(),
            ATTR_PRESELECTED: self._preselected,
            "turn_on_volume": None
            if state.turn_on_volume is None
            else state.turn_on_volume / p.VOLUME_MAX,
            "language": self._lang,
        }

    # ------------------------------------------------------------ commands

    async def async_turn_on(self) -> None:
        """Switch the zone on (powers the controller if necessary)."""
        await self._controller.async_power_on(self._zone, self._preselected)

    async def async_turn_off(self) -> None:
        """Switch the zone off."""
        await self._controller.async_power_off(self._zone)

    async def async_select_source(self, source: str) -> None:
        """Select a source; while off it is only pre-selected."""
        number = self._source_by_name(source)
        if number is None:
            return
        self._preselected = number
        if self._running:
            await self._controller.async_select_source(self._zone, number)
        self.async_write_ha_state()

    async def async_set_volume_level(self, volume: float) -> None:
        """Set the volume; while off the turn-on volume."""
        raw = round(max(0.0, min(1.0, volume)) * p.VOLUME_MAX)
        if self._running:
            await self._controller.async_set_volume(self._zone, raw)
        else:
            await self._controller.async_set_user_value(self._zone, p.P_TURN_ON_VOLUME, raw)

    async def _forward(self, service: str) -> None:
        meta = self._metadata_state()
        if meta is None or not self._controller.transport_controls:
            return
        await self.hass.services.async_call(
            "media_player", service, {"entity_id": meta.entity_id}, blocking=True
        )

    async def async_media_play(self) -> None:
        """Forward play to the metadata source."""
        await self._forward("media_play")

    async def async_media_pause(self) -> None:
        """Forward pause to the metadata source."""
        await self._forward("media_pause")

    async def async_media_next_track(self) -> None:
        """Forward next to the metadata source."""
        await self._forward("media_next_track")

    async def async_media_previous_track(self) -> None:
        """Forward previous to the metadata source."""
        await self._forward("media_previous_track")
