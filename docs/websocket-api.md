# WebSocket API

**Language:** English | [Español](es/websocket-api.md) · **Last synced:** 1.4.7

Reference for the JSON API exposed when the add-on runs in **WebSocket mode** (`websocket.enabled: true`), used by the [`msp1974/visonic_powerlink`](https://github.com/msp1974/visonic_powerlink) integration. Everything here is verified against `visonic_proxy/connections/websocket.py` at version 1.4.7.

> **Ports:** the WebSocket server listens on `8082`. Ports `5001`, `8442` and `8443` belong to the panel and are never used by the integration. See [install.md](install.md) for the mode selection.

## Connection and authentication

| Option | Effect |
| :--- | :--- |
| `websocket.enabled` | Selects WebSocket mode (`true`, port `8082`) instead of Socket TCP mode (`false`, port `5002`). |
| `websocket.ssl` | Serves TLS on `8082` with the certificates in `/data/certs` (`cert.pem` / `private.key`, generated on first start). |
| `websocket.auth_key` | When set, the handshake must carry `Authorization: Bearer <auth_key>`. |

- The header is compared in full (`Bearer <key>`) using a constant-time comparison; a wrong or missing header closes the handshake with **HTTP 401**.
- With an empty `auth_key` the server accepts **any** client. Set a key whenever the port is reachable from outside the add-on.
- The certificate is self-signed unless you install your own, so the client must accept it.

## Request and response envelopes

Every request is a JSON object with a `request` field:

```json
{"request": "<request>", "<param>": "<value>"}
```

Responses are JSON objects sent back on the same connection. There is no request id: correlate async data through `subscribe`.

Error responses:

| Situation | Response |
| :--- | :--- |
| Not a JSON object / no `request` field | `{"error": "invalid request", "message": "Request must be a JSON object with a 'request' field"}` |
| Malformed JSON | `{"error": "invalid request", "message": "<json error>"}` |
| Unknown request name | `{"error": "invalid request", "message": "<name> is not a valid request"}` |
| Request before the panel cache is ready | `{"error": "unable to service request", "message": "server not initialised"}` |

**Initialisation:** after the panel first connects, the client needs roughly 5–10 s to warm up its cache. Until then only `status`, `subscribe` and `unsubscribe` are served; any other request returns `server not initialised`.

## Async pushes

| Push | Shape | When |
| :--- | :--- | :--- |
| Subscribed message | `{"subscribed_message": {"command": "54", "datetime": "YYYY-MM-DD HH:MM:SS", "message": <decoded>, "data": <raw>}}` | A command you subscribed to is received from the panel. |
| New camera image | `{"new_image": {"image_info": <info>, "image": "<hex>"}}` | A PIR camera image arrives (the payload is **hex text inside JSON**, not a binary frame). |
| Broadcast status | Panel status object (same shape as the `status` response) | After actions that refresh status (for example a successful bypass, or when the proxy broadcasts a status update). |

## `status`

Returns the cached panel status; on this request the key data is refreshed from the panel first.

```json
{"request": "status"}
```

## `subscribe` / `unsubscribe`

Subscriptions are **per connection**: they are stored against the WebSocket id and dropped when the connection closes.

```json
{"request": "subscribe", "commands": "54"}
{"request": "subscribe", "commands": ["13", "54"]}
{"request": "unsubscribe", "commands": "54"}
{"request": "unsubscribe", "commands": ["13", "54"]}
{"request": "unsubscribe", "commands": "all"}
```

Response: `{"result": "success", "subscriptions": ["13", "54"]}` (`[]` after `all`).

## `command`

Requests a B0 status command and returns its decoded response. The id must be a hexadecimal string; `06`, `17`, `35`, `42`, `51` and `6a` are rejected because they must not be polled.

```json
{"request": "command", "id": "0a"}
```

Response: `{"command": "0a", "name": "<command name>", "result": <decoded>}`, or the `invalid request` error above.

## `setting`

Requests a Command35/42 setting and returns its decoded response. Settings `83` and `413` are rejected as destructive.

```json
{"request": "setting", "id": 1, "use_42": false}
```

Response: `{"setting": 1, "name": "<setting name>", "result": <decoded>}`.

## `all_commands` / `all_settings`

Runs the full command or settings sweep. `known_only` (default `true`) restricts the sweep to the documented lists instead of probing incrementally; `use_42` applies to settings only. Destructive and non-requestable entries are always skipped.

```json
{"request": "all_commands", "known_only": true}
{"request": "all_settings", "known_only": true, "use_42": false}
```

## `siren`

Sounds or mutes the siren using the panel master user code.

```json
{"request": "siren", "action": "sound"}
{"request": "siren", "action": "mute"}
```

No response is returned for this request; verify the outcome through `status` or a subscription.

## `turn_on` / `turn_off`

Bypasses a zone or drives a PGM output. The identifier is an integer.

```json
{"request": "turn_on",  "type": "bypass", "zone": 4}
{"request": "turn_off", "type": "bypass", "zone": 4}
{"request": "turn_on",  "type": "pgm", "pgm_id": 1}
{"request": "turn_off", "type": "pgm", "pgm_id": 1}
```

On success the original request is echoed with `"result": "success"`; a successful bypass also triggers a status broadcast.

## `arm`

Arms or disarms the panel. `code` is optional (the master user code is used when omitted) and `partition` is a bit mask of the partitions to act on, defaulting to `7` (all three).

```json
{"request": "arm", "state": 5, "partition": 7, "code": "1234"}
```

| State | Meaning |
| :--- | :--- |
| `0` | Disarm |
| `4` | Arm Home |
| `5` | Arm Away |
| `14` | Arm Instant Home |
| `15` | Arm Instant Away |

Response: `{"request": "arm", "result": "success"}` or `{"request": "arm", "result": "failed"}`.

## `image`

Requests an image from a PIR camera zone. The proxy answers immediately and the image arrives later as a `new_image` push.

```json
{"request": "image", "zone": 2}
```

Response: `{"request": "image", "result": "success"}`.

> **Verified behaviour (2026-11-30):** the request reaches the panel and the module accepts it (`IMAGE REQUEST: zone N, M frame(s)` in the log), but the module uploads the film to **PowerManage**, not to the proxy, so no `new_image` push may follow. The proxy holds Home Assistant back for `IMAGE_TRANSFER_QUIET_SECONDS` while it waits and logs `No film frames received …` if nothing arrives. Read [camera-video.md](camera-video.md) before debugging this: it lists the exact log signatures, the firewall rule that breaks the upload and the options.

## `send_raw_command`

Sends a complete raw frame to the panel, exactly as the panel expects it (for example `0d b0 01 6a 00 43 a0 0a`). It returns nothing; the outcome is only visible in the log.

```json
{"request": "send_raw_command", "cmd": "0d b0 01 6a 00 43 a0 0a"}
```

The command must be a valid hexadecimal string, otherwise `{"error": "invalid request", "message": "No valid hex command supplied"}` is returned.

## See also

- [Architecture & message flow](architecture.md) — how these requests travel to the panel and how concurrent access from the Visonic app is arbitrated.
- [Installation and configuration](install.md) — ports, modes and add-on options.
