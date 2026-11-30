# Changelog

All notable changes to this fork of `visonic_proxy` are documented in this file.

## [1.4.8] - 2026-11-30

- Add opt-in, source/destination-scoped PowerLink IPv4 TCP redirection for the Home Assistant add-on, with configuration-derived ports and dedicated-chain cleanup.
- Expose the proxy listener ports as add-on options and document host-network capability requirements, TLS behavior, traffic flow, troubleshooting and rollback.
- Host-level NAT and PowerLink certificate acceptance still require validation on the target Home Assistant host and panel hardware.

## [1.4.7] - 2026-11-30

Documentation-only release. No functional change: it records what was verified about the camera film path and removes statements that turned out to be wrong.

### Added
- [`docs/camera-video.md`](docs/camera-video.md) and [`docs/es/camera-video.md`](docs/es/camera-video.md): **PIR camera images and video on demand**. How the film upload works, what was verified on real hardware (2026-11-30, PowerMaster + PowerLink 3.1), the failure mode reproduced (the module uploads the film to PowerManage, so the firewall rule the proxy needs makes it time out: 26-49 s of silence after the capture is accepted, no frame ever reaching `8442`/`8443`), the log signatures to look for, the three topologies with what each one gives you, and the network-redirect workaround.

### Changed
- **Corrected a misleading statement**: serving `/scripts/pir_film.php` on `8442` is necessary but not sufficient. The docs said the panel uploads film frames there and that publishing the port is the fix; the verified behaviour is that the module may never use it (`docs/install.md`, `docs/architecture.md`, `DOCS.md` and their Spanish mirrors).
- `docs/websocket-api.md`: the `image` request no longer says "not verified" — it carries the verified behaviour and links to the new page.
- `docs/fork-changes.md`: "Known limitations" now includes the *on demand* video limitation, and the test inventory is updated (9 suites, 79 tests; the previous table still said 8 suites and 68 tests).
- `docs/install.md`: the "link dies after ~2 min" troubleshooting entry described the pre-1.4.6 watchdog behaviour; it now documents the 1.4.6 liveness rule.
- `README.md`, `README.es.md`, `DOCS.md`, `DOCS.es.md` and the documentation maps point at the new page and state the limitation up front.

## [1.4.6] - 2026-11-30

### Fixed
- **A live panel is no longer disconnected by the inactivity watchdog.** `WATCHDOG_TIMEOUT = 120 s` only counted traffic received on the PowerLink socket, so a panel that was saturating its link, capturing images, or catching up after a reconnect — but still polling `/scripts/update.php` every 10 s — was closed as "inactive". Each cut forced the panel to reconnect, which made PowerManage replay its full settings sweep (dozens of messages in a burst), saturating the panel again: a self-sustaining loop every ~2 minutes that also swallowed the camera video requests (the app reported *"end of time limit"* without the panel ever acknowledging the capture). `Watchdog` now accepts an optional `liveness` callback and the `ALARM` watchdog uses `Proxy.last_panel_http_request`, the same liveness signal the ACK policy has used since 1.4.3. Logged as `Keeping Alarm N: no socket traffic for Ns but the peer is still polling`.
- A panel that stops both the socket traffic **and** the HTTPS polling is still disconnected after `WATCHDOG_TIMEOUT`, so a genuinely half-open link keeps its backstop.

### Added
- Two tests in `tests/test_p1_reliability_and_addon.py`: a panel mute on the socket but polling keeps its link (and the inactivity window restarts from that evidence), and a panel mute on both is still disconnected.

### Changed
- `docs/architecture.md` and its Spanish mirror describe the watchdog liveness rule and the updated `WATCHDOG_TIMEOUT` effect.

## [1.4.5] - 2026-11-30

