# RNETGate for Home Assistant

Custom integration for Russound controllers that speak **RNET over RS-232**
(MCA-C5, CAS4.4, CAV6.6, CAA6.6, CAM6.6), connected through a serial-to-TCP
gateway such as **ser2net in raw TCP mode** (19200 baud, 8N1).

The RNET encoding follows [RNETGate](https://github.com/skyslasher/rnetgate)
and was verified on an MCA-C5 and a CAS4.4. In particular, zone commands are
sent with the *target zone as the sender address*: the MCA-C5 executes zone
events for that zone and ignores the zone in the event data, which is why the
built-in `russound_rnet` integration can only switch zone 1 on an MCA-C5.

## Features

* One config entry per controller, set up in the UI (de/en/it).
* Optional **power relay** (any `switch` or `input_boolean`):
  * relay off → controller *off*, all zones shown off, no polling;
  * turning a zone on switches the relay on, waits for the boot and then
    switches the zone on with its pre-selected source;
  * optional repair attempts (relay off/on) after a boot error.
* **Boot detection** by probing: from a start delay after the relay turns on,
  the controller is asked for the power state of its first zone at the poll
  interval. The first valid answer means *ready*; no answer within the boot
  timeout means *boot error*. Measured defaults: MCA-C5 start 30 s / interval
  2 s / timeout 120 s (ready after ~50 s), CAS4.4 start 2 s / 1 s / 30 s
  (ready after ~4 s). Boot events (MCA-C5 `0x155`/`0x166`, CAS4.4 version
  announcement) only trigger an immediate probe; they are not reliable enough
  on their own.
* Robust framing: truncated frames are dropped and requests are retried.
  After three unanswered requests the controller is re-detected.

### Entities

Entity ids and device names are always built from the English names
(controller title, English zone and source names), independent of the
language shown in the dashboards.

Per controller:

| Entity | Description |
|---|---|
| `sensor.<name>_status` | `off`, `booting`, `standby`, `on`, `boot_error`, `disconnected` |
| `switch.<name>_transport_controls` | Allows play/pause/next/previous on the zone media players (forwarded to the metadata media player of the active source). Restored after restart, meant to be switched by automations (e.g. owner vs. guest). |
| `sensor.<name>_last_activity` | Time of the last operation (zone change, command, running stream); attribute `streaming`. For an automatic power-off automation. |
| `switch.<name>_lock_<source>` | Source lock (only for sources with the lock enabled): while on, only the selected zones can play the source. Optional automatic re-lock at a time of day after a minimum duration. |
| `image.<name>_picture_<source>` | Default picture of a source |
| `button.<name>_load_defaults` / `_save_current_values_as_defaults` | Load the zone defaults / store the current values as defaults |

Per zone:

| Entity | Description |
|---|---|
| `media_player.<controller>_<zone>` | The dashboard entity, see below |
| `switch.<device>_mute` | Mute: volume 0, the previous volume is restored on unmute (RNET has no readable mute status, so the integration keeps it). Changing the volume or switching the zone off ends a mute. Also available as the media player's mute button |
| `number.<device>_volume` | Volume 0 … 100 % as a slider; while the zone is off it shows and sets the turn-on volume |
| `number.<device>_bass`, `_treble`, `_balance` | −10 … +10 |
| `number.<device>_turn_on_volume` | 0 … 100 % |
| `switch.<device>_loudness` | Loudness |
| `image.<device>_cover` | What the zone shows: cover of the metadata source or the default picture |

Settings changed while the controller is off are sent once it is ready.

### Zone defaults, services and events

Each zone can have defaults (default source or the last one, bass, treble,
balance, turn-on volume, loudness), set in the options. They are loaded with
the button or the action `rnetgate.apply_defaults` (`config_entry_id`,
optional `power_on` to switch the relay on); while the controller is off they
are sent after the boot, and the default source becomes the pre-selected
source. `rnetgate.save_defaults` stores the current values as defaults
(no reload).

A boot error fires the event `rnetgate_boot_error`
(`controller`, `retries_left`, `final`) and, unless disabled, creates a
persistent notification after the last repair attempt.

### Pictures

A source picture can be uploaded in the options (stored in
`<config>/rnetgate/`) or given as URL (`/local/...` or `http(s)://...`).
Pictures are served through the media player image proxy, so they also work
while the zone is off, and as image entities for dashboards.

### Metadata

The metadata entity of a source can be a media player or a sensor (e.g.
shairport-sync via MQTT) with the attributes `title`/`media_title`,
`artist`/`media_artist`, `album`/`media_album_name` and `entity_picture`;
it is used while its state is `playing` or `paused`. Transport controls are
only forwarded to media players.

### Zone media player

Built to be used directly in dashboards (e.g. Kiosk Satellite):

* **Never unavailable.** While the controller is off the zone is `off`.
* **Names follow a language entity**: zone and source names are configured
  in German, English and Italian; the entity state of the language entity
  (`de…`, `en…`, `it…`) selects the language, otherwise the default language.
* **Power state attribute** `power_state`: `off`, `starting` (power-on waits
  for the controller), `on`. The icon follows it.
* **Pre-selection**: selecting a source while the zone is off only stores it;
  it is used on the next power-on. Otherwise the zone starts with its last
  source. The pre-selection survives restarts.
* **Volume while off** shows and sets the turn-on volume.
* **Hidden sources** are left out of `source_list`.
* **Pictures and metadata**: each source can have a default picture URL
  (e.g. `/local/rnetgate/tv.png`) and a *metadata media player* (e.g. an
  AirPlay receiver). While that source is active, title, artist, album,
  cover and playing/paused state are taken from it.

Extra attributes (also present while off, unlike the standard media player
attributes): `power_state`, `controller_status`, `zone_id`, `source_id`,
`selected_source`, `display_volume`, `preselected_source_id`,
`turn_on_volume`, `language`.

## Installation

HACS: add this repository as a custom repository (category *Integration*),
install *RNETGate*, restart Home Assistant. Manually: copy
`custom_components/rnetgate` to `/config/custom_components/`.

Then *Settings → Devices & services → Add integration → RNETGate*, once per
controller. Zone names, source names, pictures, metadata players, the relay,
the language entity and the boot timing are set in the integration's
*Configure* dialog.

## ser2net example

Each controller gets its own port; only one client may be connected per port.

```yaml
%YAML 1.1
---
connection: &torre
  accepter: tcp,127.0.0.1,5001
  enable: on
  connector: serialdev,/dev/serial/by-id/usb-FTDI_USB_Serial_Converter_XXXX-if00-port0,19200n81,local
  options:
    kickolduser: true

connection: &residenza
  accepter: tcp,127.0.0.1,5002
  enable: on
  connector: serialdev,/dev/serial/by-id/usb-1a86_USB2.0-Serial-if00-port0,19200n81,local
  options:
    kickolduser: true
```

The RS-232 port of an MCA-C5 must be set to **RNET** (not RIO) in SCS-C5.

## Test tool

`tools/rnet_test.py` (Python 3, no dependencies) talks to a controller through
the gateway: `listen`, `query`, `power` and `boot` (measures the boot time).
Stop the integration for that controller while using it.

## Development

```bash
pip install homeassistant pytest-homeassistant-custom-component
pytest
```

The tests run against a simulated controller (`tests/fake_controller.py`).
