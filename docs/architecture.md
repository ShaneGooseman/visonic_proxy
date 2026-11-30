# Architecture & message flow

**Language:** English | [Español](es/architecture.md) · **Last synced:** 1.4.7

This document describes, with diagrams, how messages travel between the **alarm control panel (PowerMaster / PowerLink 3.1)**, **Home Assistant (`ALARM_MONITOR`)** and the **Visonic PowerManage cloud (`VISONIC`)**, including concurrency control, `msg_id` translation and error handling.

Everything below is verified against the code at version 1.4.7; constants and thresholds are listed with their source file so they can be re-checked after a change.

---

## 1. Connections and send pipelines

The proxy is a TCP/HTTPS intermediary with **independent send pipelines per link** (`ALARM`, `VISONIC`, `ALARM_MONITOR`). WAN latency towards the Visonic cloud therefore cannot stall LAN traffic to the panel or to Home Assistant.

| Link | Direction | Transport | Implementation |
| :--- | :--- | :--- | :--- |
| `ALARM` | panel → proxy | TCP `:5001` (PowerLink 3.1) | `connections/server.py` (`ServerConnection`) |
| `VISONIC` | proxy → cloud | TCP `:5001` (PowerLink 3.1) | `connections/client.py` (`ClientConnection`) |
| `ALARM_MONITOR` | HA → proxy | TCP `:5002` (raw binary) or WebSocket `:8082` (JSON) | `server.py` + `flow_manager._extract_raw_frames`, or `connections/websocket.py` + `connections/visonic_client.py` |
| — | panel → proxy | HTTPS `:8443` (`/scripts/update.php`) and `:8442` (film frames, if the module uses it) | `connections/webserver.py` + `connections/httpserver/` |

```mermaid
flowchart LR
    Panel["Visonic panel<br/>(PowerLink 3.1)"]
    HA_Sock["Home Assistant<br/>(Socket mode :5002)"]
    HA_WS["Home Assistant<br/>(WebSocket mode :8082)"]
    Cloud["Visonic Cloud<br/>(PowerManage :5001 / :8443)"]

    subgraph Proxy["visonic_proxy (asyncio + TCP_NODELAY)"]
        direction LR
        Web["Webserver HTTPS :8443<br/>(per-thread TLS pool)"]
        Rx["receive_queue<br/>(_extract_pl31 / _extract_raw)"]
        Router["MessageRouter<br/>+ MessageIdMapper"]
        FastACK["ACK fast path<br/>(VIS-ACK / *ACK / NAK)"]

        subgraph Pipelines["Independent send pipelines"]
            PA["Pipeline ALARM<br/>(rts + ack_awaiter + arbitration)"]
            PV["Pipeline VISONIC<br/>(rts + ack_awaiter)"]
            PH["Pipeline ALARM_MONITOR<br/>(rts + ack_awaiter)"]
        end
    end

    Panel <-->|"HTTPS POST /scripts/update.php"| Web
    Web <-->|"Persistent TLS session"| Cloud

    Panel <-->|"TCP :5001 (PL 3.1)"| Rx
    HA_Sock <-->|"TCP :5002 (binary 0x0d..0x0a)"| Rx
    HA_WS <-->|"JSON <-> VisonicClient"| Rx

    Rx --> Router
    Router -->|"ACKs when destination CONNECTED"| FastACK
    Router -->|"VIS-BBA / *ADM-CID"| PA
    Router -->|"VIS-BBA / *ADM-CID"| PV
    Router -->|"VIS-BBA / e0"| PH

    FastACK --> Panel
    FastACK --> Cloud
    FastACK --> HA_Sock

    PA --> Panel
    PV --> Cloud
    PH --> HA_Sock
    PH --> HA_WS
```

### Module map

| Module | Responsibility |
| :--- | :--- |
| `visonic_proxy/run.py` | Entry point: config resolution, logging, certificate validation, `SIGINT`/`SIGTERM` handling, lifecycle of `ConnectionManager`. |
| `connections/manager.py` | Starts the listeners (`ALARM`, HTTPS, `ALARM_MONITOR`), opens the `VISONIC` client per alarm link, owns stealth/download mode. |
| `managers/flow_manager.py` | `receive_queue`, one `_LinkSendPipeline` per link, ACK tracking, frame reassembly, HA/Visonic arbitration. |
| `managers/message_router.py` | Decides, per received message, who gets it (fast path, forwarding, passive copy, download/stealth triggers). |
| `managers/message_id_mapper.py` | Independent `msg_id` sequences per link plus CRC16 recalculation. |
| `managers/command_manager.py` | Builds and sends proxy-originated commands (`e0` status, init messages). |
| `connections/webserver.py`, `connections/httpserver/` | HTTPS listener, forwarding of `/scripts/update.php`, `ka_time` cap, camera image decoding. |
| `connections/websocket.py`, `connections/visonic_client.py` | WebSocket mode: JSON API, subscriptions, panel status cache. |
| `transcoders/` | B0/standard message decoding and building, PowerLink 3.1 framing, CRC16. |
| `helpers/` | Add-on options/environment resolution, TLS certificate paths, redaction. |