### Added
- **The proxy now recognises a camera video/image request and gives the panel the link to itself.** PowerManage asks for a film with `0xAD 0x0B` (zone + frame count); the proxy detects it, logs `IMAGE REQUEST: zone N, M frame(s)` and opens a quiet window (`IMAGE_TRANSFER_QUIET_SECONDS = 90`) in which `ALARM_MONITOR` requests are **discarded** instead of competing for the panel's slow link. Home Assistant is a complement to the Visonic app: it polls again in its next cycle, so nothing is lost, and queueing the requests was rejected because it would release a burst of stale traffic the moment the window closed.
- The window closes 5 s after the first film frame reaches `/scripts/pir_film.php` (`Proxy.end_image_transfer()`), so HA resumes as soon as the transfer ends instead of waiting the full 90 s. ACKs and cloud traffic are never held back.
- `IMAGE_TRANSFER_WARN_SECONDS = 60`: a single actionable warning when an image request produced no film frames at all, naming the panel ports the module should be uploading to.
- `tests/test_image_transfer_window.py`: 9 tests covering detection of `0xAD 0x0B` (and rejection of `0xAD 0x0A`/`b0` traffic), window opening and expiry, the `0` disable switch, the drop predicate (HA only, never ACKs or cloud traffic), early release on film frames, and both watchdog outcomes.

### Changed
- `docs/architecture.md` and its Spanish mirror list the two new constants; the install troubleshooting entry for camera images now documents the `IMAGE REQUEST` and `Holding Home Assistant requests` log lines.

## [1.4.4] - 2026-11-30

### Fixed
- **A Home Assistant download retry loop can no longer tear down the PowerManage session.** An integration left in `Powerlink Emulation` behind this proxy repeats `0x0B` (stop) / `0x24` (download) / `0x0F` (exit) every few seconds; each `0x24` switched the proxy into stealth mode, so the cloud link was dropped and rebuilt continuously, PowerManage lost the panel session and the mobile app's camera video stayed pending forever. Re-entering stealth within `STEALTH_REENTRY_MIN_SECONDS = 60` of leaving it is now ignored (with a `Skipping stealth mode` warning) while the download is still relayed; set the constant to `0` to restore the previous behaviour.

### Added
- `tests/test_stealth_guard.py`: retry right after an exit keeps the cloud session, a later download still isolates PowerManage, and `0` disables the guard.

## [1.4.3] - 2026-11-29

### Fixed
- **The panel link is no longer dropped while the panel is busy.** A PowerMaster stops answering on the PowerLink 3.1 TCP link for several seconds while it captures PIR camera images; the proxy used to close that socket after 3 unacknowledged messages (15 s), aborting the capture and leaving the Visonic app stuck on *"end of time limit"*. The link is now closed only after `ACK_TIMEOUT_DISCONNECT_THRESHOLD = 6` unacknowledged messages (30 s) **and** `ACK_TIMEOUT_QUIET_SECONDS = 60 s` of silence on both the TCP link and `/scripts/update.php`; the panel's HTTPS polling is used as a liveness signal (`Proxy.last_panel_http_request`). A truly half-open socket is still closed and `WATCHDOG_TIMEOUT` remains the backstop.
- The stale-link warning now reports how long the panel had been silent.

## [1.4.2] - 2026-11-29

### Fixed
- **PIR camera images and app "new video" requests.** The panel film endpoint (`/scripts/pir_film.php`) is now served on a second panel-facing HTTPS port (**`8442`**, `WEBSERVER_ALT_PORT`) in addition to `8443`, so a frame the panel uploads there is relayed instead of dying with a connection refused. Set `WEBSERVER_ALT_PORT = 0` to listen on `8443` only.
- Panel HTTPS transport now serves several requests per TLS connection (`HTTP_MAX_REQUESTS = 100`), honours `Connection: close` and sends an explicit `Connection` header, instead of advertising keep-alive and then hanging up on the second request.
- Request bodies get their own budget (`HTTP_BODY_TIMEOUT = 30 s`) instead of sharing the 2 s header timeout, so a large or slowly delivered film frame is read and relayed rather than dropping the socket mid-upload.
- `Expect: 100-continue` is answered with an interim `100 Continue`, and `Transfer-Encoding: chunked` bodies are reassembled instead of being forwarded empty.
- Uploads to PowerManage use a dedicated forward budget (`UPLOAD_FORWARD_TIMEOUT = 20 s`) while `/scripts/update.php` polls keep `FORWARD_TIMEOUT = 2 s`. A failed upload now answers `502` and logs a warning instead of returning a silent `204`.
- Camera frames are decoded and pushed to Home Assistant even when PowerManage is slow or unreachable, and the `RECEIVED CAMERA IMAGE` log line includes the body size.
- Request body limit raised from 5 MiB to 16 MiB so a whole film sent in one body is not rejected with `413`.

### Changed
- Add-on publishes port `8442` (`config.yaml`, `translations/`, `scripts/start.sh`) and the docs list it next to `5001`/`8443` as panel-only.

