# Visonic Proxy Add-on

**English** | [Español](https://github.com/ShaneGooseman/visonic_proxy/blob/main/DOCS.es.md) · *Last synced: 1.4.8*

Proxy for Visonic PowerMaster (10 / 30) panels with a PowerLink 3.1 module, so
Home Assistant and the Visonic mobile app (PowerManage) can work simultaneously.

## Which port and mode should I use?

| Home Assistant integration | `websocket.enabled` | Port for HA integration |
|---|---|---|
| **Visonic Alarm Panel (recommended fork)** (`ShaneGooseman/visonic`) | `false` (Off) | **`5002`** (Socket TCP) |
| **Visonic Alarm Panel** (`davesmeghead/visonic`) | `false` (Off) | **`5002`** (Socket TCP) |
| **Visonic Powerlink** (`msp1974/visonic_powerlink`) | `true` (On) | **`8082`** (WebSocket) |

> Ports **`5001`**, **`8442`** and **`8443`** are exclusively for the physical
> Visonic alarm panel (PowerLink 3.1). Do not enter them in your Home Assistant
> integration.
>
> The add-on ships with `websocket.enabled: true`; in that default only port
> `8082` is open for Home Assistant. Turn it **off** to use socket mode.

## Quick setup for socket mode (recommended)

1. In the **Configuration** tab, turn **off** `websocket.enabled`.
2. Save and restart the add-on.
3. In the Visonic integration in Home Assistant, choose **Ethernet**, enter your
   Home Assistant IP address and port **`5002`**.

## Quick setup for WebSocket mode

1. In the **Configuration** tab, turn **on** `websocket.enabled`.
2. Enable `websocket.ssl` and set a strong `websocket.auth_key` if port `8082`
   is reachable from outside the add-on.
3. Save and restart, then connect `msp1974/visonic_powerlink` to port **`8082`**
   using the same `auth_key`.

## Before Home Assistant can connect

The panel must send its PowerLink traffic to this add-on (`IP RCVR 2`, reporting
`all *backup`) and must be blocked from reaching PowerManage directly. Both steps
are required; see the installation guide for the exact panel options.

## Full documentation

- Installation, panel configuration and troubleshooting: <https://github.com/ShaneGooseman/visonic_proxy/blob/main/docs/install.md>
- Architecture and message flow: <https://github.com/ShaneGooseman/visonic_proxy/blob/main/docs/architecture.md>
- PIR camera images and *on demand* video: <https://github.com/ShaneGooseman/visonic_proxy/blob/main/docs/camera-video.md>
- WebSocket API: <https://github.com/ShaneGooseman/visonic_proxy/blob/main/docs/websocket-api.md>
- Why this fork, with evidence: <https://github.com/ShaneGooseman/visonic_proxy/blob/main/docs/fork-changes.md>
