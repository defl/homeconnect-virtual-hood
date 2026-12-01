"""The hood side of the Home Connect hob-to-hood link, with no Home Assistant dependency.

A Home Connect hob with hood control talks to its hood over the hob's own local websocket.
The hood connects as a client and announces ``deviceType: "Hood"`` in the handshake. The
hob then asks it three questions:

- ``GET /ci/services``
- ``GET /ro/allDescriptionChanges``: which hood features exist, as a delta
- ``GET /ro/allMandatoryValues``: their current values

After that, the hob drives the hood with ``POST /ro/values`` writes. The hood is expected
to acknowledge each write and report its resulting state back with ``NOTIFY /ro/values``.

:class:`VirtualHood` holds the hood's state and turns hob writes into :class:`HoodCommand`
values. :class:`HoodLink` owns the websocket session and reconnects.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import aiohttp
from homeconnect_websocket.errors import HomeConnectError
from homeconnect_websocket.message import Action, Message
from homeconnect_websocket.session import ConnectionState, HCSession

_LOGGER = logging.getLogger(__name__)

# Root lists of the hob's object model. Description entries hang off these.
ROOT = 0
STATUS_LIST = 258
SETTING_LIST = 259
OPTION_LIST = 262
PROGRAM_GROUP = 263

# Hood UIDs (BSH Common / Cooking.Common.Hood, as used by Bosch and Siemens hoods).
UID_FAN_ACTIVE_PROGRAM = 256
UID_SELECTED_PROGRAM = 257
UID_POWER_STATE = 539  # 1 Off, 2 On
UID_OPERATION_STATE = 552  # 0 Inactive, 3 Run
UID_PROGRAM_PROGRESS = 542
UID_REMAINING_TIME = 528
UID_LIGHTING = 53253
UID_LIGHTING_BRIGHTNESS = 53254
UID_VENTING_LEVEL = 55308
UID_INTENSIVE_LEVEL = 55305
PROGRAM_AUTOMATIC = 55296
PROGRAM_DELAYED_SHUT_OFF = 55301
PROGRAM_INTERVAL = 55306
PROGRAM_VENTING = 55307
PROGRAMS = (PROGRAM_AUTOMATIC, PROGRAM_DELAYED_SHUT_OFF, PROGRAM_INTERVAL, PROGRAM_VENTING)

POWER_OFF = 1
POWER_ON = 2
OPERATION_INACTIVE = 0
OPERATION_RUN = 3

# Identity a hob sees for this hood. The values are those of a Siemens LC91KLT60; whether
# the hob checks them is unknown, so they are kept as observed working.
HOOD_INFO: dict[str, Any] = {
    "eNumber": "LC91KLT60/06",
    "brand": "SIEMENS",
    "vib": "LC91KLT60",
    "haVersion": "8.1",
    "swVersion": "5.21.0.4",
    "hwVersion": "1.0.0.1",
    "deviceType": "Hood",
    "deviceInfo": "",
    "customerIndex": "06",
    "fdString": "0608",
    "wifiInterfaces": 1,
}

SERVICES = [
    {"service": "ci", "version": 2},
    {"service": "ei", "version": 2},
    {"service": "ro", "version": 1},
    {"service": "ni", "version": 1},
]


@dataclass(frozen=True)
class HoodCommand:
    """What the hob asked the hood to do.

    ``fan_level`` is 0 for off, else 1..levels. ``light`` is None when unchanged.
    ``automatic`` is True when the hob selected the Automatic program.
    """

    fan_level: int | None = None
    light: bool | None = None
    automatic: bool = False


class VirtualHood:
    """State and protocol mapping of one virtual hood."""

    def __init__(self, fan_levels: int, *, has_light: bool = True) -> None:
        if not 1 <= fan_levels <= 5:  # noqa: PLR2004
            msg = f"fan_levels must be 1..5, got {fan_levels}"
            raise ValueError(msg)
        self.fan_levels = fan_levels
        self.has_light = has_light
        self.level = 0
        self.light = False
        self.program = 0

    def description(self) -> list[dict[str, Any]]:
        """``/ro/allDescriptionChanges`` answer.

        Every hood-control feature has to be present with its correct parent, or the hob
        refuses the matching key (fail beep) or withdraws the hood after discovery. Entries
        carry no ``value``.
        """
        rw = {"available": True, "access": "READWRITE"}
        desc: list[dict[str, Any]] = [
            {"uid": UID_POWER_STATE, "parentUID": SETTING_LIST, **rw},
            {"uid": UID_OPERATION_STATE, "parentUID": STATUS_LIST, "available": True, "access": "READ"},
            *(
                {"uid": p, "parentUID": PROGRAM_GROUP, "available": True, "execution": "STARTONLY"}
                for p in (PROGRAM_VENTING, PROGRAM_AUTOMATIC, PROGRAM_DELAYED_SHUT_OFF, PROGRAM_INTERVAL)
            ),
            {"uid": UID_VENTING_LEVEL, "parentUID": OPTION_LIST, **rw, "min": 0, "max": self.fan_levels},
            {"uid": UID_INTENSIVE_LEVEL, "parentUID": OPTION_LIST, **rw, "min": 0, "max": 0},
            {"uid": UID_REMAINING_TIME, "parentUID": OPTION_LIST, "available": True, "access": "READ"},
            {"uid": UID_PROGRAM_PROGRESS, "parentUID": OPTION_LIST, "available": True, "access": "READ"},
            {"uid": UID_FAN_ACTIVE_PROGRAM, "parentUID": ROOT, **rw},
            {"uid": UID_SELECTED_PROGRAM, "parentUID": ROOT, "available": True, "access": "READ"},
        ]
        if self.has_light:
            desc += [
                {"uid": UID_LIGHTING, "parentUID": SETTING_LIST, **rw},
                {"uid": UID_LIGHTING_BRIGHTNESS, "parentUID": SETTING_LIST, **rw, "min": 1, "max": 100},
            ]
        return desc

    def values(self) -> list[dict[str, Any]]:
        """``/ro/allMandatoryValues`` answer: the full current state."""
        running = self.level > 0
        vals: list[dict[str, Any]] = [
            {"uid": 5, "value": True},
            {"uid": 523, "value": True},
            {"uid": 517, "value": True},
            {"uid": UID_OPERATION_STATE, "value": OPERATION_RUN if running else OPERATION_INACTIVE},
            {"uid": UID_POWER_STATE, "value": POWER_ON if running else POWER_OFF},
            {"uid": UID_REMAINING_TIME, "value": 0},
            {"uid": UID_VENTING_LEVEL, "value": self.level},
            {"uid": UID_INTENSIVE_LEVEL, "value": 0},
            {"uid": UID_FAN_ACTIVE_PROGRAM, "value": self.program if running else 0},
            {"uid": UID_SELECTED_PROGRAM, "value": 0},
        ]
        if self.has_light:
            vals += [
                {"uid": UID_LIGHTING, "value": self.light},
                {"uid": UID_LIGHTING_BRIGHTNESS, "value": 100.0},
            ]
        return vals

    def _fan_values(self) -> list[dict[str, Any]]:
        running = self.level > 0
        return [
            {"uid": UID_FAN_ACTIVE_PROGRAM, "value": self.program if running else 0},
            {"uid": UID_VENTING_LEVEL, "value": self.level},
            {"uid": UID_INTENSIVE_LEVEL, "value": 0},
            {"uid": UID_POWER_STATE, "value": POWER_ON if running else POWER_OFF},
            {"uid": UID_OPERATION_STATE, "value": OPERATION_RUN if running else OPERATION_INACTIVE},
        ]

    def apply_write(self, writes: list[dict[str, Any]], automatic_level: int) -> HoodCommand | None:
        """Apply a hob ``POST /ro/values`` and return what the hood should do, if anything."""
        w = {d["uid"]: d.get("value") for d in writes if isinstance(d, dict) and "uid" in d}
        light = None
        if UID_LIGHTING in w and self.has_light:
            light = bool(w[UID_LIGHTING])
            self.light = light

        level = None
        automatic = False
        if w.get(UID_POWER_STATE) == POWER_OFF or w.get(UID_FAN_ACTIVE_PROGRAM) == 0:
            level = 0
        elif w.get(UID_FAN_ACTIVE_PROGRAM) == PROGRAM_AUTOMATIC:
            level, automatic = automatic_level, True
        elif w.get(UID_FAN_ACTIVE_PROGRAM) in PROGRAMS or UID_VENTING_LEVEL in w:
            requested = int(w.get(UID_VENTING_LEVEL, self.level or 1) or 0)
            if w.get(UID_INTENSIVE_LEVEL):
                requested = self.fan_levels  # boost, if a hob ever sends it: top speed
            level = max(0, min(self.fan_levels, requested))
        elif w.get(UID_POWER_STATE) == POWER_ON:
            level = self.level or 1

        if level is not None:
            self.level = level
            self.program = (PROGRAM_AUTOMATIC if automatic else PROGRAM_VENTING) if level else 0
        if level is None and light is None:
            return None
        return HoodCommand(fan_level=level, light=light, automatic=automatic)

    def report_after_write(self, command: HoodCommand) -> list[dict[str, Any]]:
        """State a real hood reports after obeying ``command``."""
        out: list[dict[str, Any]] = []
        if command.fan_level is not None:
            out += self._fan_values()
        if command.light is not None:
            out.append({"uid": UID_LIGHTING, "value": self.light})
        return out

    def sync(self, *, level: int | None = None, light: bool | None = None) -> list[dict[str, Any]]:
        """Adopt state changed outside the hob (Home Assistant); return what changed."""
        out: list[dict[str, Any]] = []
        if level is not None and level != self.level:
            self.level = max(0, min(self.fan_levels, level))
            if self.level and not self.program:
                self.program = PROGRAM_VENTING
            out += self._fan_values()
        if light is not None and self.has_light and light != self.light:
            self.light = light
            out.append({"uid": UID_LIGHTING, "value": light})
        return out


class _HoodSession(HCSession):
    """HCSession that answers the hob's handshake as a hood instead of an app."""

    async def send(self, message: Message) -> None:
        if message.resource == "/ei/initialValues" and message.action == Action.RESPONSE:
            for d in message.data if isinstance(message.data, list) else [message.data]:
                if isinstance(d, dict) and "deviceType" in d:
                    d["deviceType"] = "Hood"
        await super().send(message)