## [1.4.1] - 2026-11-29

### Added
- Bilingual documentation set (English canonical, Spanish mirror): [`docs/install.md`](docs/install.md) (add-on, standalone and Docker install, panel configuration, firewall, troubleshooting), [`docs/development.md`](docs/development.md) (tests, linters, CI, documentation map, release checklist), `README.es.md`, `DOCS.es.md` and `docs/es/`.
- [`docs/fork-changes.md`](docs/fork-changes.md): upstream (`7946a4c` / v1.1.2) vs this fork comparison with `file:line` evidence per area, verification commands and known limitations.
- `LICENSE` (MIT) and `NOTICE` (Apache-2.0 attribution for `visonic_proxy/connections/httpserver/`), which were missing even though both licences were declared.

### Changed
- `README.md` rewritten as a landing page (why this fork, compatibility matrix, quick start, options, security, documentation index, licence) instead of carrying the upstream text verbatim; fork attribution condensed to a three-line notice.
- `DOCS.md` (add-on Documentation tab) trimmed to the mode/port decision, the two setup paths and absolute links to the full docs; [`docs/websocket-api.md`](docs/websocket-api.md) rewrites the WebSocket reference with error shapes, async pushes and the real payload formats.
- [`docs/architecture.md`](docs/architecture.md) (was `docs/message_flow.md`) translated to English and extended with a module map, lifecycle and a constants table; the Spanish version lives in `docs/es/architecture.md`.
- `translations/en.yaml` and `translations/es.yaml` mention the recommended `ShaneGooseman/visonic` integration for port `5002`.

### Removed
- `docs/message_flow.md` and `docs/websocket_commands.md`; their content lives in [`docs/architecture.md`](docs/architecture.md) and [`docs/websocket-api.md`](docs/websocket-api.md).
- `docs/README.md`; [`README.md`](README.md) lists every document and [`docs/development.md`](docs/development.md) records which document owns which fact.
- `scripts/create_certs.sh`, which wrote to the pre-1.2.0 certificate location (`visonic_proxy/connections/httpserver/certs/`). Certificates are generated automatically in `/data/certs` (add-on) or `visonic_proxy/certs/` (standalone).

### Fixed
- Documentation stated PowerManage ports `5001` and `8442`; the proxy and PowerManage use `5001` and **`8443`** (`WEBSERVER_PORT`).
- Python requirement stated 3.12 only, while the container runs 3.13 and `pyproject.toml` declares `>=3.12`; standalone instructions pointed at `./run.py` in a directory root that does not exist.
- WebSocket documentation used the pre-1.3.0 flat option names (`websocket_auth_key`, `websocket_ssl`) and described camera images as binary frames; they are `new_image` JSON messages with a hex payload.
- Removed the upstream in-progress note ("Are there any panel config items needed…") from the image documentation and replaced it with the verified behaviour plus an explicit *not verified* note about panel-side requirements.

## [1.4.0] - 2026-11-28

### Added
- Visual message flow & concurrency architecture documentation (since renamed to `docs/architecture.md`; Mermaid sequence and architecture diagrams), linked from `README.md`.
- Regression tests in `tests/test_concurrency_flow_and_mapper.py` covering per-link ACK isolation, non-blocking HA deferral during Visonic transactions, and `TCP_NODELAY`.

### Changed
- **Per-link send pipelines in `FlowManager`**: replaced the single global `sender_queue`/`rts`/`ack_awaiter` with independent `_LinkSendPipeline` instances for `ALARM`, `VISONIC`, and `ALARM_MONITOR` so WAN latency on Visonic Cloud no longer stalls LAN traffic to the alarm or Home Assistant.
- **Fast-path ACKs & non-blocking arbitration**: `VIS_ACK`/`ADM_ACK`/`NAK` bypass outbound `VIS_BBA` queues when the destination is `CONNECTED`; `ALARM_MONITOR -> ALARM` requests arriving during an active `VISONIC` transaction are deferred via `_requeue_after_transaction` without blocking `VISONIC -> ALARM`; `active_alarm_owner` is released early once `ALARM` replies to `ALARM_MONITOR`.
- **Low-latency TCP & HTTPS pooling**: enabled `TCP_NODELAY` on `ServerConnection` and `ClientConnection` sockets and added thread-local persistent `requests.Session` pooling in `Webserver` for `/scripts/update.php`.
- **Reduced event & WebSocket overhead**: `Events.fire_event()` dispatches sync-only listeners without spawning `asyncio.Task`s (with `Watchdog.notify_activity` made synchronous), and `VisonicClient` replaces the 1 s `initialise_data()` polling loop and fixed `0.2 s` `ASK_ME` sleep with event-driven triggers.
- Reorganize repository layout: move `websocket_commands.md` to `docs/`, local helper scripts (`build.sh`, `start.sh`, `create_certs.sh`) to `scripts/`, and the add-on entrypoint `run.sh` to `rootfs/` (copied to `/run.sh` by the `Dockerfile`, so runtime behavior is unchanged).
- Consolidate packaging metadata from `setup.py` into `pyproject.toml` (`[project]`, version read dynamically from `visonic_proxy.__VERSION__`, package discovery restricted to `visonic_proxy*`).

