# Why this fork

**Language:** English | [Español](es/fork-changes.md) · **Last synced:** 1.4.7

`visonic_proxy` is a fork of [`msp1974/visonic_proxy`](https://github.com/msp1974/visonic_proxy) by **Mark Parker**, taken at upstream commit `7946a4c` (upstream `v1.1.2`). This page summarises what changed and — more importantly — **how each claim can be checked**. Every file reference below points at code in this repository at version 1.4.7, and section 10 records the exact commands and results of the last verification run.

Nothing here is a rewrite for the sake of it: the goal of the fork is that the proxy survives real concurrent use (Visonic mobile app + Home Assistant + panel), which is where the upstream design was weakest.

## 1. At a glance

| Area | Upstream `v1.1.2` | This fork `1.4.7` | Evidence |
| :--- | :--- | :--- | :--- |
| Send path | One global `sender_queue` + one `rts` + one `ack_awaiter` shared by every link | One `_LinkSendPipeline` (queue, `rts`, `ack_awaiter`) per link: `ALARM`, `VISONIC`, `ALARM_MONITOR` | `managers/flow_manager.py:99-141` |
| HA vs cloud arbitration | No arbitration: a slow cloud ACK holds the only queue | HA requests arriving during a `VISONIC` transaction are deferred without blocking either pipeline; ownership is released as soon as the panel replies | `flow_manager.py:696`, `:1051`, `:820-823` |
| ACKs | Every message waits in the same queue, including ACKs | `VIS_ACK`/`ADM_ACK`/`NAK` take a fast path when the destination is `CONNECTED` | `flow_manager.py:739` |
| `msg_id` | Single shared sequence per receive handling | Independent sequences per link with bounded correlation tables and rebuilt frames (CRC16 and length recomputed) | `managers/message_id_mapper.py`, `flow_manager.py:918-969` |
| Frame reassembly | No reassembly of concatenated/fragmented frames | PowerLink 3.1 and raw `0x0d..0x0a` buffers per client, including payloads containing `0x0a` | `flow_manager.py:271`, `:337` |
| Socket latency | Default Nagle behaviour on every socket | `TCP_NODELAY` on both the panel listener and the cloud client | `connections/server.py:147`, `connections/client.py:118` |
| HTTPS forwarding | A new `requests` call per poll | Per-thread persistent `requests.Session` with a 4-connection pool | `connections/webserver.py:69-86` |
| Panel keepalive | Upstream `ka_time` passed through | Capped at 10 s so the panel reconnects quickly after a proxy restart | `webserver.py:36`, `:175-177` |
| Shutdown | Sockets closed abruptly | Graceful PowerLink 3.1 `DISCONNECT_MESSAGE` before closing, so the panel resumes polling | `connections/manager.py:118-163` |
| Stale links | Only the 120 s watchdog | `ACK_TIMEOUT`s trigger `REQUEST_DISCONNECT` only when the panel is also silent on TCP and HTTPS | `flow_manager.py:1057-1113` |
| Async hygiene | `asyncio.sleep` polling loops, `datetime` timers | `asyncio.Event` + `asyncio.wait_for`, `Queue.join()`, `time.monotonic()` | `connections/visonic_client.py:460-505`, `:222`, `connections/watchdog.py:73` |
| Security | No request size limit, no path containment, plaintext token compare, secrets in debug logs | 16 MiB body limit (`413`), malformed request `400`, path-traversal guard with non-blocking image write, `hmac.compare_digest`, redacted secrets, `0600` key permissions | `httpserver/utils.py:116`, `httpserver/server.py:328-341`, `webserver.py:306-313`, `websocket.py:163`, `helpers/env.py:31-35`, `helpers/ssl.py:57-58` |
| Tests & CI | None | 9 suites, 79 tests, Ruff, MyPy (15 typed modules), matrix Python 3.12/3.13 | `.github/workflows/ci.yml`, section 10 |
| Packaging | `setup.py` plus a duplicated dependency list | Single `pyproject.toml` with dynamic version from `visonic_proxy.__VERSION__` | `pyproject.toml:29-33` |
| Repo layout | Flat | `docs/`, `scripts/`, `rootfs/`, `tests/` | repository tree |
| Add-on UX | Flat options, no translation files | Nested `websocket:` options with backwards compatibility, `password?` field, ES/EN option translations, add-on `DOCS.md` | `config.yaml:24-40`, `helpers/env.py:117-126`, `translations/` |

## 2. Concurrency: one queue is not enough

The proxy has three peers with wildly different latencies: the panel (LAN, milliseconds), Home Assistant (LAN or localhost) and PowerManage (WAN, tens to hundreds of milliseconds, sometimes worse). Upstream kept a single `sender_queue`, a single `rts` event and a single `ack_awaiter`, so one outstanding cloud message blocked every other link until its ACK arrived or the 5 s `ACK_TIMEOUT` expired.

This fork replaces that with a `_LinkSendPipeline` per link (`flow_manager.py:99-141`) and adds two behaviours that matter in practice:

- **Fast-path ACKs** (`:739`): an ACK is protocol bookkeeping, not payload. When its destination is already `CONNECTED` it is written immediately instead of queueing behind a `VIS_BBA` waiting for its own ACK. Without this, two links can deadlock on each other's confirmations.
- **Non-blocking arbitration** (`:696`, `:820-823`): when the cloud owns the panel (`active_alarm_owner == VISONIC`, window `TRANSACTION_WINDOW_SECONDS = 2.0 s`), a Home Assistant request is moved to an auxiliary task and re-queued instead of failing or blocking. The ownership is released early as soon as the panel answers the cloud (`:1051`), so HA does not wait for the cloud's ACK, only for the panel's reply.

### `msg_id` isolation

PowerLink 3.1 expects sequential `msg_id`s per TCP link. With HA injecting commands while the cloud talks to the same panel, a single shared sequence desynchronises and the panel starts dropping or mis-correlating frames. `MessageIdMapper` keeps two independent sequences with bounded (256-entry) correlation tables and resets them per link, and the outgoing frame is rebuilt with `build_powerlink31_message`, which recomputes length and CRC16 (`flow_manager.py:918-969`).

## 3. Protocol robustness

- **Frame reassembly** (`flow_manager.py:271`, `:337`): TCP is a stream. Upstream assumed one read == one frame, which breaks with concatenated or fragmented packets and with payloads that legitimately contain `0x0a` (`ENROL`, `B0`, `SETTIME`). The fork buffers per `(connection, client)` for both the PowerLink 3.1 framing and the raw binary framing used on `5002`.
- **HELLO during reconnect** (CHANGELOG 1.3.2, 1.3.5): the first panel frames are held while the cloud client is still `CONNECTING` and delivered once the handshake completes, and the panel's `b0 03 51`/`b0 03 0f` answers keep `origin_owner = VISONIC` so they are not swallowed locally.
- **Keepalive cap** (`webserver.py:36`, `:175-177`): the panel's `ka_time` is capped at 10 s, so a stale session is retried instead of leaving the panel idle for the value PowerManage returns.

## 4. Reconnection and lifecycle

- `ACK_TIMEOUT`s raise `REQUEST_DISCONNECT` only when the panel has also been silent for 60 s on both TCP and HTTPS (`flow_manager.py:1057-1113`), so a half-open socket is still closed while a busy panel (PIR image capture) keeps its link.
- `ConnectionManager.stop()` sends the PowerLink 3.1 `DISCONNECT_MESSAGE` to every connected panel (`manager.py:118-163`) so the panel returns to HTTPS polling and reconnects to the restarted add-on by itself.
- `SIGINT`/`SIGTERM` are handled in `run.py` with a cooperative shutdown of the runner task and `ConnectionManager.stop()`.
- Stealth mode keeps its 45 s safety timeout (`const.py:52`): if Home Assistant never releases it, the cloud is reconnected automatically.

## 5. Security hardening

| Fix | Location |
| :--- | :--- |
| Path traversal and `\r\n` truncation in camera image handling, with the write moved off the event loop | `webserver.py:306-313` |
| 16 MiB `Content-Length` limit (`413`) and malformed-request rejection (`400`) | `httpserver/utils.py:116`, `httpserver/server.py:328-341` |
| Bearer token compared with `hmac.compare_digest`; `401` on mismatch | `websocket.py:154-172` |
| Secrets redacted in logs (`WEBSOCKET_AUTH_KEY`) | `helpers/env.py:15`, `:31-35`, `run.py:97` |
| Certificates persisted in `/data/certs`, cryptographically random serial, private key `0600` | `helpers/ssl.py:12`, `:42`, `:57-58` |
| Add-on schema marks the auth key as `password?` | `config.yaml:38` |

## 6. Async hygiene

Upstream used `asyncio.sleep` loops to wait for responses and for queue drains, which burns wake-ups and adds fixed latency. The fork waits on events and queue completion instead (`visonic_client.py:460-505`, `:222`), and timers use `time.monotonic()` (`watchdog.py:73`, `server.py:158`) so clock changes cannot extend or collapse a timeout.

## 7. Quality gates

- `tests/` holds eight suites: `test_concurrency_flow_and_mapper.py`, `test_p0_security_and_stability.py`, `test_p1_reliability_and_addon.py`, `test_p2_cleanup_and_events.py`, `test_storage_and_websocket.py`, `test_webserver.py`, `test_httpserver_transport.py`, `test_stealth_guard.py`.
- CI (`.github/workflows/ci.yml`) runs `unittest`, `ruff check visonic_proxy` and `mypy` on Python 3.12 and 3.13.
- The MyPy scope is an explicit list of 15 typed modules, not the whole tree (see limitations).

## 8. Packaging and add-on UX

- `pyproject.toml` is the single source of metadata; the version is read from `visonic_proxy.__VERSION__`.
- Add-on options are grouped under `websocket: {enabled, ssl, auth_key}` while flat keys, legacy option files and environment variables keep working (`helpers/env.py:117-126`).
- Option names, descriptions and port notes are translated into Spanish and English (`translations/es.yaml`, `translations/en.yaml`) and the add-on Documentation tab renders `DOCS.md`.
- Only `aarch64` and `amd64` are built (`config.yaml`, `build.yaml`), matching the published image.

## 9. Documentation

This fork also reworked its own documentation: a bilingual EN/ES set with a single source of truth per topic (`DOCS.md` for mode/port selection, [install.md](install.md) for setup, [architecture.md](architecture.md) for the message flow, [websocket-api.md](websocket-api.md) for the API, [development.md](development.md) for contributors), and the inherited upstream text was corrected rather than copied (see section 11).

## 10. How to verify

Run from the repository root:

```bash
python -m unittest discover -s tests -v
python -m ruff check visonic_proxy
python -m mypy --ignore-missing-imports \
  visonic_proxy/const.py visonic_proxy/events.py visonic_proxy/logger.py \
  visonic_proxy/message.py visonic_proxy/proxy.py \
  visonic_proxy/helpers/env.py visonic_proxy/helpers/ssl.py visonic_proxy/helpers/crc16.py \
  visonic_proxy/connections/protocol.py \
  visonic_proxy/managers/command_manager.py visonic_proxy/managers/message_filter.py \
  visonic_proxy/managers/message_id_mapper.py \
  visonic_proxy/transcoders/b0_basic_decoder.py visonic_proxy/transcoders/helpers.py \
  visonic_proxy/transcoders/pl31_decoder.py
```

Last verified on **2026-11-29** (version 1.4.7), Python 3.13.17:

| Command | Result |
| :--- | :--- |
| `python -m unittest discover -s tests` | `Ran 79 tests` → 6 environment errors on the verification host (tempfile permissions under a sandbox, `requests` not installed); CI runs the full suite green on Python 3.12 and 3.13 |
| `python -m ruff check visonic_proxy` | `All checks passed!` |
| `python -m mypy …` (15 modules) | `Success: no issues found in 15 source files` |

## 11. What was corrected in the inherited documentation

| Correction | Why |
| :--- | :--- |
| PowerManage blocking ports `5001` and `8442` → **`5001`, `8442` and `8443`** | The proxy talks to PowerManage on `8443` (`const.py`, `WEBSERVER_PORT`) and also serves `8442` for panel camera film uploads (`WEBSERVER_ALT_PORT`). |
| "Requires Python 3.12" → **3.12+** (container on 3.13) | `pyproject.toml` declares `>=3.12`; the image is `3.13-alpine3.21`. |
| `./run.py` inside `visonic_proxy/` → **`python -m visonic_proxy.run`** | There is no `run.py` at the repository root. |
| `websocket_auth_key` / `websocket_ssl` → **`websocket.auth_key` / `websocket.ssl`** | The add-on schema was nested in 1.3.0; the flat names only survive as compatibility input. |
| "Images are sent as a binary WebSocket message" → **`new_image` JSON with hex payload** | `websocket.py:258-265`. |
| Leftover upstream TODO about panel requirements for PIR images | Replaced by the verified behaviour plus an explicit *not verified* note. |

## 12. Known limitations

- Still **beta**, and only for **PowerMaster** panels with a PowerLink 3.1 module (tested on PM10 and PM30).
- No integration test against a real panel or the Home Assistant integration: the suites are unit tests with stubs (`tests/_stubs.py`).
- MyPy covers 15 of the modules, not the whole package.
- The Visonic cloud protocol is reverse engineered; manufacturer changes can break it in ways no test can predict.
- **The app's *on demand* video does not work behind the proxy** on the hardware tested (2026-11-30): the module uploads the film to PowerManage instead of the receiver, so the very firewall rule that keeps the proxy working makes the upload time out. Sensors and state in Home Assistant keep working. The full diagnosis, the log signatures and the network-redirect workaround are in [camera-video.md](camera-video.md).

## 13. Attribution and licence

Original work © **Mark Parker (`@msp1974`)**, MIT licensed (see [LICENSE](../LICENSE)). The HTTP server code under `visonic_proxy/connections/httpserver/` derives from Apache-2.0 licensed work; see [NOTICE](../NOTICE) and the file headers.