---

## 2. Startup and initial connection (HTTPS + TCP)

Before opening the TCP socket on port `5001`, the panel periodically polls `/scripts/update.php` over HTTPS. The proxy forwards that request to PowerManage (reusing a per-thread persistent TLS session) and decides when the panel must connect.

```mermaid
sequenceDiagram
    autonumber
    participant A as Panel (:8443 / :5001)
    participant W as Webserver + ConnectionManager
    participant V as Visonic Cloud (:8443 / :5001)

    A->>W: POST /scripts/update.php
    W->>V: POST /scripts/update.php (reused TLS session)
    V-->>W: JSON cmds (may include "connect")
    Note over W: Caps ka_time <= 10s for fast reconnection

    alt Panel not yet connected over TCP
        W-->>A: {"cmds": [{"name": "connect", "params": {"port": 5001}}], "ka_time": 10}
        A->>W: Opens TCP :5001 (TCP_NODELAY)
        W->>V: Opens TCP :5001 (ClientConnection, CONNECTING)
        A->>W: HELLO (0d 06 f9 0a)
        Note over W: While Visonic is still CONNECTING, the queue holds HELLO<br/>until the handshake completes
        V-->>W: TCP handshake completed (CONNECTED)
        W->>V: Forwards HELLO (0d 06 f9 0a)
    else Panel already connected over TCP
        Note over W: Duplicate "connect" command filtered out to avoid a second socket
        W-->>A: JSON without "connect" (ka_time <= 10s)
    end
```

---

## 3. Bidirectional flow and `msg_id` translation (`MessageIdMapper`)

PowerLink 3.1 requires `msg_id` values (4 digits, `1..9999`) to be sequential on each TCP link. If Home Assistant injects commands towards the panel while the cloud is also talking to it, their sequences diverge. `MessageIdMapper` keeps independent sequences per link and recalculates the `CRC16` when translating.

```mermaid
sequenceDiagram
    autonumber
    participant HA as Home Assistant (:5002)
    participant P as Proxy (FlowManager + MessageIdMapper)
    participant A as Panel (:5001)
    participant V as Visonic Cloud (:5001)

    Note over P: Initial state: Alarm last_id=100, Visonic last_id=100

    HA->>P: Query B0 24 (binary, not PL 3.1)
    Note over P: Assigns alarm_id=101 and claims the HA transaction
    P->>A: VIS-BBA [id=101] (B0 24)
    A-->>P: VIS-ACK [id=101]
    P-->>HA: Binary ACK (0d 02 43 ba 0a)

    A-->>P: VIS-BBA [id=102] (B0 03 24 response)
    Note over P: origin_owner = ALARM_MONITOR:<br/>NOT forwarded to Visonic (isolated response)
    P-->>HA: Binary response (0d b0 03 24 ... 0a)
    P-->>A: VIS-ACK [id=102] (local ACK fast path)
    Note over P: Releases active_alarm_owner early

    V->>P: VIS-BBA command [visonic_id=101]
    Note over P: Translates visonic_id=101 -> alarm_id=103 + recalculates CRC16
    P->>A: VIS-BBA [id=103]
    A-->>P: VIS-ACK [id=103]
    Note over P: Translates ACK alarm_id=103 -> visonic_id=101
    P-->>V: VIS-ACK [id=101]

    A-->>P: VIS-BBA [id=104] (response to Visonic)
    Note over P: Translates alarm_id=104 -> visonic_id=102
    P-->>V: VIS-BBA [id=102]
    P-->>HA: Passive copy to HA (requires_ack=False)
    V-->>P: VIS-ACK [id=102]
    P-->>A: VIS-ACK [id=104]
```

---

## 4. Simultaneous concurrency: cloud vs Home Assistant

When **Visonic Cloud** and **Home Assistant** send requests to the panel at the same time:

