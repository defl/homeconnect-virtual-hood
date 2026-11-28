"""Constants for Home Connect Virtual Hood."""

from typing import Final

DOMAIN: Final = "homeconnect_virtual_hood"

CONF_PSK: Final = "psk"
CONF_IV: Final = "iv"
CONF_DEVICE_ID: Final = "device_id"
CONF_FAN_ENTITY: Final = "fan_entity"
CONF_LIGHT_ENTITY: Final = "light_entity"
CONF_FAN_LEVELS: Final = "fan_levels"
CONF_AUTOMATIC_LEVEL: Final = "automatic_level"

DEFAULT_FAN_LEVELS: Final = 3
DEFAULT_AUTOMATIC_LEVEL: Final = 2
DEFAULT_DEVICE_ID: Final = "virtualhood01"
DEVICE_NAME: Final = "virtual-hood"
