"""Connectivity sensor: is the virtual hood connected to the hob."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import CONF_HOST, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import VirtualHoodConfigEntry
from .const import DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: VirtualHoodConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([HobLinkSensor(entry)])


class HobLinkSensor(BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "hob_link"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, entry: VirtualHoodConfigEntry) -> None:
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_hob_link"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Virtual hood",
            manufacturer="Home Connect Virtual Hood",
            model="Virtual hood",
            configuration_url=f"http://{entry.data[CONF_HOST]}/",
        )
        self._attr_extra_state_attributes = {
            "fan_entity": entry.runtime_data.fan_entity,
            "light_entity": entry.runtime_data.light_entity,
            "fan_levels": entry.runtime_data.fan_levels,
        }

    @property
    def is_on(self) -> bool:
        return self._entry.runtime_data.link.connected

    async def async_added_to_hass(self) -> None:
        @callback
        def changed(_connected: bool) -> None:  # noqa: FBT001
            self.async_write_ha_state()

        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._entry.runtime_data.signal, changed)
        )
