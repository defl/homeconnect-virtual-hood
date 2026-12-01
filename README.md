# Home Connect Virtual Hood

A Home Assistant integration that pairs with a Home Connect hob as its **hood**, so that the
hob's *hood control* and *hood light* keys drive any fan and light in Home Assistant.

The use case: a Bosch, Siemens, Neff or Gaggenau hob with hood control (Bosch calls it
"Hood Control", Siemens "cookConnect"), and a ventilation fan that is not a Home Connect hood.
Examples are an inline or remote blower, or an exhaust fan on ESPHome. Without a paired hood,
those keys only give an error beep. With this integration, they work:

| On the hob | In Home Assistant |
|---|---|
| Hood control, level 1..N | `fan.turn_on` at that speed |
| Hood control, off | `fan.turn_off` |
| Hood control, Automatic | `fan.turn_on` at a configured speed |
| Hood light | the light (or switch) toggles |

The link works in both directions. When the fan or light changes in Home Assistant, the
hob's hood display follows.

## How it works

A Home Connect hob runs a local websocket (`ws://<hob>/homeconnect`), encrypted with a
per-appliance AES key. Its hood connects to that socket **as a client** and announces itself
as `deviceType: "Hood"`. The hob then asks the hood for its services, its feature
description and its current values. After that it sends commands as `POST /ro/values`
writes:

```
fan level 2   [{"uid":256,"value":55307},{"uid":55308,"value":2},{"uid":55305,"value":0}]
fan off       [{"uid":539,"value":1}]
automatic     [{"uid":256,"value":55296}]
light on      [{"uid":53253,"value":true}]
```

The hob is strict about the feature description. Each hood feature has to be described with
its correct parent list, or the hob refuses the matching key or drops the hood after
discovery. The details are in [`hood.py`](custom_components/homeconnect_virtual_hood/hood.py).
The protocol was worked out on a Bosch NIT8660UC hob (firmware 2.17.1).

This builds on [homeconnect-websocket](https://github.com/chris-mc1/homeconnect_websocket)
by chris-mc1, which implements the transport.

## Requirements

- A Home Connect hob with hood control that is on your network.
- The hob's **AES key and IV**. These are per appliance and come from its Home Connect
  profile; download it with
  [homeconnect-profile-downloader](https://github.com/bruestel/homeconnect-profile-downloader).
  The ZIP for the hob holds `<haId>.json` with `key` and `iv`. Hobs that use TLS instead of
  AES (no `iv`) are not supported yet.
- The hob must not already be paired with a real hood.

## Install

In Home Assistant 2026.11 or later, open **Settings → Marketplace**, add
`https://github.com/defl/homeconnect-virtual-hood` as a custom repository (type
*Integration*), install it, and restart. On older versions, do the same in HACS.

Then go to **Settings → Devices & services → Add integration → Home Connect Virtual Hood**.

| Field | |
|---|---|
| Hob address | IP or host name of the hob. A host name (a DHCP reservation or local DNS name) survives a router reboot |
| Hob key / IV | `key` and `iv` from the profile JSON |
| Hood ID | the ID this hood announces; leave the default unless you know better |
| Fan | the fan entity the hood keys drive |
| Light | optional; the light or switch the hood-light key toggles |
| Fan speeds | how many speeds the fan has. The hob's hood control shows this many levels |
| Speed for Automatic | the speed used when the hob selects Automatic |

On first connect the hob registers the virtual hood, and its hood settings appear in the hob
menu. Set *hood control* to automatic or manual there, as for a real hood.

## Things to know

- **The hob keeps the first hood ID it paired with.** If you change *Hood ID* later, the hob
  ignores the new one. To pair a different ID, reset the hob's Home Connect settings.
- **Hob moved to a new address?** Open the integration entry and choose *Reconfigure* to change
  the hob address. Leave the key and IV blank to keep them; the Hood ID stays as it is, so the
  hob keeps its pairing. While the hob is unreachable the integration logs a warning once per
  outage, and an info line when the link is back.
- **Only one hood session at a time.** Do not run a second instance against the same hob.
- The hood-control display on the hob goes dark a few seconds after you select a level. That
  is the hob closing its menu. The fan keeps running.
- The integration exposes a *Hob link* connectivity sensor. It is on while the hob is
  connected.

## Development

```
pip install "homeconnect-websocket>=1.5.4" pytest
pytest
```

The tests cover the protocol mapping and need no Home Assistant.

## License

MIT
