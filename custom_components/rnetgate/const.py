"""Constants for the RNETGate integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "rnetgate"

# --- configuration keys -----------------------------------------------------
CONF_CONTROLLER_ID: Final = "controller_id"
CONF_MODEL: Final = "model"
CONF_ZONE_COUNT: Final = "zone_count"
CONF_SOURCE_COUNT: Final = "source_count"

CONF_RELAY_ENTITY: Final = "relay_entity"
CONF_LANGUAGE_ENTITY: Final = "language_entity"
CONF_DEFAULT_LANGUAGE: Final = "default_language"
CONF_POLL_START: Final = "poll_start"
CONF_POLL_INTERVAL: Final = "poll_interval"
CONF_BOOT_TIMEOUT: Final = "boot_timeout"
CONF_BOOT_RETRIES: Final = "boot_retries"

CONF_ZONES: Final = "zones"
CONF_SOURCES: Final = "sources"
CONF_ENABLED: Final = "enabled"
CONF_HIDDEN: Final = "hidden"
CONF_PICTURE: Final = "picture"
CONF_METADATA_ENTITY: Final = "metadata_entity"

LANGUAGES: Final = ("de", "en", "it")
DEFAULT_LANGUAGE: Final = "en"


def name_key(lang: str) -> str:
    """Return the option key holding a display name in the given language."""
    return f"name_{lang}"


# --- controller models ------------------------------------------------------
MODEL_MCA_C5: Final = "mca_c5"
MODEL_CAS44: Final = "cas44"
MODEL_CAV66: Final = "cav66"
MODEL_CAA66: Final = "caa66"
MODEL_CAM66: Final = "cam66"
MODEL_OTHER: Final = "other"

MODEL_NAMES: Final = {
    MODEL_MCA_C5: "MCA-C5",
    MODEL_CAS44: "CAS4.4",
    MODEL_CAV66: "CAV6.6",
    MODEL_CAA66: "CAA6.6",
    MODEL_CAM66: "CAM6.6",
    MODEL_OTHER: "RNET controller",
}

# zones, sources, poll start [s], poll interval [s], boot timeout [s]
# Boot values measured on the real devices (relay on -> first valid answer):
# MCA-C5 ~49-56 s, CAS4.4 ~4 s.
MODEL_DEFAULTS: Final = {
    MODEL_MCA_C5: (8, 8, 30, 2, 120),
    MODEL_CAS44: (4, 4, 2, 1, 30),
    MODEL_CAV66: (6, 6, 5, 2, 60),
    MODEL_CAA66: (6, 6, 5, 2, 60),
    MODEL_CAM66: (6, 6, 5, 2, 60),
    MODEL_OTHER: (6, 6, 5, 2, 60),
}

MAX_ZONES: Final = 8
MAX_SOURCES: Final = 8
DEFAULT_PORT: Final = 5001
DEFAULT_BOOT_RETRIES: Final = 0

# --- controller status (sensor states) -------------------------------------
STATUS_OFF: Final = "off"
STATUS_BOOTING: Final = "booting"
STATUS_STANDBY: Final = "standby"
STATUS_ON: Final = "on"
STATUS_BOOT_ERROR: Final = "boot_error"
STATUS_DISCONNECTED: Final = "disconnected"
STATUSES: Final = [
    STATUS_OFF,
    STATUS_BOOTING,
    STATUS_STANDBY,
    STATUS_ON,
    STATUS_BOOT_ERROR,
    STATUS_DISCONNECTED,
]

# --- zone power state (attribute) ------------------------------------------
POWER_OFF: Final = "off"
POWER_STARTING: Final = "starting"
POWER_ON: Final = "on"

# --- timing -----------------------------------------------------------------
SEND_GAP: Final = 0.1  # s between two outgoing messages
REQUEST_TIMEOUT: Final = 1.5  # s
REQUEST_RETRIES: Final = 2
MISSED_BEFORE_REDETECT: Final = 3
REFRESH_INTERVAL: Final = 300  # s, safety refresh of all zones while ready
ZONE_REFRESH_GAP: Final = 0.25  # s between zones when refreshing
BOOT_ERROR_POLL_INTERVAL: Final = 30  # s, keep probing after a boot error
RELAY_CYCLE_OFF_TIME: Final = 10  # s relay stays off during a repair attempt
RECONNECT_MIN: Final = 5  # s
RECONNECT_MAX: Final = 60  # s

# --- zone defaults (loaded with the apply_defaults service / button) -------
CONF_DEFAULT_SOURCE: Final = "default_source"
CONF_DEFAULT_BASS: Final = "default_bass"
CONF_DEFAULT_TREBLE: Final = "default_treble"
CONF_DEFAULT_BALANCE: Final = "default_balance"
CONF_DEFAULT_TURN_ON_VOLUME: Final = "default_turn_on_volume"  # percent
CONF_DEFAULT_LOUDNESS: Final = "default_loudness"  # keep / on / off
DEFAULT_SOURCE_LAST: Final = "last"
LOUDNESS_KEEP: Final = "keep"
LOUDNESS_ON: Final = "on"
LOUDNESS_OFF: Final = "off"
ZONE_DEFAULT_KEYS: Final = (
    CONF_DEFAULT_SOURCE,
    CONF_DEFAULT_BASS,
    CONF_DEFAULT_TREBLE,
    CONF_DEFAULT_BALANCE,
    CONF_DEFAULT_TURN_ON_VOLUME,
    CONF_DEFAULT_LOUDNESS,
)

# --- source pictures and locks ---------------------------------------------
CONF_PICTURE_FILE: Final = "picture_file"  # stored upload, relative to the storage dir
CONF_PICTURE_UPLOAD: Final = "picture_upload"
CONF_PICTURE_REMOVE: Final = "picture_remove"
CONF_LOCK_ENABLED: Final = "lock_enabled"
CONF_LOCK_ZONES: Final = "lock_zones"
CONF_RELOCK_TIME: Final = "relock_time"
CONF_MIN_UNLOCK: Final = "min_unlock_minutes"
PICTURE_DIR: Final = "rnetgate"  # below the HA config directory

# --- notifications and events ----------------------------------------------
CONF_NOTIFY_BOOT_ERROR: Final = "notify_boot_error"
EVENT_BOOT_ERROR: Final = "rnetgate_boot_error"

SERVICE_APPLY_DEFAULTS: Final = "apply_defaults"
SERVICE_SAVE_DEFAULTS: Final = "save_defaults"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"
ATTR_POWER_ON: Final = "power_on"
