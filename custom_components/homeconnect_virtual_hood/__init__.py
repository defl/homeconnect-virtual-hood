"""Home Connect Virtual Hood: let a Home Connect hob's hood keys drive any fan and light."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    CONF_HOST,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_ON,
    Platform,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util.percentage import (
    percentage_to_ranged_value,
    ranged_value_to_percentage,
)

from .const import (
    CONF_AUTOMATIC_LEVEL,
    CONF_DEVICE_ID,
    CONF_FAN_ENTITY,
    CONF_FAN_LEVELS,
    CONF_IV,
    CONF_LIGHT_ENTITY,
    CONF_PSK,
    DEFAULT_AUTOMATIC_LEVEL,
    DEFAULT_FAN_LEVELS,
    DEVICE_NAME,
    DOMAIN,
)
from .hood import HoodCommand, HoodLink, VirtualHood

_LOGGER = logging.getLogger(__name__)
PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR]


@dataclass
class RuntimeData:
    link: HoodLink
    fan_entity: str
    light_entity: str | None
    fan_levels: int
    signal: str = field(default="")


type VirtualHoodConfigEntry = ConfigEntry[RuntimeData]


def _setting(entry: ConfigEntry, key: str, default=None):  # noqa: ANN001, ANN202
    return entry.options.get(key, entry.data.get(key, default))


def fan_level(state: State | None, levels: int) -> int:
    """Map a Home Assistant fan state onto hob levels 0..levels."""
    if state is None or state.state != STATE_ON:
        return 0
    pct = state.attributes.get("percentage")
    if not pct:
        return levels if pct is None else 0
    return max(1, min(levels, math.ceil(percentage_to_ranged_value((1, levels), pct))))


def light_on(state: State | None) -> bool:
    return state is not None and state.state == STATE_ON


async def async_setup_entry(hass: HomeAssistant, entry: VirtualHoodConfigEntry) -> bool:
    fan_entity: str = _setting(entry, CONF_FAN_ENTITY)
    light_entity: str | None = _setting(entry, CONF_LIGHT_ENTITY) or None
    levels = int(_setting(entry, CONF_FAN_LEVELS, DEFAULT_FAN_LEVELS))
    automatic_level = int(_setting(entry, CONF_AUTOMATIC_LEVEL, DEFAULT_AUTOMATIC_LEVEL))

    hood = VirtualHood(levels, has_light=light_entity is not None)
    hood.sync(level=fan_level(hass.states.get(fan_entity), levels),
              light=light_on(hass.states.get(light_entity)) if light_entity else None)
    signal = f"{DOMAIN}_{entry.entry_id}_connection"

    async def on_command(command: HoodCommand) -> None:
        if command.fan_level is not None:
            if command.fan_level == 0:
                await hass.services.async_call("fan", SERVICE_TURN_OFF, {ATTR_ENTITY_ID: fan_entity}, blocking=True)
            else:
                pct = ranged_value_to_percentage((1, levels), command.fan_level)
                await hass.services.async_call(
                    "fan", SERVICE_TURN_ON, {ATTR_ENTITY_ID: fan_entity, "percentage": pct}, blocking=True
                )
        if command.light is not None and light_entity:
            await hass.services.async_call(
                "homeassistant",
                SERVICE_TURN_ON if command.light else SERVICE_TURN_OFF,
                {ATTR_ENTITY_ID: light_entity},
                blocking=True,
            )
        _LOGGER.debug("Hob command %s applied", command)

    @callback
    def on_connection_change(connected: bool) -> None:  # noqa: FBT001
        async_dispatcher_send(hass, signal, connected)

    link = HoodLink(
        entry.data[CONF_HOST],
        entry.data[CONF_PSK],
        entry.data[CONF_IV],
        hood,
        on_command,
        device_id=entry.data[CONF_DEVICE_ID],
        device_name=DEVICE_NAME,
        automatic_level=min(automatic_level, levels),
        aiohttp_session=async_get_clientsession(hass),
        on_connection_change=on_connection_change,
        logger=_LOGGER,
    )
    entry.runtime_data = RuntimeData(link, fan_entity, light_entity, levels, signal)

    @callback
    def on_state_change(event: Event[EventStateChangedData]) -> None:
        new = event.data["new_state"]
        if event.data["entity_id"] == fan_entity:
            changes = hood.sync(level=fan_level(new, levels))
        else:
            changes = hood.sync(light=light_on(new))
        if changes:
            entry.async_create_background_task(hass, link.notify(changes), f"{DOMAIN} notify")

    watched = [fan_entity] + ([light_entity] if light_entity else [])
    entry.async_on_unload(async_track_state_change_event(hass, watched, on_state_change))
    entry.async_create_background_task(hass, link.run(), f"{DOMAIN} link {entry.data[CONF_HOST]}")
    entry.async_on_unload(entry.add_update_listener(_reload_on_update))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _reload_on_update(hass: HomeAssistant, entry: VirtualHoodConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: VirtualHoodConfigEntry) -> bool:
    await entry.runtime_data.link.stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
