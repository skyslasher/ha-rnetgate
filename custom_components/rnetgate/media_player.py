"""Zone media players.

The media player is the entity for dashboards (e.g. Kiosk Satellite):

* Zone and source names follow the language entity (de/en/it).
* Never unavailable: while the controller is off the zone is shown as off.
* Turning a zone on powers the relay if needed and switches the zone on once
  the controller has booted (attribute ``power_state`` = ``starting`` meanwhile).
* Selecting a source while the zone is off only pre-selects it; it is used
  on the next power on. Otherwise the zone starts with its last source.
* While off, the volume shows (and sets) the turn-on volume.
* Locked sources are only offered in the zones they are locked to.
* Title, artist and cover come from a metadata entity per source: a media
  player or a sensor (e.g. shairport-sync with title/artist/album and
  entity_picture attributes). Otherwise the source's default picture is used.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable
from datetime import datetime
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
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.restore_state import RestoreEntity

from . import RNETGateConfigEntry
from . import protocol as p
from .const import (
    CONF_HIDDEN,
    CONF_LANGUAGE_ENTITY,
    CONF_METADATA_ENTITY,
    DOMAIN,
    LANGUAGES,
    POWER_OFF,
    POWER_ON,
    POWER_STARTING,
    name_key,
)
from .entity import RNETGateEntity, zone_device
from .pictures import async_load_picture, picture_ref
from .settings import current_language, source_options, zone_options

BASE_FEATURES = (
    MediaPlayerEntityFeature.TURN_ON
    | MediaPlayerEntityFeature.TURN_OFF
    | MediaPlayerEntityFeature.SELECT_SOURCE
    | MediaPlayerEntityFeature.VOLUME_SET
    | MediaPlayerEntityFeature.VOLUME_MUTE
    | MediaPlayerEntityFeature.VOLUME_STEP
)
TRANSPORT_FEATURES = (
    MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.NEXT_TRACK
    | MediaPlayerEntityFeature.PREVIOUS_TRACK
)
ATTR_PRESELECTED = "preselected_source_id"
ATTR_MUTED_VOLUME = "muted_volume"
ICONS = {POWER_OFF: "mdi:speaker-off", POWER_STARTING: "mdi:timer-sand", POWER_ON: "mdi:speaker"}
ACTIVE_STATES = (STATE_PLAYING, STATE_PAUSED)
# shairport-sync may write the new cover shortly after the new title
COVER_RELOAD_DELAY = 3  # s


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
        self._zone_opts = zone_options(entry, zone)
        self._sources = {s: source_options(entry, s) for s in range(1, self._source_count + 1)}
        self._track_key: tuple[Any, ...] | None = None
        self._content_hash: str | None = None  # hash of the picture bytes
        self._content_ref: str | None = None  # reference the hash belongs to
        self._refresh_task: asyncio.Task[None] | None = None
        self._refresh_again = False
        self._unsub_cover_reload: Callable[[], None] | None = None

    # ------------------------------------------------------------ lifecycle

    async def async_added_to_hass(self) -> None:
        """Restore the pre-selected source and track related entities."""
        await super().async_added_to_hass()
        self._controller.media_players[self._zone] = self
        self.async_on_remove(lambda: self._controller.media_players.pop(self._zone, None))
        if (last := await self.async_get_last_state()) is not None:
            pre = last.attributes.get(ATTR_PRESELECTED)
            if (
                isinstance(pre, int)
                and 1 <= pre <= self._source_count
                and self._controller.preselected.get(self._zone) is None
            ):
                self._controller.preselected[self._zone] = pre
            muted = last.attributes.get(ATTR_MUTED_VOLUME)
            if isinstance(muted, (int, float)) and not self._controller.is_muted(self._zone):
                self._controller.restore_mute(self._zone, round(muted * p.VOLUME_MAX))
        tracked = [
            o[CONF_METADATA_ENTITY] for o in self._sources.values() if o[CONF_METADATA_ENTITY]
        ]
        if lang_entity := self._entry.options.get(CONF_LANGUAGE_ENTITY):
            tracked.append(lang_entity)
        if tracked:
            self.async_on_remove(
                async_track_state_change_event(self.hass, tracked, self._related_changed)
            )
        self.async_on_remove(self._cancel_cover_reload)
        self.async_on_remove(self._controller.add_listener(self._check_picture))
        self.async_on_remove(self._cancel_picture_refresh)

    def _cancel_picture_refresh(self) -> None:
        if self._refresh_task and not self._refresh_task.done():
            self._refresh_task.cancel()

    def _cancel_cover_reload(self) -> None:
        if self._unsub_cover_reload:
            self._unsub_cover_reload()
            self._unsub_cover_reload = None

    @callback
    def _related_changed(self, event: Event[EventStateChangedData]) -> None:
        self._check_picture()
        self.async_write_ha_state()

    @callback
    def _check_picture(self) -> None:
        """On a new track or picture: compare the picture now and once more later.

        shairport-sync keeps the cover file name for a new track and often
        writes the new cover shortly after the title. The picture URL only
        changes when the picture content really changes, so dashboards do not
        reload (flicker) for an identical cover.
        """
        key = (
            self.picture_reference(),
            self.media_title,
            self.media_artist,
            self.media_album_name,
        )
        if key == self._track_key:
            return
        self._track_key = key
        self._schedule_picture_refresh()
        self._cancel_cover_reload()

        @callback
        def _reload(_now: datetime) -> None:
            self._unsub_cover_reload = None
            self._schedule_picture_refresh()

        self._unsub_cover_reload = async_call_later(self.hass, COVER_RELOAD_DELAY, _reload)

    @callback
    def _schedule_picture_refresh(self) -> None:
        if self._refresh_task and not self._refresh_task.done():
            self._refresh_again = True
            return
        self._refresh_task = self.hass.async_create_background_task(
            self._async_refresh_picture(), f"rnetgate cover {self.entity_id}"
        )

    async def _async_refresh_picture(self) -> None:
        while True:
            self._refresh_again = False
            ref = self.picture_reference()
            data = (await async_load_picture(self.hass, ref))[0] if ref else None
            new = hashlib.sha256(data).hexdigest()[:16] if data else None
            if new != self._content_hash or ref != self._content_ref:
                changed = new != self._content_hash
                self._content_hash = new
                self._content_ref = ref
                if changed:
                    self.async_write_ha_state()
                    self._controller.notify_listeners()
            if not self._refresh_again:
                return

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
            if name in (opts[name_key(lang)] for lang in LANGUAGES):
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
    def _preselected(self) -> int | None:
        return self._controller.preselected.get(self._zone)

    @property
    def _active_source(self) -> int | None:
        if self._running:
            return self._controller.zones[self._zone].source or self._preselected
        return self._preselected

    def _metadata_state(self) -> State | None:
        """State of the metadata entity of the active source while the zone runs."""
        if not self._running:
            return None
        source = self._active_source
        if source is None or not (entity := self._sources[source][CONF_METADATA_ENTITY]):
            return None
        state = self.hass.states.get(entity)
        return state if state is not None and state.state in ACTIVE_STATES else None

    def _meta_attr(self, *keys: str) -> Any:
        """First present attribute of the metadata entity (media player or sensor)."""
        meta = self._metadata_state()
        if meta is None:
            return None
        for key in keys:
            if (value := meta.attributes.get(key)) not in (None, ""):
                return value
        return None

    def _display_volume(self) -> float | None:
        state = self._controller.zones[self._zone]
        if not self._running:
            raw = state.turn_on_volume
        else:
            raw = self._controller.muted.get(self._zone, state.volume)
        return None if raw is None else raw / p.VOLUME_MAX

    def picture_reference(self) -> str | None:
        """Cover of the metadata source, else the default picture of the active source."""
        if picture := self._meta_attr("entity_picture", "cover", "artwork_url"):
            return picture
        source = self._active_source
        return picture_ref(self._sources[source]) if source in self._sources else None

    # ------------------------------------------------------------ properties

    @property
    def name(self) -> str:
        """Zone name in the current language."""
        return self._zone_opts[name_key(self._lang)]

    @property
    def suggested_object_id(self) -> str:
        """Entity id from the English names: media_player.<controller>_<zone>."""
        return f"{self._entry.title} {self._zone_opts[name_key('en')]}"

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
            return MediaPlayerState.PLAYING if meta.state == STATE_PLAYING else MediaPlayerState.PAUSED
        return MediaPlayerState.ON

    @property
    def icon(self) -> str:
        """Icon by power state."""
        return ICONS[self._power_state]

    @property
    def supported_features(self) -> MediaPlayerEntityFeature:
        """Transport controls only when allowed and a metadata media player is active."""
        meta = self._metadata_state()
        if (
            self._controller.transport_controls
            and meta is not None
            and meta.entity_id.startswith("media_player.")
        ):
            return BASE_FEATURES | TRANSPORT_FEATURES
        return BASE_FEATURES

    @property
    def source_list(self) -> list[str]:
        """Visible sources in the current language; locked sources only where allowed."""
        current = self._active_source
        return [
            opts[name_key(self._lang)]
            for number, opts in self._sources.items()
            if not opts[CONF_HIDDEN]
            and (self._controller.source_allowed(self._zone, number) or number == current)
        ]

    @property
    def source(self) -> str | None:
        """Current source, or the pre-selected one while off."""
        return self._source_name(self._active_source)

    @property
    def volume_level(self) -> float | None:
        """Volume; while off the turn-on volume."""
        return self._display_volume()

    @property
    def is_volume_muted(self) -> bool:
        """Muted (volume 0 with the previous volume remembered)."""
        return self._running and self._controller.is_muted(self._zone)

    @property
    def media_content_type(self) -> MediaType | None:
        """Music while metadata is available."""
        return MediaType.MUSIC if self.media_title else None

    @property
    def media_title(self) -> str | None:
        """Title of the metadata source."""
        return self._meta_attr("media_title", "title")

    @property
    def media_artist(self) -> str | None:
        """Artist of the metadata source."""
        return self._meta_attr("media_artist", "artist")

    @property
    def media_album_name(self) -> str | None:
        """Album of the metadata source."""
        return self._meta_attr("media_album_name", "album")

    @property
    def media_image_hash(self) -> str | None:
        """Hash of the picture content; only changes when the picture changes."""
        ref = self.picture_reference()
        if ref is None:
            return None
        if self._content_hash is not None:
            return self._content_hash
        return hashlib.sha256(ref.encode()).hexdigest()[:16]

    @property
    def media_image_url(self) -> str | None:
        """Picture reference; served through the media player image proxy."""
        return self.picture_reference()

    @property
    def entity_picture(self) -> str | None:
        """Picture also while the zone is off (default picture of the pre-selected source)."""
        return self.media_image_local

    async def async_get_media_image(self) -> tuple[bytes | None, str | None]:
        """Load the cover or default picture."""
        return await async_load_picture(self.hass, self.picture_reference())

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
            ATTR_MUTED_VOLUME: None
            if (muted := self._controller.muted.get(self._zone)) is None
            else muted / p.VOLUME_MAX,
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
        if not self._controller.source_allowed(self._zone, number):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="source_locked",
                translation_placeholders={"source": source, "zone": self.name},
            )
        self._controller.preselected[self._zone] = number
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

    async def async_mute_volume(self, mute: bool) -> None:
        """Mute or unmute a running zone."""
        await self._controller.async_mute(self._zone, mute)

    async def _forward(self, service: str) -> None:
        meta = self._metadata_state()
        if (
            meta is None
            or not self._controller.transport_controls
            or not meta.entity_id.startswith("media_player.")
        ):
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