CommandHandler = Callable[[HoodCommand], Awaitable[None]]


class HoodLink:
    """Keeps one virtual hood connected to a hob, reconnecting with backoff."""

    def __init__(  # noqa: PLR0913
        self,
        host: str,
        psk64: str,
        iv64: str,
        hood: VirtualHood,
        on_command: CommandHandler,
        *,
        device_id: str,
        device_name: str = "virtual-hood",
        automatic_level: int = 2,
        aiohttp_session: aiohttp.ClientSession | None = None,
        on_connection_change: Callable[[bool], None] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.host = host
        self.hood = hood
        self._psk64 = psk64
        self._iv64 = iv64
        self._on_command = on_command
        self._device_id = device_id
        self._device_name = device_name
        self._automatic_level = automatic_level
        self._http = aiohttp_session
        self._on_connection_change = on_connection_change
        self._log = logger or _LOGGER
        self._session: _HoodSession | None = None
        self._lost = asyncio.Event()
        self._stopping = False
        self.connected = False

    def _set_connected(self, value: bool) -> None:  # noqa: FBT001
        if value != self.connected:
            self.connected = value
            if self._on_connection_change:
                self._on_connection_change(value)

    async def run(self) -> None:
        """Connect and stay connected until :meth:`stop`. Run as a background task."""
        backoff = 5.0
        # Warn once per outage (the first failure at startup, or after a working link);
        # repeats during backoff go to debug so the log is not flooded.
        outage_reported = False
        while not self._stopping:
            self._lost.clear()
            session = _HoodSession(
                self.host,
                self._device_name,
                self._device_id,
                self._psk64,
                self._iv64,
                self._handle,
                aiohttp_session=self._http,
                logger=self._log,
                connection_state_callback=self._state_changed,
            )
            self._session = session
            started = asyncio.get_running_loop().time()
            try:
                await asyncio.wait_for(session.connect(), timeout=60)
                if outage_reported:
                    self._log.info("Hob %s reachable again; connected as a hood", self.host)
                else:
                    self._log.info("Connected to hob %s as a hood", self.host)
                outage_reported = False
                self._set_connected(True)
                await self._lost.wait()
            except (TimeoutError, OSError, aiohttp.ClientError, HomeConnectError) as exc:
                if outage_reported:
                    self._log.debug("Hob %s not reachable: %r", self.host, exc)
                else:
                    self._log.warning(
                        "Hob %s not reachable: %r; retrying with backoff up to 120 s", self.host, exc
                    )
                    outage_reported = True
            except Exception:  # noqa: BLE001 - keep the link alive whatever the library raises
                self._log.exception("Unexpected error on hob link %s", self.host)
            finally:
                self._set_connected(False)
                self._session = None
                with contextlib.suppress(Exception):
                    await session.close()
            if self._stopping:
                break
            if asyncio.get_running_loop().time() - started > 120:  # noqa: PLR2004
                backoff = 5.0
            self._log.debug("Reconnecting to %s in %.0f s", self.host, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 120.0)

    async def stop(self) -> None:
        self._stopping = True
        self._lost.set()
        if self._session is not None:
            with contextlib.suppress(Exception):
                await self._session.close()

    async def _state_changed(self, state: ConnectionState) -> None:
        if state in (ConnectionState.ABNORMAL_CLOSURE, ConnectionState.CLOSED):
            self._lost.set()

    async def notify(self, changes: list[dict[str, Any]]) -> None:
        """Push state to the hob, if connected."""
        if not changes or self._session is None or not self.connected:
            return
        try:
            await self._session.send(Message(resource="/ro/values", action=Action.NOTIFY, data=changes))
        except Exception as exc:  # noqa: BLE001
            self._log.debug("Notify to hob failed: %r", exc)

    async def _handle(self, msg: Message) -> None:
        session = self._session
        if session is None:
            return
        if msg.action == Action.GET:
            answers = {
                "/ci/services": SERVICES,
                "/ci/info": [self._info()],
                "/iz/info": [self._info()],
                "/ro/allDescriptionChanges": self.hood.description(),
                "/ro/allMandatoryValues": self.hood.values(),
                "/ro/values": self.hood.values(),
            }
            if msg.resource in answers:
                await session.send(msg.responde(answers[msg.resource]))
            else:
                reply = msg.responde()
                reply.code = 404
                await session.send(reply)
            self._log.debug("Hob asked %s", msg.resource)
        elif msg.action == Action.POST:
            self._log.debug("Hob command %s %s", msg.resource, msg.data)
            await session.send(msg.responde())
            if msg.resource != "/ro/values":
                return
            command = self.hood.apply_write(msg.data or [], self._automatic_level)
            if command is None:
                return
            await self.notify(self.hood.report_after_write(command))
            try:
                await self._on_command(command)
            except Exception:
                self._log.exception("Handling hob command %s failed", command)

    def _info(self) -> dict[str, Any]:
        return {**HOOD_INFO, "deviceID": self._device_id}