### Removed
- `setup.py` (superseded by `pyproject.toml`) and the unused empty `logs/__init__.py` package; `logs/` is now git-ignored.

## [1.3.6] - 2026-11-27

### Fixed
- Add TCP frame reassembly and splitting (`_extract_raw_frames`) for raw `0x0d..0x0a` binary frames from `ALARM_MONITOR` (port `5002` / `davesmeghead/visonic`) so concatenated or fragmented packets and embedded `0x0a` payload bytes (`ENROL`, `B0`, `SETTIME`) are decoded cleanly.
- Initialize `SystemStatus.proxy_mode` directly from `Config.PROXY_MODE` in `Proxy.__init__` so `e0` status telemetry consistently reports proxy mode.
- Increase `STEALTH_MODE_TIMEOUT` from `10` s to `45` s to cover PowerMaster 10 EPROM download retry pauses without prematurely reconnecting Visonic cloud mid-download.

## [1.3.5] - 2026-11-27

### Fixed
- Preserve `origin_owner=ConnectionName.VISONIC` on `CommandManager.send_init_message()` so panel `b0 03 51` / `b0 03 0f` responses after a Visonic cloud reconnect are forwarded to `VISONIC` instead of being swallowed locally as `CM`-owned traffic, preventing 120 s watchdog silence/disconnect loops.

## [1.3.4] - 2026-11-27

### Fixed
- Disconnect stale/half-open `Alarm` TCP connections after 3 consecutive `ACK_TIMEOUT`s so `WebServer` re-enables `"connect"` on `/scripts/update.php` and the panel reconnects automatically within seconds instead of stalling for 120 s.

## [1.3.3] - 2026-11-27

### Fixed
- Send proxy status telemetry (`0d e0`) to `ALARM_MONITOR` with `requires_ack=False` so it never deadlocks the shared `FlowManager` send queue waiting for a Home Assistant ACK while Alarm responses are pending.
- Clear `FlowManager.ack_awaiter` and release `rts` immediately when the client being awaited disconnects.

## [1.3.2] - 2026-11-27

### Fixed
- Forward initial Alarm frames (such as `HELLO` `0d 06 f9 0a`) to `VISONIC` even while the Visonic client is still in `CONNECTING` state so `FlowManager` holds and delivers them once the TCP handshake completes, preventing 60 s PowerManage disconnect loops on restart.
- Set `account_id="0"` on `NonPowerLink31Message` frames sent to `Alarm` (`CM`/`HASS` → `Alarm`) to match the PowerLink 3.1 protocol.

## [1.3.1] - 2026-11-27

### Fixed
- Send graceful PowerLink 3.1 `DISCONNECT_MESSAGE` to connected alarm panels on `ConnectionManager.stop()` so the panel resumes HTTPS polling and reconnects automatically after an add-on restart.
- Cap upstream PowerManage `ka_time` to `10` s in `/scripts/update.php` responses and strip mismatched `Content-Encoding` / `Transfer-Encoding` / `Connection` headers when forwarding or rewriting HTTPS responses.
- Emit uppercase hexadecimal `length` in `MessageBuilder.build_powerlink31_message` to match native PowerLink 3.1 wire frames.

## [1.3.0] - 2026-11-27

### Added
- Native Home Assistant add-on translations (`translations/es.yaml`, `translations/en.yaml`) and in-UI documentation (`DOCS.md`) clarifying each port and integration mode.

