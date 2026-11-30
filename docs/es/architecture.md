# Arquitectura y flujo de mensajes

**Idioma:** Español | [English](../architecture.md) · **Sincronizado:** 1.4.7

Este documento describe de forma visual cómo circulan los mensajes entre la **central de alarma (PowerMaster / PowerLink 3.1)**, **Home Assistant (`ALARM_MONITOR`)** y el **cloud de Visonic PowerManage (`VISONIC`)**, incluyendo el control de concurrencia, la traducción de `msg_id` y la gestión de errores.

Todo lo que sigue está verificado contra el código en la versión 1.4.7; las constantes y umbrales se citan con su archivo de origen para poder comprobarlos tras cualquier cambio.

---

## 1. Conexiones y pipelines de envío

El proxy actúa como intermediario TCP/HTTPS con **pipelines de envío independientes por cada enlace** (`ALARM`, `VISONIC`, `ALARM_MONITOR`). De este modo, la latencia WAN del cloud de Visonic no bloquea el tráfico LAN hacia la alarma ni hacia Home Assistant.

| Enlace | Dirección | Transporte | Implementación |
| :--- | :--- | :--- | :--- |
| `ALARM` | central → proxy | TCP `:5001` (PowerLink 3.1) | `connections/server.py` (`ServerConnection`) |
| `VISONIC` | proxy → cloud | TCP `:5001` (PowerLink 3.1) | `connections/client.py` (`ClientConnection`) |
| `ALARM_MONITOR` | HA → proxy | TCP `:5002` (binario raw) o WebSocket `:8082` (JSON) | `server.py` + `flow_manager._extract_raw_frames`, o `connections/websocket.py` + `connections/visonic_client.py` |
| — | central → proxy | HTTPS `:8443` (`/scripts/update.php`) y `:8442` (fotogramas, si el módulo los usa) | `connections/webserver.py` + `connections/httpserver/` |