1. If `VISONIC` holds an active transaction (`active_alarm_owner == VISONIC`, maximum window `TRANSACTION_WINDOW_SECONDS = 2.0 s`), the `ALARM_MONITOR -> ALARM` request is deferred in an auxiliary task (`_requeue_after_transaction`) **without blocking** either the `ALARM` or the `VISONIC` pipeline.
2. As soon as `VISONIC` confirms the panel response with its `VIS-ACK` (usually within tens of milliseconds), `release_alarm_transaction()` is called and the deferred HA request enters the `ALARM` queue immediately.
3. While `VISONIC` is slow to ACK because of Internet latency, the `ALARM` and `ALARM_MONITOR` pipelines remain completely free.

```mermaid
sequenceDiagram
    autonumber
    participant V as Visonic Cloud
    participant PV as Pipeline VISONIC
    participant PA as Pipeline ALARM
    participant HA as Home Assistant
    participant A as Panel

    V->>PA: VIS-BBA [Visonic command]
    Note over PA: Claims active_alarm_owner = VISONIC (max 2.0s)
    PA->>A: Sends Visonic command (waits for ACK in PA)
    A-->>PA: VIS-ACK (releases PA rts)

    HA->>PA: VIS-BBA [HA query]
    Note over PA: Detects active_alarm_owner == VISONIC.<br/>Defers HA in _requeue_after_transaction<br/>(does NOT block PA or PV)

    V->>PA: Another Visonic VIS-BBA
    PA->>A: Sent immediately without waiting for HA

    A-->>PV: VIS-BBA response for Visonic
    PV->>V: Forwards response (waits for ACK in PV)
    Note over PV: PV is waiting for the Visonic ACK,<br/>but PA and PH keep working

    V-->>PV: VIS-ACK
    Note over PV: Releases active_alarm_owner -> transaction_idle.set()
    PA->>A: The deferred HA query is re-queued and sent at once
```

---

## 5. ACK fast path and timeout handling

- **Fast path (`queue_message`)**: `VIS_ACK`, `ADM_ACK` and `NAK` messages towards a `CONNECTED` link are sent directly, bypassing the `rts` wait used for `VIS_BBA` messages. A link therefore never delays the confirmation of an incoming packet because it is waiting for the ACK of a previous outgoing packet.
- **Consecutive timeouts (`ACK_TIMEOUT = 5 s`)**: the panel is allowed `ACK_TIMEOUT_DISCONNECT_THRESHOLD = 6` unacknowledged messages (30 s) without losing the link, and the link is only closed if it has also been silent for `ACK_TIMEOUT_QUIET_SECONDS = 60 s` on both the TCP link and `/scripts/update.php`. A busy panel (for example capturing PIR camera images) therefore keeps its session; a half-open socket still triggers `REQUEST_DISCONNECT`, and `WATCHDOG_TIMEOUT` remains the backstop.
- **Inactivity watchdog (`WATCHDOG_TIMEOUT = 120 s`)**: closes a panel link with no received traffic, but it also treats the panel's `/scripts/update.php` polling as liveness. A panel that is saturating its link or recovering after a reconnect keeps polling while mute on the socket, and killing it would force a reconnect plus a full PowerManage settings sweep every couple of minutes.
- **Messages that do not wait for an ACK**: proxy status telemetry (`0d e0`) towards HA and passive event forwarding towards `ALARM_MONITOR` (when `requires_ack=False`) do not hold the pipeline.

---

## 6. Stealth mode and Download mode

When Home Assistant requests an EPROM download or enters download mode (`0d 09 f6 0a` or class `24`), the proxy protects the session by temporarily isolating the cloud:

```mermaid
flowchart TD
    D1["HA sends DOWNLOAD (0d 09 f6 0a) or 0x24"] --> D2["Proxy sets stealth_mode = True"]
    D2 --> D3["Disconnects VISONIC (disconnected_mode = True)"]
    D3 --> D4["Proxy answers local ACKs and serves EPROM to HA<br/>(Stealth watchdog = 45s without HA traffic)"]
    D4 -->|"HA sends EXIT_DOWNLOAD (0d 0f f0 0a)<br/>or STEALTH_MODE_TIMEOUT expires (45s)"| D5["stealth_mode = False -> reconnects VISONIC"]
    D5 --> D6["CM.send_init_message() (b0 17 51 ...)<br/>with origin_owner = VISONIC"]

```

---

## 7. Lifecycle

