# Installation and configuration

**Language:** English | [Español](es/install.md) · **Last synced:** 1.4.8

This guide takes a PowerMaster panel with a PowerLink 3.1 module to a working proxy, either as a Home Assistant add-on (recommended) or standalone/Docker. Values, defaults and ports below are taken from `config.yaml`, `visonic_proxy/const.py` and `rootfs/run.sh` at version 1.4.8.

## Requirements

- PowerMaster panel (tested with **PowerMaster 10** and **PowerMaster 30**) with a **PowerLink 3.1** module installed and registered with a monitoring service.
- A Visonic PowerManage account, kept available: the proxy impersonates the panel towards PowerManage so the mobile app keeps working.
- Home Assistant OS or Supervised for the add-on route; Python 3.12+ or Docker for the standalone route.
- The panel and Home Assistant on the same LAN, with the panel able to reach the add-on host.
- Transparent interception additionally requires a reserved/static IPv4 address for the panel and the add-on's host-network/`NET_ADMIN` access (described below). It is off by default.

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
| `message_port` | `5001` | `MESSAGE_PORT` | PowerLink TCP listener and upstream PowerManage port. |
| `webserver_port` | `8443` | `WEBSERVER_PORT` | Main HTTPS listener and upstream PowerManage HTTPS port. |
| `webserver_alt_port` | `8442` | `WEBSERVER_ALT_PORT` | Secondary HTTPS listener; `0` disables it. |
| `powerlink_interception` | `false` | `POWERLINK_INTERCEPTION` | Enables host-level IPv4 TCP redirection for the configured panel and target. |
| `powerlink_target_ip` | `80.24.100.224` | `POWERLINK_TARGET_IP` | PowerManage destination to intercept. Independent of `visonic_host`. |
| `powerlink_panel_ip` | `192.168.1.32` | `POWERLINK_PANEL_IP` | Source IPv4 address of the PowerLink module; reserve it in DHCP. |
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

The proxy serves the same handler on its configured `WEBSERVER_PORT` and nonzero `WEBSERVER_ALT_PORT`. The camera film endpoint (`/scripts/pir_film.php`) is served on both. See [camera-video.md](camera-video.md) for the tested module behaviour.

## Transparent PowerLink interception (optional)

### Topology and traffic flow

The PowerLink's receiver address remains the Home Assistant host. When its TCP connection is instead addressed to the configured PowerManage IP, the add-on's IPv4 `nat/PREROUTING` chain matches **both** the panel source address and target address and redirects each eligible port to the same local port. The proxy then handles the session and makes its separate upstream connection to `VISONIC_HOST`.

```text
PowerLink (reserved panel IP)
  └─ TCP to powerlink_target_ip: MESSAGE_PORT / WEBSERVER_PORT / WEBSERVER_ALT_PORT
       └─ host PREROUTING → local REDIRECT on the same port
            └─ Visonic Proxy → VISONIC_HOST (independent upstream)
```

The ports come from the proxy's effective `Config` after add-on options/environment have been loaded. Duplicate values, port `0`, and Home Assistant integration ports `5002` and `8082` are omitted. UDP and every other TCP port are untouched. Keep the panel's Receiver 2 set to the add-on host; interception is a supplemental rule for connections aimed at the PowerManage address and does not rewrite the panel's Receiver setting.

### Host access, prerequisites, and security

Home Assistant's ordinary app network is isolated from the host. `NET_ADMIN` by itself only grants network administration in the container's network namespace; it does not make a rule there catch packets arriving on the host LAN. This add-on therefore declares `host_network: true` plus the `NET_ADMIN` capability, the smallest all-in-one add-on arrangement that puts the rule in the host network namespace. The add-on also installs the `iptables` command. These settings apply even while interception is disabled, because app networking/capabilities are static metadata.

This grants the add-on powerful host-network access and lowers its security rating. Home Assistant's app documentation says to avoid host networking unless needed and to request only needed capabilities ([configuration reference](https://developers.home-assistant.io/docs/apps/configuration/), [security guidance](https://developers.home-assistant.io/docs/apps/security/)). Do not enable interception on a production alarm until the install, logs, and packet path have been smoke-tested on that exact Home Assistant OS/Supervised release and hardware. This repository cannot validate Supervisor policy, AppArmor, the host's iptables/nftables backend, or your LAN from a development workstation; a successful unit test is not proof that the host accepted or applied the rules.