```mermaid
flowchart LR
    Panel["Central Visonic<br/>(PowerLink 3.1)"]
    HA_Sock["Home Assistant<br/>(Modo Socket :5002)"]
    HA_WS["Home Assistant<br/>(Modo WebSocket :8082)"]
    Cloud["Visonic Cloud<br/>(PowerManage :5001 / :8443)"]

    subgraph Proxy["visonic_proxy (asyncio + TCP_NODELAY)"]
        direction LR
        Web["Webserver HTTPS :8443<br/>(Pool TLS por hilo)"]
        Rx["receive_queue<br/>(_extract_pl31 / _extract_raw)"]
        Router["MessageRouter<br/>+ MessageIdMapper"]
        FastACK["Canal rápido ACK<br/>(VIS-ACK / *ACK / NAK)"]

        subgraph Pipelines["Pipelines de envío independientes"]
            PA["Pipeline ALARM<br/>(rts + ack_awaiter + arbitraje)"]
            PV["Pipeline VISONIC<br/>(rts + ack_awaiter)"]
            PH["Pipeline ALARM_MONITOR<br/>(rts + ack_awaiter)"]
        end
    end

    Panel <-->|"HTTPS POST /scripts/update.php"| Web
    Web <-->|"Session TLS persistente"| Cloud

    Panel <-->|"TCP :5001 (PL 3.1)"| Rx
    HA_Sock <-->|"TCP :5002 (Binario 0x0d..0x0a)"| Rx
    HA_WS <-->|"JSON <-> VisonicClient"| Rx

    Rx --> Router
    Router -->|"ACKs si destino CONNECTED"| FastACK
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

### Mapa de módulos

| Módulo | Responsabilidad |
| :--- | :--- |
| `visonic_proxy/run.py` | Punto de entrada: resolución de configuración, logging, validación de certificados, `SIGINT`/`SIGTERM` y ciclo de vida de `ConnectionManager`. |
| `connections/manager.py` | Abre los listeners (`ALARM`, HTTPS, `ALARM_MONITOR`), crea el cliente `VISONIC` por enlace de alarma y gestiona los modos stealth/download. |
| `managers/flow_manager.py` | `receive_queue`, un `_LinkSendPipeline` por enlace, seguimiento de ACKs, reensamblado de tramas y arbitraje HA/Visonic. |
| `managers/message_router.py` | Decide, por mensaje recibido, quién lo recibe (canal rápido, reenvío, copia pasiva, disparadores de download/stealth). |
| `managers/message_id_mapper.py` | Secuencias `msg_id` independientes por enlace y recálculo de CRC16. |
| `managers/command_manager.py` | Construye y envía los comandos propios del proxy (`e0` de estado, mensajes de INIT). |
| `connections/webserver.py`, `connections/httpserver/` | Listener HTTPS, reenvío de `/scripts/update.php`, tope de `ka_time`, decodificación de imágenes de cámaras PIR. |
| `connections/websocket.py`, `connections/visonic_client.py` | Modo WebSocket: API JSON, suscripciones y caché de estado del panel. |
| `transcoders/` | Decodificación y construcción de mensajes B0/estándar, framing PowerLink 3.1 y CRC16. |
| `helpers/` | Resolución de opciones del add-on y variables de entorno, rutas de certificados TLS y redacción de secretos. |

---

## 2. Arranque y conexión inicial (HTTPS + TCP)

Antes de abrir el socket TCP en el puerto `5001`, el panel consulta periódicamente por HTTPS a `/scripts/update.php`. El proxy reenvía la consulta a PowerManage (reutilizando una sesión TLS persistente por hilo) y controla cuándo el panel debe conectarse.

```mermaid
sequenceDiagram
    autonumber
    participant A as Alarma (:8443 / :5001)
    participant W as Webserver + ConnectionManager
    participant V as Visonic Cloud (:8443 / :5001)

    A->>W: POST /scripts/update.php
    W->>V: POST /scripts/update.php (Session TLS reutilizada)
    V-->>W: JSON cmds (puede incluir "connect")
    Note over W: Limita ka_time <= 10s para reconexión rápida

    alt Alarma aún no conectada por TCP
        W-->>A: {"cmds": [{"name": "connect", "params": {"port": 5001}}], "ka_time": 10}
        A->>W: Abre TCP :5001 (TCP_NODELAY)
        W->>V: Abre TCP :5001 (ClientConnection, estado CONNECTING)
        A->>W: HELLO (0d 06 f9 0a)
        Note over W: Si Visonic sigue CONNECTING, la cola retiene HELLO<br/>hasta completar el handshake
        V-->>W: Handshake TCP completado (CONNECTED)
        W->>V: Reenvía HELLO (0d 06 f9 0a)
    else Alarma ya conectada por TCP
        Note over W: Filtra "connect" duplicado para evitar 2.º socket
        W-->>A: JSON sin "connect" (ka_time <= 10s)
    end