1. `run.py` resolves the configuration (add-on options first, then environment variables), configures logging, validates or generates the TLS certificates under `/data/certs` (add-on) or `certs/` (standalone) and starts `ConnectionManager`.
2. `ConnectionManager.start()` opens the `ALARM` listener, the HTTPS webserver on `8443` plus its secondary panel port `8442` (`WEBSERVER_ALT_PORT`) and the `ALARM_MONITOR` listener (TCP `:5002` or WebSocket `:8082` depending on `WEBSOCKET_MODE`). Ports `5001`, `8442` and `8443` are **always** opened; the monitor listener is the only part that switches.
3. A `VISONIC` client connection is created per connected alarm (`start_client_connection`), and it is disconnected whenever its alarm goes away.
4. `SIGINT`/`SIGTERM` cancels the runner task, which calls `ConnectionManager.stop()`: connected panels receive a graceful `DISCONNECT_MESSAGE` (`0d ad 0a …`), sockets are closed and listeners stop, so the panel resumes HTTPS polling and reconnects on its own.

---

## 8. Port and message quick reference

| Port / channel | Protocol | Format | Purpose |
| :--- | :--- | :--- | :--- |
| `8443` | HTTPS (`Webserver`) | JSON (`/scripts/update.php`) | Panel polling; forwarding with the TLS pool and `ka_time <= 10 s`. |
| `8442` | HTTPS (`Webserver`, same handler) | Film frame body (`/scripts/pir_film.php`) | Second panel-facing port. It serves the film endpoint with the same handler as `8443`, relays it to PowerManage with a 20 s budget (`502` when it fails) and keeps a local copy plus a `new_image` event for Home Assistant. **In the hardware tested the module never uploaded the film here** — it tried to reach PowerManage instead, so this port alone does not make the app's video work. See [camera-video.md](camera-video.md). |
| `5001` (`ALARM`) | TCP (`ServerConnection`) | PowerLink 3.1 (`\n` + CRC16 + LEN + payload + `\r`) | Persistent link with the alarm panel (`TCP_NODELAY`). |
| `5001` (`VISONIC`) | TCP (`ClientConnection`) | PowerLink 3.1 | Persistent link to PowerManage (`TCP_NODELAY`). |
| `5002` (`ALARM_MONITOR`) | TCP (`ServerConnection`) | Raw binary (`0x0d ... 0x0a`) | HA integration in Socket mode (`ShaneGooseman/visonic` — recommended — or `davesmeghead/visonic`), reassembled by `_extract_raw_frames`. |
| `8082` (`ALARM_MONITOR`) | WebSocket (`WebsocketServer` + `VisonicClient`) | JSON (see [websocket-api.md](websocket-api.md)) | HA integration in WebSocket mode (`msp1974/visonic_powerlink`). |
| `e0` / `e1` | Internal proxy ↔ HA | Binary (`0d e0 ...` / `0d e1 ...`) | Status telemetry (`e0`) and control commands such as Stealth (`e1`). |

Mode selection and setup instructions live in [install.md](install.md); the mode/port decision table is maintained in `DOCS.md` (this table only maps ports to code).

---

## 9. Constants that shape the behaviour

| Constant | Value | Source | Effect |
| :--- | :--- | :--- | :--- |
| `ACK_TIMEOUT` | `5 s` | `visonic_proxy/const.py:50` | Wait for an ACK before releasing the pipeline. |
| `ACK_TIMEOUT_DISCONNECT_THRESHOLD` | `6` | `visonic_proxy/const.py:55` | Unacknowledged messages tolerated before the link may be closed. |
| `ACK_TIMEOUT_QUIET_SECONDS` | `60 s` | `visonic_proxy/const.py:56` | Silence on TCP and HTTPS required before closing a stale link. |
| `IMAGE_TRANSFER_QUIET_SECONDS` | `90 s` | `visonic_proxy/const.py:63` | Window opened by a `0xAD 0x0B` image request in which HA requests to the panel are discarded. |
| `IMAGE_TRANSFER_WARN_SECONDS` | `60 s` | `visonic_proxy/const.py:65` | Warn once when an image request produced no film frames. |
| `WATCHDOG_TIMEOUT` | `120 s` | `const.py:49` | A link with no received traffic and no panel HTTPS polling is killed. |
| `STEALTH_MODE_TIMEOUT` | `45 s` | `const.py:52` | Safety net that reconnects the cloud if HA does not release stealth mode. |
| `STEALTH_REENTRY_MIN_SECONDS` | `60 s` | `const.py:65` | A download retry loop cannot re-enter stealth (and drop the cloud link) sooner than this. |
| `TRANSACTION_WINDOW_SECONDS` | `2.0 s` | `const.py:71` | Maximum ownership window of `active_alarm_owner`. |
| `MAX_PANEL_KA_TIME` | `10 s` | `connections/webserver.py:36` | Upper bound of `ka_time` returned to the panel. |
| `KEEPALIVE_TIMER` | `32 s` | `const.py:48` | Keepalive is sent after this silence. |