### Changed
- Grouped WebSocket add-on options under nested `websocket: {enabled, ssl, auth_key}` in `config.yaml` and `run.sh` (with backwards-compatible parsing in `helpers/env.py` for flat options/env vars) and clarified `ports_description`.

## [1.2.0] - 2026-11-27

### Added
- Automated CI workflow (`.github/workflows/ci.yml`) running `unittest`, `ruff`, and `mypy` on Python 3.12 and 3.13.
- Comprehensive regression test suites covering concurrency, P0 security/stability fixes, and P1 reliability/add-on lifecycle (`tests/test_p0_security_and_stability.py`, `tests/test_p1_reliability_and_addon.py`).
- Persistent TLS certificate path resolution (`get_ssl_certs_path`) storing add-on certificates under `/data/certs` with `0o600` private key permissions and cryptographic serial numbers.
- Graceful `SIGINT`/`SIGTERM` shutdown handling in `visonic_proxy/run.py`.
- Dedicated `visonic_proxy/connections/visonic_client.py` module extracted from `websocket.py` (with backwards-compatible re-exports).

### Changed
- Replaced `asyncio.sleep` polling loops in `VisonicClient.wait_for_responses` and `wait_for_empty_queue` with `asyncio.Event` + `asyncio.wait_for` and `asyncio.Queue.join()`.
- Deduplicated checksum calculation in `MessageBuilder`, reused a single `B0Formatters` instance in `B0Decoder`, and removed unused `visonic_proxy/connections/httpserver/make_certs.py`.
- Synchronized `setup.py` dependencies/URL with `requirements.txt` and updated `websocket_commands.md` with valid JSON, `siren`/`use_42` documentation, and authentication notes.
- `run.sh` now exports all `config.yaml` options and launches Python via `exec`.
- `config.yaml` uses `password?` for `websocket_auth_key`, removes deprecated `legacy: true`, and targets 64-bit architectures `aarch64` and `amd64` (aligned with `build.yaml` and `Dockerfile`).
- `Dockerfile` label `io.hass.version` aligned to `1.1.2`.
- `helpers/env.py` loads `/data/options.json` with typed coercion (`bool`, `int`, `float`, `LOG_LEVEL`) without mutating `Config` class attributes, and redacts sensitive keys in logs.
- `Watchdog` and `ServerConnection` keepalive timers migrated to `time.monotonic()`.
- Updated Ruff configuration in `pyproject.toml` to remove obsolete rules (`S320`, `PT004`, `UP038`), resolved all Ruff findings across `visonic_proxy/`, and expanded CI to run global `ruff check visonic_proxy` plus `mypy` across 15 typed core modules.

### Fixed
- **Security:** prevented path traversal and JPEG `\r\n` truncation in `Webserver.decode_image` (with non-blocking `asyncio.to_thread` saving), added a 5 MiB `Content-Length` limit (`413`) and malformed-request validation (`400`) in `httpserver`, switched WebSocket Bearer auth to `hmac.compare_digest`, and redacted sensitive settings/keys from logs.
- **Protocol & WebSocket:** fixed `await` precedence bug in `VisonicClient.set_pgm` with duration, fixed `SENSOR_TYPES` indentation in `get_device_info`, fixed hex length formatting in `MessageBuilder._build_b0_generic_request`, fixed invalid `field(default_factory={})` in `B0Message`/`STDMessage`, propagated `InvalidMessageException` cleanly from `B0Decoder.decode`, hardened `websocket_receive_message` input validation, safe `broadcast` iteration, and `subscribed_messages` cleanup on disconnect.
- **Asyncio & Reliability:** added per-connection PowerLink 3.1 TCP frame reassembly and exception isolation in `FlowManager`, prevented `pending_has_connected` deadlocks on failed connections, added 10 s connect timeout and `Watchdog`/listener cleanup in `ClientConnection`, isolated listener failures in `Events`, hardened `DataStore` paged-response merging and EPROM bounds, and matched clients by `(ip, port)` in `ServerConnection`.

## [1.1.2] - Fork baseline
- Improved concurrency when the Visonic mobile app (PowerManage) and Home Assistant access the alarm simultaneously (channel transaction arbitration, response isolation, independent `msg_id` sequence translation with CRC16 recalculation).
- Non-blocking HTTPS `/scripts/update.php` forwarding and filtering of duplicate `connect` commands when the panel is already connected.
- Initial `unittest` suite (`python -m unittest discover -s tests -v`).