```

---

## 3. Flujo bidireccional y traducción de `msg_id` (`MessageIdMapper`)

PowerLink 3.1 exige que los `msg_id` (4 dígitos, `1..9999`) sean secuenciales en cada enlace TCP. Si Home Assistant inyecta comandos hacia la alarma mientras el cloud también conversa con ella, sus secuencias divergen. `MessageIdMapper` mantiene secuencias independientes por enlace y recalcula el `CRC16` al traducir.

```mermaid
sequenceDiagram
    autonumber
    participant HA as Home Assistant (:5002)
    participant P as Proxy (FlowManager + MessageIdMapper)
    participant A as Alarma (:5001)
    participant V as Visonic Cloud (:5001)

    Note over P: Estado inicial: Alarm last_id=100, Visonic last_id=100

    HA->>P: Consulta B0 24 (binario sin PL 3.1)
    Note over P: Asigna alarm_id=101 y reclama transacción HA
    P->>A: VIS-BBA [id=101] (B0 24)
    A-->>P: VIS-ACK [id=101]
    P-->>HA: ACK binario (0d 02 43 ba 0a)

    A-->>P: VIS-BBA [id=102] (respuesta B0 03 24)
    Note over P: origin_owner = ALARM_MONITOR:<br/>NO se reenvía a Visonic (respuesta aislada)
    P-->>HA: Respuesta binaria (0d b0 03 24 ... 0a)
    P-->>A: VIS-ACK [id=102] (canal rápido ACK local)
    Note over P: Libera active_alarm_owner anticipadamente

    V->>P: Comando VIS-BBA [visonic_id=101]
    Note over P: Traduce visonic_id=101 -> alarm_id=103 + recalcula CRC16
    P->>A: VIS-BBA [id=103]
    A-->>P: VIS-ACK [id=103]
    Note over P: Traduce ACK alarm_id=103 -> visonic_id=101
    P-->>V: VIS-ACK [id=101]

    A-->>P: VIS-BBA [id=104] (respuesta a Visonic)
    Note over P: Traduce alarm_id=104 -> visonic_id=102
    P-->>V: VIS-BBA [id=102]
    P-->>HA: Copia pasiva a HA (requires_ack=False)
    V-->>P: VIS-ACK [id=102]
    P-->>A: VIS-ACK [id=104]
```

---

## 4. Concurrencia simultánea: cloud vs Home Assistant

Cuando **Visonic Cloud** y **Home Assistant** envían peticiones a la alarma al mismo tiempo:

1. Si `VISONIC` tiene una transacción activa (`active_alarm_owner == VISONIC`, ventana máxima `TRANSACTION_WINDOW_SECONDS = 2.0 s`), la petición `ALARM_MONITOR -> ALARM` se difiere en una tarea auxiliar (`_requeue_after_transaction`) **sin bloquear** el pipeline de `ALARM` ni el de `VISONIC`.
2. En cuanto `VISONIC` confirma la respuesta de la alarma con su `VIS-ACK` (normalmente en decenas de ms), se llama a `release_alarm_transaction()` y la petición diferida de HA entra inmediatamente en la cola de `ALARM`.
3. Mientras `VISONIC` tarda en responder un ACK por latencia de Internet, los pipelines de `ALARM` y `ALARM_MONITOR` siguen completamente libres.

```mermaid
sequenceDiagram
    autonumber
    participant V as Visonic Cloud
    participant PV as Pipeline VISONIC
    participant PA as Pipeline ALARM
    participant HA as Home Assistant
    participant A as Alarma

    V->>PA: VIS-BBA [cmd Visonic]
    Note over PA: Reclama active_alarm_owner = VISONIC (máx 2.0s)
    PA->>A: Envía cmd Visonic (espera ACK en PA)
    A-->>PA: VIS-ACK (libera rts de PA)

    HA->>PA: VIS-BBA [consulta HA]
    Note over PA: Detecta active_alarm_owner == VISONIC.<br/>Difiere HA en _requeue_after_transaction<br/>(NO bloquea PA ni PV)

    V->>PA: Otro VIS-BBA de Visonic
    PA->>A: Se envía inmediatamente sin esperar a HA

    A-->>PV: Respuesta VIS-BBA para Visonic
    PV->>V: Reenvía respuesta (espera ACK en PV)
    Note over PV: PV esperando ACK de Visonic,<br/>pero PA y PH siguen operativos

    V-->>PV: VIS-ACK
    Note over PV: Libera active_alarm_owner -> transaction_idle.set()
    PA->>A: La consulta diferida de HA se reencola y envía al instante
