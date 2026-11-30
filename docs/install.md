# Installation and configuration

**Language:** English | [Español](es/install.md) · **Last synced:** 1.4.7

This guide takes a PowerMaster panel with a PowerLink 3.1 module to a working proxy, either as a Home Assistant add-on (recommended) or standalone/Docker. Values, defaults and ports below are taken from `config.yaml`, `visonic_proxy/const.py` and `rootfs/run.sh` at version 1.4.7.

## Requirements

- PowerMaster panel (tested with **PowerMaster 10** and **PowerMaster 30**) with a **PowerLink 3.1** module installed and registered with a monitoring service.
- A Visonic PowerManage account, kept available: the proxy impersonates the panel towards PowerManage so the mobile app keeps working.
- Home Assistant OS or Supervised for the add-on route; Python 3.12+ or Docker for the standalone route.
- The panel and Home Assistant on the same LAN, with the panel able to reach the add-on host.

## Choose the mode first

The add-on opens ports `5001`, `8442` and `8443` for the panel **always**. Only the Home Assistant listener switches:

| Home Assistant integration | `websocket.enabled` | Port for the HA integration |
| :--- | :--- | :--- |
| **Visonic Alarm Panel** (`ShaneGooseman/visonic`, recommended) | `false` (Off) | **`5002`** (Socket TCP) |
| **Visonic Alarm Panel** (`davesmeghead/visonic`) | `false` (Off) | **`5002`** (Socket TCP) |
| **Visonic Powerlink** (`msp1974/visonic_powerlink`) | `true` (On) | **`8082`** (WebSocket) |

> `5001`, `8442` and `8443` are for the **panel only**. Never enter them in the Home Assistant integration.
> The add-on ships with `websocket.enabled: true`, so on a fresh install port `5002` is closed until you turn WebSocket mode off. Socket mode is the recommended setup.

## Install as a Home Assistant add-on

1. **Settings → Add-ons → Add-on Store → ⋮ → Repositories**, add `https://github.com/ShaneGooseman/visonic_proxy` and refresh the store.
2. Install **Visonic Proxy** and open its **Configuration** tab.
3. Set `websocket.enabled` to `false` for socket mode (or leave it on for WebSocket mode), then **Save** and **Start**.
4. Watch the log: the proxy reports its version, environment and mode, and later `CONNECTIONS: Alarm: 1, Visonic: 1, HA: <n>` (message log level 2+).

### Options

| Option | Add-on default | Environment variable (standalone) | Meaning |
| :--- | :--- | :--- | :--- |
| `visonic_host` | `52.58.105.181` | `VISONIC_HOST` | PowerManage server the proxy connects to. |
| `websocket.enabled` | `true` | `WEBSOCKET_MODE` | `true` = WebSocket listener on `8082`; `false` = TCP listener on `5002`. |
| `websocket.ssl` | `false` | `WEBSOCKET_SSL` | TLS on the WebSocket listener, using `/data/certs`. |
| `websocket.auth_key` | empty | `WEBSOCKET_AUTH_KEY` | Bearer token required on the WebSocket handshake. |
| `message_log_level` | `1` | `MESSAGE_LOG_LEVEL` | `1` connections · `2` +sent messages · `3` +ACKs · `4` +received · `5` +full frame debug. |
| `log_level` | `info` | `LOG_LEVEL` | `debug`, `info`, `warning`, `error` or `critical`. |

Flat add-on keys (`websocket_mode`, `websocket_ssl`, `websocket_auth_key`) are still accepted for older configurations; the nested `websocket:` section above is the supported form.

> **Security:** in WebSocket mode, set `websocket.auth_key` and enable `websocket.ssl` whenever port `8082` is reachable from outside the add-on. With an empty key the server accepts any client, and it logs a warning at startup.

## Configure the panel

The panel must be pointed at the proxy instead of PowerManage, and its access to PowerManage must be blocked afterwards.

### Via the alarm installer app

1. Log into the panel with the app and open the PowerLink module → **Configuration**.
2. In **Central Station Reporting**, set **Report Events to Central Station** to `all *backup`.
3. Set **Receiver 2 IP** to the IP address of the Home Assistant host running the add-on.

### Via the panel keypad

Enter **Installer Mode** with the **Master Installer code** (default `9999`, not the installer code `8888`).

1. `Communication` (option 04) → `C.S Reporting` (option 03) → `Report Events` (option 01) → set to `all *backup`.
2. Back in `C.S Reporting`, select `IP RCVR 2` (option 22) and enter the IP address of the Home Assistant host.
3. Exit installer mode.

> **Keep Receiver 1 configured.** Leaving `IP RCVR 1` pointing at PowerManage lets you fall back to the official server if you stop using the proxy.
>
> **The order matters if the panel has a SIM.** With a GSM/GPRS module reporting to PowerManage, `IP RCVR 2` must keep pointing at PowerManage (the mobile network cannot route to a LAN address), so the proxy goes in `IP RCVR 1` instead. Both orders work for the proxy; the verified one and its effect on camera video are documented in [camera-video.md](camera-video.md).

