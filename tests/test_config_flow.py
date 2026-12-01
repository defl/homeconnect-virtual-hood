"""Tests for the reconfigure step of the config flow (no Home Assistant needed).

The few Home Assistant names config_flow.py uses are stubbed below with the behaviour the
flow relies on: unique-id clash aborts, and update-reload-and-abort merging data_updates.
"""

import asyncio
import base64
import importlib
import sys
import types
from pathlib import Path

import pytest

PKG_DIR = Path(__file__).parents[1] / "custom_components" / "homeconnect_virtual_hood"


class AbortFlow(Exception):  # noqa: N818 - mirrors homeassistant.data_entry_flow.AbortFlow
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class FakeEntry:
    def __init__(self, entry_id, unique_id, title, data):
        self.entry_id = entry_id
        self.unique_id = unique_id
        self.title = title
        self.data = dict(data)
        self.options = {}
        self.reloaded = False


class FakeConfigFlow:
    def __init_subclass__(cls, **kwargs):
        kwargs.pop("domain", None)
        super().__init_subclass__(**kwargs)

    def __init__(self, entries, reconfigure_entry=None):
        self._entries = entries
        self._reconfigure_entry = reconfigure_entry
        self.unique_id = None

    def _get_reconfigure_entry(self):
        return self._reconfigure_entry

    async def async_set_unique_id(self, unique_id):
        self.unique_id = unique_id

    def _abort_if_unique_id_configured(self):
        if any(e.unique_id == self.unique_id for e in self._entries):
            raise AbortFlow("already_configured")

    def async_show_form(self, *, step_id, data_schema, errors=None, description_placeholders=None):
        return {
            "type": "form",
            "step_id": step_id,
            "data_schema": data_schema,
            "errors": errors or {},
            "description_placeholders": description_placeholders,
        }

    def async_create_entry(self, *, title, data):
        return {"type": "create_entry", "title": title, "data": data}

    def async_update_reload_and_abort(self, entry, *, unique_id, title, data_updates):
        entry.unique_id = unique_id
        entry.title = title
        entry.data = {**entry.data, **data_updates}
        entry.reloaded = True
        return {"type": "abort", "reason": "reconfigure_successful"}


def _install_ha_stubs():
    def module(name, **attrs):
        mod = types.ModuleType(name)
        mod.__dict__.update(attrs)
        sys.modules[name] = mod
        return mod

    anything = lambda *a, **k: object()  # noqa: E731 - selectors only need to be constructible
    selector = module(
        "homeassistant.helpers.selector",
        NumberSelector=anything,
        NumberSelectorConfig=anything,
        NumberSelectorMode=types.SimpleNamespace(BOX="box"),
        EntitySelector=anything,
        EntitySelectorConfig=anything,
        TextSelector=anything,
        TextSelectorConfig=anything,
        TextSelectorType=types.SimpleNamespace(PASSWORD="password"),
    )
    module("homeassistant")
    module("homeassistant.helpers", selector=selector)
    module("homeassistant.const", CONF_HOST="host")
    module("homeassistant.core", callback=lambda f: f)
    module(
        "homeassistant.config_entries",
        ConfigEntry=FakeEntry,
        ConfigFlow=FakeConfigFlow,
        ConfigFlowResult=dict,
        OptionsFlow=object,
    )
    # the integration package, without running its __init__ (which needs the real Home Assistant)
    pkg = types.ModuleType("homeconnect_virtual_hood")
    pkg.__path__ = [str(PKG_DIR)]
    sys.modules["homeconnect_virtual_hood"] = pkg


@pytest.fixture(scope="module")
def config_flow():
    saved = {k: v for k, v in sys.modules.items() if k == "homeassistant" or k.startswith(("homeassistant.", "homeconnect_virtual_hood"))}
    _install_ha_stubs()
    try:
        yield importlib.import_module("homeconnect_virtual_hood.config_flow")
    finally:
        for name in [k for k in sys.modules if k == "homeassistant" or k.startswith(("homeassistant.", "homeconnect_virtual_hood"))]:
            del sys.modules[name]
        sys.modules.update(saved)


