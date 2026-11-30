# Visonic Proxy

**English** | [Español](README.es.md) · *Last synced: 1.4.7*

A proxy for Visonic PowerMaster alarms with a **PowerLink 3.1** module, so the Visonic mobile app (PowerManage) and Home Assistant can talk to the same panel at the same time.

[![CI](https://github.com/ShaneGooseman/visonic_proxy/actions/workflows/ci.yml/badge.svg)](https://github.com/ShaneGooseman/visonic_proxy/actions/workflows/ci.yml)
![Version](https://img.shields.io/badge/version-1.4.7-blue)
![License](https://img.shields.io/badge/license-MIT-green)

> **Fork notice:** this repository is a fork of [`msp1974/visonic_proxy`](https://github.com/msp1974/visonic_proxy), originally created and authored by **Mark Parker (`@msp1974`)** (upstream commit `7946a4c`, `v1.1.2`). Original copyright and licence notices are preserved: MIT for the project ([LICENSE](LICENSE)), Apache-2.0 for `visonic_proxy/connections/httpserver/` ([NOTICE](NOTICE)).

## Why this fork

The upstream proxy works, but a panel is a single serial-ish resource with three peers of very different latency: the alarm on the LAN, Home Assistant on the LAN and PowerManage over the WAN. This fork rebuilds the flow around that fact:

- **Independent send pipeline per link** (`ALARM`, `VISONIC`, `ALARM_MONITOR`) plus fast-path ACKs, so WAN latency on the cloud no longer stalls the panel or Home Assistant.
- **Non-blocking arbitration** between the Visonic app and Home Assistant, with isolated `msg_id` sequences per link and CRC16 recalculation.
- **Protocol robustness**: TCP frame reassembly (PowerLink 3.1 and raw `0x0d..0x0a`), HELLO handling across reconnects, `TCP_NODELAY`, capped `ka_time`, graceful disconnect on shutdown, stale-link recovery after three ACK timeouts.
- **Security hardening**: 16 MiB request limit, `400`/`413` validation, path-traversal guard for camera images, constant-time token compare, redacted secrets, persistent TLS certificates with `0600` keys.
- **Quality gates**: 8 test suites (68 tests), Ruff, MyPy and a CI matrix on Python 3.12/3.13.

Full comparison and evidence: **[docs/fork-changes.md](docs/fork-changes.md)**.

## Compatibility

| Home Assistant integration | `websocket.enabled` | Port for HA |
| :--- | :--- | :--- |
| [Visonic Alarm Panel](https://github.com/ShaneGooseman/visonic) — socket mode, **recommended** (fork of `davesmeghead/visonic`, tuned for this proxy) | `false` (Off) | **`5002`** |
| [Visonic Alarm Panel](https://github.com/davesmeghead/visonic) — socket mode | `false` (Off) | **`5002`** |
| [Visonic Powerlink](https://github.com/msp1974/visonic_powerlink) — WebSocket mode | `true` (On) | **`8082`** |

Ports `5001`, `8442` and `8443` belong to the panel (PowerLink 3.1 TCP and HTTPS); never use them in the Home Assistant integration.

Designed for **PowerMaster** panels only; tested with **PowerMaster 10** and **PowerMaster 30**. The project remains in beta.

> **Known limitation (verified 2026-11-30):** the mobile app's *on demand* video does not work behind the proxy on the hardware tested. The module uploads the camera film straight to PowerManage, and the firewall rule that keeps the panel off PowerManage (required for the proxy) makes that upload fail. Panel sensors, state and arm/disarm keep working. See [docs/camera-video.md](docs/camera-video.md) for the evidence and the options.

## Quick start (Home Assistant add-on)

1. **Settings → Add-ons → Add-on Store → ⋮ → Repositories**: add `https://github.com/ShaneGooseman/visonic_proxy`, refresh and install **Visonic Proxy**.
2. In **Configuration**, turn `websocket.enabled` **off** for socket mode (the shipped default is on).
3. Point the panel at this add-on (`IP RCVR 2`, reporting `all *backup`) and block the panel's access to PowerManage.
4. In Home Assistant, add the Visonic integration over **Ethernet** on port **`5002`**.

Step-by-step panel setup, firewall details, standalone/Docker installs and troubleshooting: **[docs/install.md](docs/install.md)**.

## Configuration

| Option | Default | Meaning |
| :--- | :--- | :--- |
| `visonic_host` | `52.58.105.181` | PowerManage server the proxy connects to. |
| `websocket.enabled` | `true` | `true` = WebSocket on `8082`, `false` = socket TCP on `5002`. |
| `websocket.ssl` | `false` | TLS for the WebSocket listener (certificates in `/data/certs`). |
| `websocket.auth_key` | empty | Bearer token required on the WebSocket handshake. |
| `message_log_level` | `1` | `1` connections … `5` full protocol frames. |
| `log_level` | `info` | `debug`, `info`, `warning`, `error`, `critical`. |

Detail and environment-variable equivalents: [docs/install.md](docs/install.md#options).

## Security

- In WebSocket mode, set `websocket.auth_key` **and** enable `websocket.ssl` whenever port `8082` is reachable from outside the add-on; an empty key accepts any client.
- Expose only the port your integration needs, and keep `5001`/`8442`/`8443` inside your LAN.
- The proxy holds no Visonic credentials: it impersonates the panel towards PowerManage, so treat access to its ports as access to your alarm.

## Documentation

| Document | For |
| :--- | :--- |
| [docs/install.md](docs/install.md) | Install, panel configuration, firewall, troubleshooting. |
| [docs/architecture.md](docs/architecture.md) | Message flow, pipelines, arbitration, lifecycle. |
| [docs/camera-video.md](docs/camera-video.md) | PIR camera images and *on demand* video: verified behaviour, diagnosis and workarounds. |
| [docs/websocket-api.md](docs/websocket-api.md) | WebSocket JSON API reference. |
| [docs/fork-changes.md](docs/fork-changes.md) | What differs from upstream and how it is verified. |
| [docs/development.md](docs/development.md) | Tests, linters, CI and release checklist. |

Spanish versions live in [docs/es/](docs/es/) and next to each root document (`README.es.md`, `DOCS.es.md`).

Checks: `python -m unittest discover -s tests -v` and `python -m ruff check visonic_proxy` must match CI; full MyPy invocation and release checklist in [docs/development.md](docs/development.md).

## Issues

Please report them at <https://github.com/ShaneGooseman/visonic_proxy/issues>, including useful logs (`message_log_level: 3` or higher), the panel model, and the firmware versions of panel and PowerLink module.

## Licence

MIT for the project (© Mark Parker and contributors), Apache-2.0 for `visonic_proxy/connections/httpserver/`. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
