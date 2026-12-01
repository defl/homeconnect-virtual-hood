"""Config flow for Home Connect Virtual Hood."""

from __future__ import annotations

import base64
import binascii
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_AUTOMATIC_LEVEL,
    CONF_DEVICE_ID,
    CONF_FAN_ENTITY,
    CONF_FAN_LEVELS,
    CONF_IV,
    CONF_LIGHT_ENTITY,
    CONF_PSK,
    DEFAULT_AUTOMATIC_LEVEL,
    DEFAULT_DEVICE_ID,
    DEFAULT_FAN_LEVELS,
    DOMAIN,
)

_LEVELS = selector.NumberSelector(
    selector.NumberSelectorConfig(min=1, max=5, step=1, mode=selector.NumberSelectorMode.BOX)
)
_FAN = selector.EntitySelector(selector.EntitySelectorConfig(domain="fan"))
_LIGHT = selector.EntitySelector(selector.EntitySelectorConfig(domain=["light", "switch"]))
_SECRET = selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))


def _b64_len(value: str) -> int | None:
    try:
        return len(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
    except (binascii.Error, ValueError):
        return None


def _entity_schema(defaults: dict[str, Any]) -> dict:
    light = defaults.get(CONF_LIGHT_ENTITY)
    return {
        vol.Required(CONF_FAN_ENTITY, default=defaults.get(CONF_FAN_ENTITY, vol.UNDEFINED)): _FAN,
        vol.Optional(CONF_LIGHT_ENTITY, description={"suggested_value": light} if light else None): _LIGHT,
        vol.Required(CONF_FAN_LEVELS, default=defaults.get(CONF_FAN_LEVELS, DEFAULT_FAN_LEVELS)): _LEVELS,
        vol.Required(
            CONF_AUTOMATIC_LEVEL, default=defaults.get(CONF_AUTOMATIC_LEVEL, DEFAULT_AUTOMATIC_LEVEL)
        ): _LEVELS,
    }


def _normalise(user_input: dict[str, Any]) -> dict[str, Any]:
    out = dict(user_input)
    for key in (CONF_FAN_LEVELS, CONF_AUTOMATIC_LEVEL):
        if key in out:
            out[key] = int(out[key])
    out[CONF_AUTOMATIC_LEVEL] = min(out.get(CONF_AUTOMATIC_LEVEL, 1), out.get(CONF_FAN_LEVELS, 5))
    return out


class VirtualHoodConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = _normalise(user_input)
            if _b64_len(user_input[CONF_PSK]) != 32:  # noqa: PLR2004
                errors[CONF_PSK] = "invalid_psk"
            elif _b64_len(user_input[CONF_IV]) != 16:  # noqa: PLR2004
                errors[CONF_IV] = "invalid_iv"
            else:
                await self.async_set_unique_id(f"{user_input[CONF_HOST]}-{user_input[CONF_DEVICE_ID]}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=f"Virtual hood ({user_input[CONF_HOST]})", data=user_input)

        schema = vol.Schema(
            {
                vol.Required(CONF_HOST): str,
                vol.Required(CONF_PSK): _SECRET,
                vol.Required(CONF_IV): _SECRET,
                vol.Required(CONF_DEVICE_ID, default=DEFAULT_DEVICE_ID): str,
                **_entity_schema(user_input or {}),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change the hob's address (and optionally its key/IV) on an existing entry.

        The hood ID stays fixed: the hob is bound to the hood ID it first paired with,
        so changing it here would break pairing.
        """
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = str(user_input[CONF_HOST]).strip()
            updates: dict[str, Any] = {CONF_HOST: host}
            for key, size, error in ((CONF_PSK, 32, "invalid_psk"), (CONF_IV, 16, "invalid_iv")):
                value = (user_input.get(key) or "").strip()
                if not value:
                    continue  # blank keeps the stored value
                if _b64_len(value) != size:
                    errors[key] = error
                    break
                updates[key] = value
            if not errors:
                unique_id = f"{host}-{entry.data[CONF_DEVICE_ID]}"
                if unique_id != entry.unique_id:
                    await self.async_set_unique_id(unique_id)
                    self._abort_if_unique_id_configured()
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=unique_id,
                    title=f"Virtual hood ({host})",
                    data_updates=updates,
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=(user_input or entry.data).get(CONF_HOST, vol.UNDEFINED)): str,
                vol.Optional(CONF_PSK): _SECRET,
                vol.Optional(CONF_IV): _SECRET,
            }
        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=schema,
            errors=errors,
            description_placeholders={"device_id": entry.data[CONF_DEVICE_ID]},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:  # noqa: ARG004
        return VirtualHoodOptionsFlow()


class VirtualHoodOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            data = _normalise(user_input)
            data.setdefault(CONF_LIGHT_ENTITY, "")
            return self.async_create_entry(data=data)
        current = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(step_id="init", data_schema=vol.Schema(_entity_schema(current)))
