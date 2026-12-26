"""Image entities: default picture per source and current cover per zone."""

from __future__ import annotations

from homeassistant.components.image import ImageEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import RNETGateConfigEntry
from .const import CONF_HIDDEN, name_key
from .entity import RNETGateEntity, RNETGateZoneEntity, controller_device
from .pictures import async_load_picture, picture_ref
from .settings import source_options


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RNETGateConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the image entities."""
    controller = entry.runtime_data.controller
    entities: list[ImageEntity] = [
        ZoneCoverImage(hass, entry, zone) for zone in controller.settings.zones
    ]
    for source in range(1, controller.settings.source_count + 1):
        opts = source_options(entry, source)
        if picture_ref(opts) and not opts[CONF_HIDDEN]:
            entities.append(SourcePictureImage(hass, entry, source))
    async_add_entities(entities)


class SourcePictureImage(RNETGateEntity, ImageEntity):
    """The default picture of a source."""

    _attr_has_entity_name = True
    _attr_translation_key = "source_picture"

    def __init__(self, hass: HomeAssistant, entry: RNETGateConfigEntry, source: int) -> None:
        """Initialize the image."""
        RNETGateEntity.__init__(self, entry)
        ImageEntity.__init__(self, hass)
        self._ref = picture_ref(source_options(entry, source))
        self._attr_translation_placeholders = {
            "source": source_options(entry, source)[name_key("en")]
        }
        self._attr_unique_id = f"{entry.entry_id}_source_{source}_picture"
        self._attr_device_info = controller_device(entry)
        self._attr_image_last_updated = dt_util.utcnow()

    async def async_added_to_hass(self) -> None:
        """No controller updates needed."""

    async def async_image(self) -> bytes | None:
        """Return the picture."""
        data, content_type = await async_load_picture(self.hass, self._ref)
        if content_type:
            self._attr_content_type = content_type
        return data


class ZoneCoverImage(RNETGateZoneEntity, ImageEntity):
    """What the zone media player shows: cover of the metadata source or default picture."""

    def __init__(self, hass: HomeAssistant, entry: RNETGateConfigEntry, zone: int) -> None:
        """Initialize the image."""
        RNETGateZoneEntity.__init__(self, entry, zone, "cover")
        ImageEntity.__init__(self, hass)
        self._ref: str | None = None

    def _current_ref(self) -> str | None:
        player = self._controller.media_players.get(self._zone)
        return player.picture_reference() if player else None

    def _current_key(self) -> str | None:
        """Changes with the picture and with every track (see the media player)."""
        player = self._controller.media_players.get(self._zone)
        return player.media_image_hash if player else None

    async def async_added_to_hass(self) -> None:
        """Follow the zone media player."""
        self.async_on_remove(self._controller.add_listener(self._update))
        self._update()

    @callback
    def _update(self) -> None:
        ref = self._current_key()
        if ref != self._ref or self._attr_image_last_updated is None:
            self._ref = ref
            self._attr_image_last_updated = dt_util.utcnow()
            self.async_write_ha_state()

    @property
    def entity_picture(self) -> str | None:
        """Image URL that changes with the picture.

        The standard URL only carries the access token, so cards that show the
        entity picture (tile, entity, button, Kiosk dashboards) would keep the
        cached image. The picture key makes the URL change with the content.
        """
        url = super().entity_picture
        if url is None or self._ref is None:
            return url
        return f"{url}&v={self._ref}"

    async def async_image(self) -> bytes | None:
        """Return the current picture."""
        data, content_type = await async_load_picture(self.hass, self._current_ref())
        if content_type:
            self._attr_content_type = content_type
        return data
