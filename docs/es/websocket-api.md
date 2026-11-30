# API WebSocket

**Idioma:** Español | [English](../websocket-api.md) · **Sincronizado:** 1.4.7

Referencia de la API JSON que expone el add-on en **modo WebSocket** (`websocket.enabled: true`), usada por la integración [`msp1974/visonic_powerlink`](https://github.com/msp1974/visonic_powerlink). Todo lo aquí descrito está verificado contra `visonic_proxy/connections/websocket.py` en la versión 1.4.7.

> **Puertos:** el servidor WebSocket escucha en `8082`. Los puertos `5001`, `8442` y `8443` pertenecen al panel y nunca se usan en la integración. La elección de modo está en [instalación](install.md).

## Conexión y autenticación

| Opción | Efecto |
| :--- | :--- |
| `websocket.enabled` | Selecciona modo WebSocket (`true`, puerto `8082`) en lugar del modo Socket TCP (`false`, puerto `5002`). |
| `websocket.ssl` | Sirve TLS en `8082` con los certificados de `/data/certs` (`cert.pem` / `private.key`, generados en el primer arranque). |
| `websocket.auth_key` | Si está definida, el handshake debe llevar `Authorization: Bearer <auth_key>`. |

- La cabecera se compara completa (`Bearer <key>`) en tiempo constante; si falta o no coincide, el handshake se rechaza con **HTTP 401**.
- Con `auth_key` vacía el servidor acepta **cualquier** cliente. Configura una clave siempre que el puerto sea accesible desde fuera del add-on.
- El certificado es autofirmado salvo que instales el tuyo, así que el cliente debe aceptarlo.

## Sobres de petición y respuesta

Toda petición es un objeto JSON con un campo `request`:

```json
{"request": "<peticion>", "<parametro>": "<valor>"}
```

Las respuestas se envían por la misma conexión como objetos JSON. No hay identificador de petición: los datos asíncronos se correlacionan con `subscribe`.

Respuestas de error:

| Situación | Respuesta |
| :--- | :--- |
| No es un objeto JSON o falta `request` | `{"error": "invalid request", "message": "Request must be a JSON object with a 'request' field"}` |
| JSON mal formado | `{"error": "invalid request", "message": "<error de json>"}` |
| Nombre de petición desconocido | `{"error": "invalid request", "message": "<nombre> is not a valid request"}` |
| Petición antes de que la caché del panel esté lista | `{"error": "unable to service request", "message": "server not initialised"}` |

**Inicialización:** tras la primera conexión del panel, el cliente tarda aproximadamente 5–10 s en calentar la caché. Hasta entonces solo se sirven `status`, `subscribe` y `unsubscribe`; el resto devuelve `server not initialised`.

## Envíos asíncronos

| Envío | Forma | Cuándo |
| :--- | :--- | :--- |
| Mensaje suscrito | `{"subscribed_message": {"command": "54", "datetime": "AAAA-MM-DD HH:MM:SS", "message": <decodificado>, "data": <raw>}}` | Se recibe del panel un comando al que estás suscrito. |
| Nueva imagen de cámara | `{"new_image": {"image_info": <info>, "image": "<hex>"}}` | Llega una imagen de cámara PIR (el contenido va en **hex dentro del JSON**, no como trama binaria). |
| Estado difundido | Objeto de estado del panel (misma forma que la respuesta de `status`) | Después de acciones que refrescan el estado (por ejemplo un bypass correcto o una difusión de estado del proxy). |

## `status`

Devuelve el estado cacheado del panel; en esta petición se refrescan antes los datos clave.

```json
{"request": "status"}
```

## `subscribe` / `unsubscribe`

Las suscripciones son **por conexión**: se guardan asociadas al id del WebSocket y se descartan al cerrar la conexión.

```json
{"request": "subscribe", "commands": "54"}
{"request": "subscribe", "commands": ["13", "54"]}
{"request": "unsubscribe", "commands": "54"}
{"request": "unsubscribe", "commands": ["13", "54"]}
{"request": "unsubscribe", "commands": "all"}
```

Respuesta: `{"result": "success", "subscriptions": ["13", "54"]}` (`[]` tras `all`).

## `command`

Solicita un comando B0 de estado y devuelve su respuesta decodificada. El id debe ser una cadena hexadecimal; `06`, `17`, `35`, `42`, `51` y `6a` se rechazan porque no deben consultarse.

```json
{"request": "command", "id": "0a"}
```

Respuesta: `{"command": "0a", "name": "<nombre del comando>", "result": <decodificado>}`, o el error `invalid request` descrito arriba.

## `setting`

Solicita un ajuste de Command35/42 y devuelve su respuesta decodificada. Los ajustes `83` y `413` se rechazan por destructivos.

```json
{"request": "setting", "id": 1, "use_42": false}
```

Respuesta: `{"setting": 1, "name": "<nombre del ajuste>", "result": <decodificado>}`.

## `all_commands` / `all_settings`

Recorre la lista completa de comandos o de ajustes. `known_only` (por defecto `true`) limita el recorrido a las listas documentadas en lugar de sondear de forma incremental; `use_42` solo aplica a ajustes. Las entradas destructivas y las no consultables se omiten siempre.

```json
{"request": "all_commands", "known_only": true}
{"request": "all_settings", "known_only": true, "use_42": false}
```

## `siren`

Hace sonar o silencia la sirena usando el código de usuario maestro del panel.

```json
{"request": "siren", "action": "sound"}
{"request": "siren", "action": "mute"}
```

Esta petición no devuelve respuesta; comprueba el resultado con `status` o con una suscripción.

## `turn_on` / `turn_off`

Anula (bypass) una zona o activa una salida PGM. El identificador es un entero.

```json
{"request": "turn_on",  "type": "bypass", "zone": 4}
{"request": "turn_off", "type": "bypass", "zone": 4}
{"request": "turn_on",  "type": "pgm", "pgm_id": 1}
{"request": "turn_off", "type": "pgm", "pgm_id": 1}
```

Si tiene éxito, se devuelve la petición original con `"result": "success"`; un bypass correcto además difunde el estado.

## `arm`

Arma o desarma el panel. `code` es opcional (si se omite se usa el código de usuario maestro) y `partition` es una máscara de bits de las particiones afectadas, con valor por defecto `7` (las tres).

```json
{"request": "arm", "state": 5, "partition": 7, "code": "1234"}
```

| Estado | Significado |
| :--- | :--- |
| `0` | Desarmar |
| `4` | Armar Home |
| `5` | Armar Away |
| `14` | Armar Instant Home |
| `15` | Armar Instant Away |

Respuesta: `{"request": "arm", "result": "success"}` o `{"request": "arm", "result": "failed"}`.

## `image`

Solicita una imagen a una zona con cámara PIR. El proxy responde de inmediato y la imagen llega después como envío `new_image`.

```json
{"request": "image", "zone": 2}
```

Respuesta: `{"request": "image", "result": "success"}`.

> **Comportamiento verificado (30-11-2026):** la petición llega al panel y el módulo la acepta (`IMAGE REQUEST: zone N, M frame(s)` en el log), pero el módulo sube el film a **PowerManage**, no al proxy, así que puede no llegar ningún envío `new_image`. El proxy retiene a Home Assistant durante `IMAGE_TRANSFER_QUIET_SECONDS` mientras espera y registra `No film frames received …` si no llega nada. Lee [camera-video.md](camera-video.md) antes de depurar esto: lista las firmas exactas del log, la regla de firewall que rompe la subida y las opciones.

## `send_raw_command`

Envía al panel una trama completa, tal y como la espera (por ejemplo `0d b0 01 6a 00 43 a0 0a`). No devuelve nada; el resultado solo se ve en el log.

```json
{"request": "send_raw_command", "cmd": "0d b0 01 6a 00 43 a0 0a"}
```

El comando debe ser una cadena hexadecimal válida; en caso contrario se devuelve `{"error": "invalid request", "message": "No valid hex command supplied"}`.

## Ver también

- [Arquitectura y flujo de mensajes](architecture.md) — cómo viajan estas peticiones hasta el panel y cómo se arbitra el acceso simultáneo desde la app de Visonic.
- [Instalación y configuración](install.md) — puertos, modos y opciones del add-on.