```

---

## 5. Canal rápido de ACKs y manejo de timeouts

- **Canal rápido (`queue_message`)**: los mensajes `VIS_ACK`, `ADM_ACK` y `NAK` hacia un enlace `CONNECTED` se envían directamente sin pasar por la espera `rts` de mensajes `VIS_BBA`. Así, un enlace nunca retrasa la confirmación de un paquete entrante por estar esperando el ACK de un paquete saliente previo.
- **Timeouts consecutivos (`ACK_TIMEOUT = 5 s`)**: la alarma puede acumular `ACK_TIMEOUT_DISCONNECT_THRESHOLD = 6` mensajes sin confirmar (30 s) sin perder el enlace, y este solo se cierra si además ha estado en silencio `ACK_TIMEOUT_QUIET_SECONDS = 60 s` tanto en el enlace TCP como en `/scripts/update.php`. Así un panel ocupado (por ejemplo capturando imágenes de la cámara PIR) conserva su sesión; un socket medio abierto sigue disparando `REQUEST_DISCONNECT` y `WATCHDOG_TIMEOUT` queda como red de seguridad.
- **Watchdog de inactividad (`WATCHDOG_TIMEOUT = 120 s`)**: cierra un enlace del panel sin tráfico recibido, pero también acepta el polling de `/scripts/update.php` como señal de vida. Un panel que satura su enlace o se recupera de una reconexión sigue polleando aunque esté mudo en el socket, y cortarlo obligaría a reconectar y a que PowerManage reenvíe su barrido completo de settings cada dos minutos.
- **Mensajes sin espera de ACK**: la telemetría de estado del proxy (`0d e0`) hacia HA y el reenvío pasivo de eventos hacia `ALARM_MONITOR` (cuando `requires_ack=False`) no retienen el pipeline.

---

## 6. Modo Stealth y Modo Download

Cuando Home Assistant solicita descargar la EPROM o entra en modo descarga (`0d 09 f6 0a` o clase `24`), el proxy protege la sesión aislando temporalmente al cloud:

```mermaid
flowchart TD
    D1["HA envía DOWNLOAD (0d 09 f6 0a) o 0x24"] --> D2["Proxy activa stealth_mode = True"]
    D2 --> D3["Desconecta VISONIC (disconnected_mode = True)"]
    D3 --> D4["Proxy responde ACKs locales y sirve la EPROM a HA<br/>(Watchdog Stealth = 45s sin tráfico de HA)"]
    D4 -->|"HA envía EXIT_DOWNLOAD (0d 0f f0 0a)<br/>o expira STEALTH_MODE_TIMEOUT (45s)"| D5["stealth_mode = False -> Reconecta VISONIC"]
    D5 --> D6["CM.send_init_message() (b0 17 51 ...)<br/>con origin_owner = VISONIC"]