PSK = base64.urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
IV = base64.urlsafe_b64encode(bytes(range(16))).decode().rstrip("=")
NEW_PSK = base64.urlsafe_b64encode(bytes(range(1, 33))).decode()
NEW_IV = base64.urlsafe_b64encode(bytes(range(1, 17))).decode()


def make_entry(host="192.168.6.40", device_id="dmhood0001"):
    return FakeEntry(
        "e1",
        f"{host}-{device_id}",
        f"Virtual hood ({host})",
        {"host": host, "psk": PSK, "iv": IV, "device_id": device_id, "fan_entity": "fan.hood", "fan_levels": 3},
    )


def reconfigure(config_flow, entry, user_input, others=()):
    flow = config_flow.VirtualHoodConfigFlow([entry, *others], reconfigure_entry=entry)
    return asyncio.run(flow.async_step_reconfigure(user_input))


class TestReconfigure:
    def test_form_prefills_host_and_shows_hood_id(self, config_flow):
        result = reconfigure(config_flow, make_entry(), None)
        assert result["type"] == "form"
        assert result["step_id"] == "reconfigure"
        assert result["description_placeholders"] == {"device_id": "dmhood0001"}
        keys = {str(k): k for k in result["data_schema"].schema}
        assert set(keys) == {"host", "psk", "iv"}  # the hood ID cannot be changed here
        assert keys["host"].default() == "192.168.6.40"

    def test_new_host_keeps_key_iv_and_hood_id(self, config_flow):
        entry = make_entry()
        result = reconfigure(config_flow, entry, {"host": " cooktop.mcmansion.lan ", "psk": "", "iv": ""})
        assert result == {"type": "abort", "reason": "reconfigure_successful"}
        assert entry.reloaded
        assert entry.data["host"] == "cooktop.mcmansion.lan"
        assert (entry.data["psk"], entry.data["iv"], entry.data["device_id"]) == (PSK, IV, "dmhood0001")
        assert entry.data["fan_entity"] == "fan.hood"
        assert entry.unique_id == "cooktop.mcmansion.lan-dmhood0001"
        assert entry.title == "Virtual hood (cooktop.mcmansion.lan)"

    def test_omitted_secrets_keep_stored_values(self, config_flow):
        entry = make_entry()
        reconfigure(config_flow, entry, {"host": "cooktop.mcmansion.lan"})
        assert (entry.data["psk"], entry.data["iv"]) == (PSK, IV)

    def test_new_key_and_iv_are_stored(self, config_flow):
        entry = make_entry()
        reconfigure(config_flow, entry, {"host": "192.168.6.40", "psk": NEW_PSK, "iv": NEW_IV})
        assert (entry.data["psk"], entry.data["iv"]) == (NEW_PSK, NEW_IV)
        assert entry.unique_id == "192.168.6.40-dmhood0001"  # same host: no clash with itself

    @pytest.mark.parametrize(
        ("user_input", "errors"),
        [
            ({"host": "h", "psk": "c2hvcnQ", "iv": ""}, {"psk": "invalid_psk"}),
            ({"host": "h", "psk": "", "iv": "!!not base64!!"}, {"iv": "invalid_iv"}),
            ({"host": "h", "iv": PSK}, {"iv": "invalid_iv"}),  # a 32-byte value is not an IV
        ],
    )
    def test_bad_key_or_iv_is_rejected(self, config_flow, user_input, errors):
        entry = make_entry()
        result = reconfigure(config_flow, entry, user_input)
        assert result["type"] == "form"
        assert result["errors"] == errors
        assert not entry.reloaded
        assert entry.data["host"] == "192.168.6.40"
        # the form keeps what was typed for the host
        keys = {str(k): k for k in result["data_schema"].schema}
        assert keys["host"].default() == "h"

    def test_clash_with_another_entry_aborts(self, config_flow):
        entry = make_entry()
        other = make_entry(host="cooktop.mcmansion.lan")
        other.entry_id = "e2"
        with pytest.raises(AbortFlow, match="already_configured"):
            reconfigure(config_flow, entry, {"host": "cooktop.mcmansion.lan"}, others=[other])
        assert not entry.reloaded
        assert entry.data["host"] == "192.168.6.40"
