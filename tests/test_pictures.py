"""Picture loading."""

from pathlib import Path

from homeassistant.core import HomeAssistant

from custom_components.rnetgate.pictures import async_load_picture


async def test_local_picture_with_query_string(hass: HomeAssistant) -> None:
    """shairport-sync covers carry a cache-busting query string."""
    folder = Path(hass.config.path("www", "airplay"))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "airplay_torre_1.jpg").write_bytes(b"JPEGDATA")
    data, content_type = await async_load_picture(
        hass, "/local/airplay/airplay_torre_1.jpg?v=1798220605"
    )
    assert data == b"JPEGDATA"
    assert content_type == "image/jpeg"


async def test_local_picture_outside_www_is_refused(hass: HomeAssistant) -> None:
    """No path traversal out of the www folder."""
    data, _ = await async_load_picture(hass, "/local/../secrets.yaml")
    assert data is None