```

---

## 7. Ciclo de vida

1. `run.py` resuelve la configuración (primero las opciones del add-on, después las variables de entorno), configura el logging, valida o genera los certificados TLS en `/data/certs` (add-on) o `certs/` (standalone) y arranca `ConnectionManager`.
2. `ConnectionManager.start()` abre el listener `ALARM`, el webserver HTTPS en `8443` más su puerto secundario de panel `8442` (`WEBSERVER_ALT_PORT`) y el listener `ALARM_MONITOR` (TCP `:5002` o WebSocket `:8082` según `WEBSOCKET_MODE`). Los puertos `5001`, `8442` y `8443` se abren **siempre**; el único que conmuta es el del monitor.
3. Se crea una conexión cliente `VISONIC` por cada alarma conectada (`start_client_connection`) y se cierra cuando su alarma desaparece.
4. `SIGINT`/`SIGTERM` cancelan la tarea del runner, que llama a `ConnectionManager.stop()`: las centrales conectadas reciben un `DISCONNECT_MESSAGE` limpio (`0d ad 0a …`), se cierran los sockets y se detienen los listeners, de forma que el panel retoma el polling HTTPS y reconecta por sí mismo.

---

## 8. Referencia rápida de mensajes y puertos

| Puerto / Canal | Protocolo | Formato | Uso |
| :--- | :--- | :--- | :--- |
| `8443` | HTTPS (`Webserver`) | JSON (`/scripts/update.php`) | Polling del panel; reenvío con pool TLS y `ka_time <= 10 s`. |
| `8442` | HTTPS (`Webserver`, mismo handler) | Cuerpo del fotograma (`/scripts/pir_film.php`) | Segundo puerto orientado al panel. Sirve el endpoint del film con el mismo handler que `8443`, lo reenvía a PowerManage con 20 s de margen (`502` si falla) y guarda copia local más evento `new_image` para Home Assistant. **En el hardware probado el módulo nunca subió el film aquí**: intentaba alcanzar PowerManage, así que este puerto por sí solo no hace funcionar el vídeo de la app. Ver [camera-video.md](camera-video.md). |
| `5001` (`ALARM`) | TCP (`ServerConnection`) | PowerLink 3.1 (`\n` + CRC16 + LEN + datos + `\r`) | Enlace persistente con la central de alarma (`TCP_NODELAY`). |
| `5001` (`VISONIC`) | TCP (`ClientConnection`) | PowerLink 3.1 | Enlace persistente hacia PowerManage (`TCP_NODELAY`). |
| `5002` (`ALARM_MONITOR`) | TCP (`ServerConnection`) | Binario raw (`0x0d ... 0x0a`) | Integración HA en modo Socket (`ShaneGooseman/visonic` — recomendada — o `davesmeghead/visonic`), reensamblado con `_extract_raw_frames`. |
| `8082` (`ALARM_MONITOR`) | WebSocket (`WebsocketServer` + `VisonicClient`) | JSON (ver [websocket-api.md](websocket-api.md)) | Integración HA en modo WebSocket (`msp1974/visonic_powerlink`). |
| `e0` / `e1` | Interno proxy ↔ HA | Binario (`0d e0 ...` / `0d e1 ...`) | Telemetría de estado (`e0`) y comandos de control como Stealth (`e1`). |

La elección de modo y los pasos de instalación están en [install.md](install.md); la tabla de decisión modo/puerto se mantiene en `DOCS.md` (esta tabla solo relaciona puertos con código).

---

## 9. Constantes que definen el comportamiento

| Constante | Valor | Origen | Efecto |
| :--- | :--- | :--- | :--- |
| `ACK_TIMEOUT` | `5 s` | `visonic_proxy/const.py:50` | Espera máxima de ACK antes de liberar el pipeline. |
| `ACK_TIMEOUT_DISCONNECT_THRESHOLD` | `6` | `visonic_proxy/const.py:55` | Mensajes sin confirmar que se toleran antes de poder cerrar el enlace. |
| `ACK_TIMEOUT_QUIET_SECONDS` | `60 s` | `visonic_proxy/const.py:56` | Silencio en TCP y HTTPS exigido para cerrar un enlace obsoleto. |
| `IMAGE_TRANSFER_QUIET_SECONDS` | `90 s` | `visonic_proxy/const.py:63` | Ventana que abre una petición de imagen `0xAD 0x0B`, durante la cual se descartan las peticiones de HA al panel. |
| `IMAGE_TRANSFER_WARN_SECONDS` | `60 s` | `visonic_proxy/const.py:65` | Aviso único cuando una petición de imagen no produjo ningún fotograma. |
| `WATCHDOG_TIMEOUT` | `120 s` | `const.py:49` | Un enlace sin tráfico recibido y sin polling HTTPS del panel se cierra. |
| `STEALTH_MODE_TIMEOUT` | `45 s` | `const.py:52` | Red de seguridad que reconecta el cloud si HA no libera stealth. |
| `STEALTH_REENTRY_MIN_SECONDS` | `60 s` | `const.py:65` | Un bucle de reintentos de descarga no puede volver a entrar en stealth (y tumbar el enlace con la nube) antes de este tiempo. |
| `TRANSACTION_WINDOW_SECONDS` | `2.0 s` | `const.py:71` | Ventana máxima de propiedad de `active_alarm_owner`. |
| `MAX_PANEL_KA_TIME` | `10 s` | `connections/webserver.py:36` | Tope del `ka_time` devuelto al panel. |
| `KEEPALIVE_TIMER` | `32 s` | `const.py:48` | Se envía keepalive tras ese silencio. |