### Block the panel's access to PowerManage

The panel must not be able to reach PowerManage directly, otherwise it keeps bypassing the proxy. The proxy itself talks to PowerManage over `5001`/`8443`, so the block must apply **to the panel only** (parental controls, a firewall rule or a network services filter on the panel's IP).

- Minimum: block the panel's outbound TCP to **`5001`**, **`8442`** and **`8443`**.
- Do **not** block Home Assistant's outbound access: the add-on needs it to reach PowerManage.
- If the panel does not connect the first time, unplug its Ethernet cable for ~30 s and reconnect it; the proxy log shows when the panel connects.

The proxy serves the same handler on `8443` (panel polling, `/scripts/update.php`) and on `8442`, a second panel-facing port, both configurable (`WEBSERVER_PORT`, `WEBSERVER_ALT_PORT`; set the latter to `0` to listen on `8443` only). The camera film endpoint (`/scripts/pir_film.php`) is served on both. **In the hardware tested, the module did not upload the film to the proxy at all, even with both ports published:** it kept trying to reach PowerManage, so the block above is what makes the app's *on demand* video fail. That is a property of the module, not of these ports. See [camera-video.md](camera-video.md) for the verified behaviour, the log signatures and the options.

## Connect Home Assistant

- **Socket mode** (`websocket.enabled: false`): install `ShaneGooseman/visonic` (or `davesmeghead/visonic`), choose **Ethernet**, enter the add-on host IP and port **`5002`**.
- **WebSocket mode** (`websocket.enabled: true`): install `msp1974/visonic_powerlink`, enter the add-on host IP and port **`8082`**, and reuse `websocket.auth_key` if you configured one.

After the integration connects, the panel status is available in Home Assistant within a few seconds. The WebSocket client needs 5–10 s to warm its cache after the first panel connection; requests made before that return `server not initialised` (see [websocket-api.md](websocket-api.md)).

## Standalone and Docker

### Standalone (Python)

```bash
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m visonic_proxy.run
```

- Run it from the repository root (`python -m visonic_proxy.run`) or as `cd visonic_proxy && python run.py`; the launcher adds the repository root to `sys.path`.
- Configure it with the environment variables from the options table (the code defaults apply for anything you leave unset).
- Certificates are generated on first start in `visonic_proxy/certs/` (`cert.pem`, `private.key`, key permissions `0600` on POSIX) unless `SSL_CERT_PATH` points elsewhere.
- `SIGINT`/`SIGTERM` shut the proxy down gracefully and send a clean PowerLink 3.1 disconnect to connected panels.

### Docker

```bash
scripts/build.sh
scripts/start.sh
```

The image runs the same entrypoint as the add-on with `/data` as the working directory, and publishes `5001`, `5002`, `8082`, `8442` and `8443`.

## Troubleshooting

| Symptom | What to check |
| :--- | :--- |
| Panel never appears | Log must show the panel connecting on `5001`. Re-check `IP RCVR 2`, the `all *backup` reporting setting, and that PowerManage is blocked for the panel (not for HA). Reconnect the panel cable for ~30 s. |
| Home Assistant cannot connect | Socket mode uses `5002`, WebSocket mode uses `8082`; only one is open at a time, and the matching integration must be used. |
| Repeated PowerManage disconnects | Usually a stale panel session. Confirm you are on 1.4.x (frame reassembly and HELLO handling), then check the log at `message_log_level: 3`. |
| Link dies after ~2 min of silence | Fixed in **1.4.7**: the watchdog (`WATCHDOG_TIMEOUT = 120 s`) now also accepts the panel's `/scripts/update.php` polling as liveness, so a busy panel is kept instead of closed. On older versions you see `WATCHDOG -> Disconnecting … due to inactivity` followed by a reconnect storm. |
| WebSocket client gets HTTP 401 | `Authorization: Bearer <websocket.auth_key>` is required and compared in full. |
| Camera images / app video never arrive | Almost always the film upload leaving the panel towards PowerManage instead of towards the proxy; see [camera-video.md](camera-video.md). Quick check: `IMAGE REQUEST: zone N, M frame(s)` means the request arrived; `WEB REQUEST … /scripts/pir_film.php` means the film reached the proxy; `No film frames received …` after 60 s means the module uploaded nothing here. A `502` means PowerManage rejected the frame the proxy relayed. |
| Need protocol detail | Raise `message_log_level` to `4` or `5` and `log_level` to `debug`; remember to lower them again, they are verbose. |

## See also

- [Architecture & message flow](architecture.md) — ports, pipelines, arbitration and lifecycle.
- [PIR camera images and video](camera-video.md) — how the film upload works, what was verified and what to do when the app's video never arrives.
- [WebSocket API](websocket-api.md) — requests, responses and async pushes.
- [Why this fork](fork-changes.md) — what changed compared with upstream and how it is verified.
