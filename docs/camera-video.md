# PIR camera images and video on demand

**Language:** English | [Español](es/camera-video.md) · **Last synced:** 1.4.7

Everything on this page was verified against real hardware on **2026-11-30** (PowerMaster panel with a PowerLink 3.1 module, PowerManage account, router-level firewall). It documents how the feature works, the failure mode that was reproduced, and the options when the mobile app's *on demand* video does not arrive.

## 1. How the feature works

1. The Visonic app creates an image/video job at PowerManage.
2. PowerManage asks the panel for the film with a `0xAD 0x0B` message (zone + frame count) over the PowerLink TCP link.
3. The panel captures the frames from the PIR camera and the module **uploads them over HTTPS to `/scripts/pir_film.php` on the PowerManage server it knows**.
4. The proxy serves that endpoint on `8443` (`WEBSERVER_PORT`) and on `8442` (`WEBSERVER_ALT_PORT`). For every frame it:
   - decodes it and keeps a local copy in `./images`,
   - fires a `new_image` push for Home Assistant,
   - relays it to PowerManage with `UPLOAD_FORWARD_TIMEOUT` (20 s) and answers `502` if PowerManage does not accept it.

Since **1.4.5** the proxy also:

- recognises the request and logs `IMAGE REQUEST: zone N, M frame(s)`,
- opens a quiet window (`IMAGE_TRANSFER_QUIET_SECONDS = 90`) in which Home Assistant requests to the panel are discarded, so the panel's link is free for the capture; the window closes 5 s after the first frame arrives,
- logs one actionable warning (`No film frames received …`) when no frame arrives within `IMAGE_TRANSFER_WARN_SECONDS = 60`.

> The `image` request of the WebSocket API (`{"request": "image", "zone": 2}`) uses the same path, so it is also a valid way to trigger a film for testing.

## 2. What was verified, and the failure mode

Verified with `IP RCVR 1` = proxy (LAN) and `IP RCVR 2` = PowerManage (kept because the GSM/GPRS reporting path needs it), with the panel blocked from PowerManage on every port:

| Observation | Value |
| :--- | :--- |
| The request reached the panel through the proxy | yes, in every attempt |
| The module accepted the capture (`0d ad 0d 0b`) | yes, in **68–100 ms** |
| Frames received by the proxy on `8442` or `8443` | **none** |
| Extra connections from the module to the proxy | **none** |
| DNS queries from the module | **none** |
| Silence on the PowerLink link after accepting | **26–49 s**, repeated |

That silence is the signature of a TCP `connect` being **dropped** by a firewall: the module keeps retrying the SYN until it gives up. In other words, **the module uploads the film to PowerManage, not to the receiver configured in the panel**, so the very block that keeps the proxy working (the panel must not reach PowerManage or it opens a competing session) is what makes the film fail.

Lifting that block is **not** a workaround: with the panel able to reach PowerManage the panel opens its own session, both sessions carry the same serial, PowerManage drops the proxy's link and the mobile app stops connecting to the alarm. This was reproduced: 21 session drops in 29 minutes, repeated `requested to disconnect`, and the app unable to connect until the block was restored.

## 3. Topologies and what each one gives you

| Topology | Panel sensors/state in HA | App status and arm/disarm | App *on demand* video | `new_image` in HA |
| :--- | :--- | :--- | :--- | :--- |
| **Proxy**, panel blocked from PowerManage | ✅ real time | ✅ | ❌ | ❌ |
| **Panel direct** to PowerManage, no proxy | ❌ (cloud polling only) | ✅ | ✅ | ❌ |
| **Proxy + network redirect** of the film to the proxy (see §5) | ✅ real time | ✅ | ✅ | ✅ |

If you need *sensor events* in Home Assistant (motion, contacts, zone events as they happen), the proxy is the only option: the cloud REST API only gives you polling. In that case the video of the app and the proxy are mutually exclusive unless you redirect the film at network level.

### The one configuration that was not tested here

The [installation guide](install.md) recommends the upstream topology: `IP RCVR 1` = PowerManage (blocked) and `IP RCVR 2` = proxy. The diagnosis above used the opposite (`RCVR 1` = proxy) because `RCVR 2` has to keep pointing at PowerManage for the GSM reporting path.

**If your panel does not need `RCVR 2` for a SIM**, it is worth testing the upstream order: the module may follow `RCVR 2` for the film, which is the reason the upstream project serves `8442` at all. To check it, look for `WEB REQUEST … path='/scripts/pir_film.php'` in the proxy log right after requesting a video:

```text
IMAGE REQUEST: zone 2, 10 frame(s). Holding Home Assistant traffic to the panel for 90s
WEB REQUEST: … path='/scripts/pir_film.php'      <- the film reached the proxy
RECEIVED CAMERA IMAGE 1 of 10
```

If that line appears, the feature works end to end and Home Assistant also gets the image.

## 4. Diagnosing a missing film

1. Set `message_log_level: 5` and `log_level: info`.
2. Request a video from the app **once** and look for, in this order:

   | Line | Meaning |
   | :--- | :--- |
   | `IMAGE REQUEST: zone N, M frame(s)` | PowerManage asked the panel through the proxy |
   | `Holding Home Assistant requests …` | HA was held back for the capture |
   | `WEB REQUEST … /scripts/pir_film.php` | the film reached the proxy |
   | `RECEIVED CAMERA IMAGE n of m` | the frame was decoded, stored and pushed to HA |
   | `No film frames received …` | nothing arrived within 60 s |
   | `ACK Timeout` / `Visonic … has disconnected` in a burst | the panel link is degraded, not the film |

3. If `No film frames received` appears, capture the panel's traffic to find where the module is connecting. On a switched LAN you need a **port mirror** (Omada and most managed switches have one) and Wireshark:

   ```text
   ip.addr == <panel IP> && tcp.flags.syn == 1
   ```

   The `SYN` that appears within the silence window gives you the destination IP and port of the film upload.

## 5. Redirecting the film to the proxy (both app video and HA images)

If the capture shows the film is plain HTTPS to PowerManage, a destination NAT towards the proxy makes it land on the endpoint the proxy already serves:

```bash
# on the Linux host that is the panel's gateway
iptables -t nat -A PREROUTING -s <panel IP> -p tcp --dport 8442 -j DNAT --to-destination <proxy IP>:8442
iptables -t nat -A POSTROUTING -j MASQUERADE
```

Notes:

- Omada routers cannot do this: their ACL only permits or denies, and Policy Routing only selects a WAN. A Linux hop (Raspberry Pi, VM or container with `NET_ADMIN`) is required.
- `8442` and `8443` in the rule must match the port seen in the capture.
- Uploads are relayed to PowerManage on `WEBSERVER_PORT` (`8443`) regardless of the port they arrived on. If PowerManage only accepts films on `8442`, that relay must be changed: it is a one-line change in `connections/webserver.py`.
- Once the film reaches the proxy you get the app video **and** `new_image` in Home Assistant, and the local copy in `./images`.

## See also

- [Installation and configuration](install.md) — panel options and firewall rules.
- [Architecture & message flow](architecture.md) — ports, pipelines and the HTTPS relay.
- [WebSocket API](websocket-api.md) — the `image` request.
