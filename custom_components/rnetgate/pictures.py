"""Loading of source pictures and covers.

A picture reference is one of:

* ``rnetgate://<file>`` - a picture uploaded in the options flow, stored in
  ``<config>/rnetgate/``
* ``/local/<path>`` - a file below ``<config>/www/``
* ``http(s)://...`` - an external URL
* ``/api/...`` - an internal Home Assistant URL that carries its own access
  token (e.g. the ``entity_picture`` of a media player or image entity)
"""

from __future__ import annotations

import logging
import mimetypes
from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import PICTURE_DIR

_LOGGER = logging.getLogger(__name__)
FILE_PREFIX = "rnetgate://"


def picture_dir(hass: HomeAssistant) -> Path:
    """Directory of uploaded pictures."""
    return Path(hass.config.path(PICTURE_DIR))


def file_ref(name: str) -> str:
    """Reference of an uploaded picture."""
    return f"{FILE_PREFIX}{name}"


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


async def async_load_picture(
    hass: HomeAssistant, ref: str | None
) -> tuple[bytes | None, str | None]:
    """Return (bytes, content type) of a picture reference."""
    if not ref:
        return None, None
    path: Path | None = None
    # local files: ignore cache-busting query strings like "?v=1798220605"
    local = ref.split("?", 1)[0].split("#", 1)[0]
    if local.startswith(FILE_PREFIX):
        path = picture_dir(hass) / Path(local[len(FILE_PREFIX):]).name
    elif local.startswith("/local/"):
        www = Path(hass.config.path("www")).resolve()
        candidate = (www / local[len("/local/"):]).resolve()
        if www in candidate.parents:
            path = candidate
    if path is not None:
        data = await hass.async_add_executor_job(_read, path)
        return data, mimetypes.guess_type(path.name)[0] or "image/png"

    url = ref
    if ref.startswith("/"):
        try:
            url = get_url(hass, allow_external=False) + ref
        except NoURLAvailableError:
            return None, None
    if not url.startswith(("http://", "https://")):
        return None, None
    try:
        async with async_get_clientsession(hass, verify_ssl=False).get(url, timeout=10) as resp:
            if resp.status != 200:
                return None, None
            return await resp.read(), resp.headers.get("Content-Type", "image/jpeg")
    except Exception as err:  # noqa: BLE001 - pictures are best effort
        _LOGGER.debug("Cannot load picture %s: %s", ref, err)
        return None, None


def picture_ref(source_opts: dict) -> str | None:
    """Default picture reference of a source (upload wins over URL)."""
    if name := source_opts.get("picture_file"):
        return file_ref(name)
    return source_opts.get("picture") or None


def save_upload(hass: HomeAssistant, file_id: str, basename: str) -> str:
    """Store an uploaded picture (run in the executor); returns the file name."""
    import shutil  # noqa: PLC0415

    from homeassistant.components.file_upload import process_uploaded_file  # noqa: PLC0415

    target_dir = picture_dir(hass)
    target_dir.mkdir(parents=True, exist_ok=True)
    with process_uploaded_file(hass, file_id) as path:
        suffix = path.suffix.lower() if path.suffix else ".png"
        name = f"{basename}{suffix}"
        for old in target_dir.glob(f"{basename}.*"):
            old.unlink(missing_ok=True)
        shutil.copyfile(path, target_dir / name)
    return name


def delete_picture(hass: HomeAssistant, name: str) -> None:
    """Delete an uploaded picture (run in the executor)."""
    if name:
        (picture_dir(hass) / Path(name).name).unlink(missing_ok=True)