Before enabling it:

1. Reserve the PowerLink's IPv4 address and set `powerlink_panel_ip` to it. Set `powerlink_target_ip` to the IPv4 address the module actually contacts (default `80.24.100.224`).
2. Verify that the add-on logs report `PowerLink interception active` and list the expected TCP ports. The chain is named `VISONIC_POWERLINK`.
3. Verify each flow from the panel and confirm Home Assistant still connects on `5002` or `8082`. Do this before relying on the alarm path.

The add-on's listeners bind directly on the host when host networking is enabled; `ports:` mappings are no longer applicable. Keep the LAN firewall restricted to the panel and the HA integration clients. The DNAT rules themselves only match the configured source IP, destination IP and three configured service ports. A different panel IP, DHCP address change, another PowerManage IP, IPv6 traffic, or other ports bypasses these rules. `VISONIC_HOST` is the proxy's upstream and is not the interception target.

### HTTPS and certificates

The HTTPS flow is **terminated by the proxy**, not passed through as a TLS tunnel: the panel's TLS handshake ends at the proxy's HTTPS listener, which uses the add-on's generated, self-signed `/data/certs/cert.pem`; the proxy then creates a separate HTTPS request to `VISONIC_HOST`. The current upstream HTTP client uses `verify=False`. DNAT cannot make the PowerLink trust the generated certificate, and the panel's certificate validation/pinning behaviour has not been verified. Therefore HTTPS redirection may fail even when TCP reaches the add-on. Test the actual module; do not interpret an open port or successful TCP connect as verified TLS interception. This change does not perform TLS decryption of arbitrary traffic or install a trusted certificate on the panel.

### Rule lifecycle and rollback

At every add-on start the program first reconciles/removes any stale rules in its dedicated chain. If enabled, it installs one jump and one exact-match `REDIRECT` rule per eligible configured port. Graceful shutdown removes that jump and chain; repeated starts do not duplicate rules. A forced kill or power loss can skip shutdown cleanup; the next add-on start reconciles it, and disabling the option then restarting also removes stale rules. Do not manually flush the host's whole NAT table.

To roll back normally, set `powerlink_interception` to `false`, save, and restart the add-on; check its log for stale-rule cleanup, then restore the panel/network settings you changed. If the app cannot start and rules remain, from a trusted HAOS host shell remove only this chain:

```sh
while iptables -w -t nat -C PREROUTING -j VISONIC_POWERLINK 2>/dev/null; do
  iptables -w -t nat -D PREROUTING -j VISONIC_POWERLINK
done
iptables -w -t nat -F VISONIC_POWERLINK 2>/dev/null || true
iptables -w -t nat -X VISONIC_POWERLINK 2>/dev/null || true
```

### Troubleshooting

| Symptom | What to check |
| :--- | :--- |
| Startup reports permission/backend/iptables error | Confirm the installed add-on version includes `host_network`, `NET_ADMIN`, and the iptables package; check Home Assistant Supervisor/OS logs and release compatibility. Do not assume container-only `NET_ADMIN` is enough. |
| The PowerLink still reaches PowerManage directly | Confirm panel IP reservation, target IP, and configured service ports; inspect only `iptables -t nat -S VISONIC_POWERLINK` and confirm the packet is IPv4 TCP. Other ports and IPv6 are intentionally not redirected. |
| TCP arrives, but HTTPS fails | Check proxy TLS logs and whether the module accepts its generated self-signed certificate. Certificate pinning/trust has not been confirmed. |
| Home Assistant integration stopped connecting | Confirm its port remains `5002` (Socket) or `8082` (WebSocket), and that those values were not chosen as proxy listener ports. They are always excluded from interception. |
| Duplicate/stale rules after a crash | Restart the add-on; startup reconciliation rebuilds only its dedicated chain. If it cannot start, use the scoped rollback commands above. |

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
