# Arquitectura y Flujo de Mensajes en `visonic_proxy`

Este documento describe de forma visual cómo circulan los mensajes entre la **central de alarma (PowerMaster / PowerLink 3.1)**, **Home Assistant (`ALARM_MONITOR`)** y el **cloud de Visonic PowerManage (`VISONIC`)**, incluyendo el control de concurrencia, la traducción de `msg_id` y la gestión de errores.

---

## 1. Visión general de conexiones y pipelines

El proxy actúa como intermediario TCP/HTTPS con **pipelines de envío independientes por cada enlace** (`ALARM`, `VISONIC`, `ALARM_MONITOR`). De este modo, la latencia WAN del cloud de Visonic no bloquea el tráfico LAN hacia la alarma ni hacia Home Assistant.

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

---

## 2. Arranque y conexión inicial (HTTPS + TCP)

Antes de abrir el socket TCP en el puerto `5001`, el panel consulta periódicamente por HTTPS a `/scripts/update.php`. El proxy reenvía la consulta a PowerManage (reutilizando sesiones TLS persistentes) y controla cuándo el panel debe conectarse.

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
        Note over W: Si Visonic sigue CONNECTING, la cola retiene HELLO<br/>hasta completar el handshake (máx. 15s)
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

## 4. Concurrencia simultánea: Cloud vs Home Assistant

Cuando **Visonic Cloud** y **Home Assistant** envían peticiones a la alarma al mismo tiempo:

1. Si `VISONIC` tiene una transacción activa (`active_alarm_owner == VISONIC`, ventana máxima `TRANSACTION_WINDOW_SECONDS = 2.0 s`), la petición `ALARM_MONITOR -> ALARM` se difiere en una tarea auxiliar (`_requeue_after_transaction`) **sin bloquear** el pipeline de `ALARM` ni el de `VISONIC`.
2. En cuanto `VISONIC` confirma la respuesta de la alarma con su `VIS-ACK` (normalmente en decenas de ms), se llama a `release_alarm_transaction()` y la petición diferida de HA entra inmediatamente en la cola de `ALARM`.
3. Mientras `VISONIC` tarda en responder un ACK por latencia de Internet, el pipeline de `ALARM` y el de `ALARM_MONITOR` siguen completamente libres.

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
- **Timeouts consecutivos (`ACK_TIMEOUT = 5 s`)**: si la alarma no confirma `3` mensajes consecutivos (`_consecutive_ack_timeouts >= 3`), el proxy dispara `REQUEST_DISCONNECT` para cerrar el socket obsoleto y permitir que la alarma reconecte rápidamente en el siguiente ciclo HTTPS (`ka_time <= 10 s`).
- **Mensajes sin espera de ACK**: la telemetría de estado del proxy (`0d e0`) hacia HA y el reenvío pasivo de eventos hacia `ALARM_MONITOR` (cuando `requires_ack=False`) no retienen el pipeline.

---

## 6. Modo Stealth y Modo Download

Cuando Home Assistant solicita descargar la EPROM o entra en modo descarga (`0d 09 f6 0a` o clase `24`), el proxy protege la sesión aislando temporalmente al cloud:

```mermaid
flowchart TD
    D1["HA envía DOWNLOAD (0d 09 f6 0a) o 0x24"] --> D2["Proxy activa stealth_mode = True"]
    D2 --> D3["Desconecta VISONIC (disconnected_mode = True)"]
    D3 --> D4["Proxy responde ACKs locales y gestiona EPROM con HA<br/>(Watchdog Stealth = 45s sin tráfico de HA)"]
    D4 -->|"HA envía EXIT_DOWNLOAD (0d 0f f0 0a)<br/>o expira STEALTH_MODE_TIMEOUT (45s)"| D5["stealth_mode = False -> Reconecta VISONIC"]
    D5 --> D6["CM.send_init_message() (b0 17 51 ...)<br/>con origin_owner = VISONIC"]
    D6 --> D7["Respuestas b0 03 51 / b0 03 0f se reenvían a VISONIC"]
```

---

## 7. Referencia rápida de mensajes y puertos

| Puerto / Canal | Protocolo | Formato | Uso |
| :--- | :--- | :--- | :--- |
| `8443` | HTTPS (`Webserver`) | JSON (`/scripts/update.php`) | Polling del panel; reenvío con pool TLS y `ka_time <= 10 s`. |
| `5001` (`ALARM`) | TCP (`ServerConnection`) | PowerLink 3.1 (`\n` + CRC16 + LEN + XML/datos + `\r`) | Enlace persistente con la central de alarma (`TCP_NODELAY`). |
| `5001` (`VISONIC`) | TCP (`ClientConnection`) | PowerLink 3.1 | Enlace persistente hacia PowerManage (`TCP_NODELAY`). |
| `5002` (`ALARM_MONITOR`) | TCP (`ServerConnection`) | Binario raw (`0x0d ... 0x0a`) | Integración HA en modo Socket (`ShaneGooseman/visonic` — recomendada — o `davesmeghead/visonic`), reensamblado con `_extract_raw_frames`. |
| `8082` (`ALARM_MONITOR`) | WebSocket (`WebsocketServer` + `VisonicClient`) | JSON (`docs/websocket_commands.md`) | Integración HA en modo WebSocket (`msp1974/visonic_powerlink`). |
| `e0` / `e1` | Interno proxy ↔ HA | Binario (`0d e0 ...` / `0d e1 ...`) | Telemetría de estado (`e0`) y comandos de control como Stealth (`e1`). |
