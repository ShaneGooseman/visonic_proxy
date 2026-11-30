# Por qué este fork

**Idioma:** Español | [English](../fork-changes.md) · **Sincronizado:** 1.4.7

`visonic_proxy` es un fork de [`msp1974/visonic_proxy`](https://github.com/msp1974/visonic_proxy) de **Mark Parker**, tomado en el commit upstream `7946a4c` (upstream `v1.1.2`). Esta página resume qué ha cambiado y, sobre todo, **cómo se puede comprobar cada afirmación**. Cada referencia apunta a código de este repositorio en la versión 1.4.7, y la sección 10 recoge los comandos exactos y el resultado de la última verificación.

Nada de esto es una reescritura por reescribir: el objetivo del fork es que el proxy sobreviva a un uso concurrente real (app móvil de Visonic + Home Assistant + panel), que es justo donde el diseño upstream era más frágil.

## 1. Resumen

| Área | Upstream `v1.1.2` | Este fork `1.4.7` | Evidencia |
| :--- | :--- | :--- | :--- |
| Ruta de envío | Un único `sender_queue`, un `rts` y un `ack_awaiter` compartidos por todos los enlaces | Un `_LinkSendPipeline` (cola, `rts`, `ack_awaiter`) por enlace: `ALARM`, `VISONIC`, `ALARM_MONITOR` | `managers/flow_manager.py:99-141` |
| Arbitraje HA vs cloud | Sin arbitraje: un ACK lento del cloud bloquea la única cola | Las peticiones de HA que llegan durante una transacción `VISONIC` se difieren sin bloquear ningún pipeline; la propiedad se libera en cuanto el panel responde | `flow_manager.py:696`, `:1051`, `:820-823` |
| ACKs | Todo espera en la misma cola, incluidos los ACK | `VIS_ACK`/`ADM_ACK`/`NAK` usan un canal rápido cuando el destino está `CONNECTED` | `flow_manager.py:739` |
| `msg_id` | Secuencia compartida | Secuencias independientes por enlace con tablas de correlación acotadas y tramas reconstruidas (CRC16 y longitud recalculados) | `managers/message_id_mapper.py`, `flow_manager.py:918-969` |
| Reensamblado de tramas | Sin reensamblado | Buffers PowerLink 3.1 y raw `0x0d..0x0a` por cliente, incluidos payloads con `0x0a` | `flow_manager.py:271`, `:337` |
| Latencia de socket | Nagle activo en todos los sockets | `TCP_NODELAY` en el listener del panel y en el cliente del cloud | `connections/server.py:147`, `connections/client.py:118` |
| Reenvío HTTPS | Nueva petición `requests` en cada polling | `requests.Session` persistente por hilo con pool de 4 conexiones | `connections/webserver.py:69-86` |
| Keepalive del panel | `ka_time` de upstream sin tocar | Limitado a 10 s para que el panel reconecte rápido tras reiniciar el proxy | `webserver.py:36`, `:175-177` |
| Apagado | Cierre abrupto de sockets | `DISCONNECT_MESSAGE` limpio PowerLink 3.1 antes de cerrar, para que el panel retome el polling | `connections/manager.py:118-163` |
| Enlaces obsoletos | Solo el watchdog de 120 s | Los `ACK_TIMEOUT` disparan `REQUEST_DISCONNECT` solo si la alarma también está en silencio en TCP y HTTPS | `flow_manager.py:1057-1113` |
| Higiene asíncrona | Bucles `asyncio.sleep`, temporizadores con `datetime` | `asyncio.Event` + `asyncio.wait_for`, `Queue.join()`, `time.monotonic()` | `connections/visonic_client.py:460-505`, `:222`, `connections/watchdog.py:73` |
| Seguridad | Sin límite de tamaño, sin contención de rutas, comparación de token en claro, secretos en logs de depuración | Límite de 16 MiB (`413`), petición mal formada `400`, protección de path traversal con escritura no bloqueante, `hmac.compare_digest`, secretos redactados, clave con permisos `0600` | `httpserver/utils.py:116`, `httpserver/server.py:328-341`, `webserver.py:306-313`, `websocket.py:163`, `helpers/env.py:31-35`, `helpers/ssl.py:57-58` |
| Tests y CI | Ninguno | 9 suites, 79 tests, Ruff, MyPy (15 módulos tipados), matriz Python 3.12/3.13 | `.github/workflows/ci.yml`, sección 10 |
| Empaquetado | `setup.py` más una lista de dependencias duplicada | Un único `pyproject.toml` con versión dinámica desde `visonic_proxy.__VERSION__` | `pyproject.toml:29-33` |
| Estructura | Plana | `docs/`, `scripts/`, `rootfs/`, `tests/` | árbol del repositorio |
| UX del add-on | Opciones planas, sin traducciones | Opciones anidadas `websocket:` con compatibilidad, campo `password?`, traducciones ES/EN y `DOCS.md` del add-on | `config.yaml:24-40`, `helpers/env.py:117-126`, `translations/` |

## 2. Concurrencia: una sola cola no basta

El proxy tiene tres interlocutores con latencias muy distintas: el panel (LAN, milisegundos), Home Assistant (LAN o localhost) y PowerManage (WAN, decenas o cientos de milisegundos, a veces peor). Upstream mantenía un único `sender_queue`, un único `rts` y un único `ack_awaiter`, así que un mensaje pendiente del cloud bloqueaba todos los demás enlaces hasta su ACK o hasta agotar el `ACK_TIMEOUT` de 5 s.

Este fork lo sustituye por un `_LinkSendPipeline` por enlace (`flow_manager.py:99-141`) y añade dos comportamientos que importan en la práctica:

- **ACKs por canal rápido** (`:739`): un ACK es contabilidad de protocolo, no carga útil. Si su destino ya está `CONNECTED` se escribe de inmediato en lugar de encolarse detrás de un `VIS_BBA` que espera su propio ACK. Sin esto, dos enlaces pueden bloquearse mutuamente esperando confirmaciones.
- **Arbitraje no bloqueante** (`:696`, `:820-823`): cuando el cloud posee el panel (`active_alarm_owner == VISONIC`, ventana `TRANSACTION_WINDOW_SECONDS = 2.0 s`), la petición de Home Assistant se traslada a una tarea auxiliar y se reencola en lugar de fallar o bloquear. La propiedad se libera en cuanto el panel responde al cloud (`:1051`), así que HA no espera el ACK del cloud, solo la respuesta del panel.

### Aislamiento de `msg_id`

PowerLink 3.1 espera `msg_id` secuenciales por enlace TCP. Con HA inyectando comandos mientras el cloud habla con el mismo panel, una secuencia compartida se desincroniza y el panel empieza a descartar o correlacionar mal las tramas. `MessageIdMapper` mantiene dos secuencias independientes con tablas de correlación acotadas (256 entradas) y las reinicia por enlace, y la trama saliente se reconstruye con `build_powerlink31_message`, que recalcula longitud y CRC16 (`flow_manager.py:918-969`).

## 3. Robustez de protocolo

- **Reensamblado de tramas** (`flow_manager.py:271`, `:337`): TCP es un flujo. Upstream asumía que una lectura equivalía a una trama, lo que falla con paquetes concatenados o fragmentados y con payloads que contienen legítimamente `0x0a` (`ENROL`, `B0`, `SETTIME`). El fork mantiene buffers por `(conexión, cliente)` tanto para el framing PowerLink 3.1 como para el framing binario raw usado en `5002`.
- **HELLO durante la reconexión** (CHANGELOG 1.3.2, 1.3.5): las primeras tramas del panel se retienen mientras el cliente del cloud está en `CONNECTING` y se entregan al completarse el handshake, y las respuestas `b0 03 51`/`b0 03 0f` del panel conservan `origin_owner = VISONIC` para que no se descarten localmente.
- **Tope de keepalive** (`webserver.py:36`, `:175-177`): el `ka_time` del panel se limita a 10 s, de modo que una sesión obsoleta se reintenta en vez de dejar al panel inactivo con el valor que devuelve PowerManage.

## 4. Reconexión y ciclo de vida

- Los `ACK_TIMEOUT` disparan `REQUEST_DISCONNECT` solo cuando la alarma lleva además 60 s en silencio tanto en TCP como en HTTPS (`flow_manager.py:1057-1113`), así se sigue cerrando un socket medio abierto pero un panel ocupado (captura de imágenes PIR) conserva el enlace.
- `ConnectionManager.stop()` envía el `DISCONNECT_MESSAGE` PowerLink 3.1 a cada panel conectado (`manager.py:118-163`) para que el panel vuelva al polling HTTPS y reconecte por sí mismo al add-on reiniciado.
- `SIGINT`/`SIGTERM` se gestionan en `run.py` con un apagado cooperativo de la tarea del runner y de `ConnectionManager.stop()`.
- El modo stealth conserva su timeout de seguridad de 45 s (`const.py:52`): si Home Assistant nunca lo libera, el cloud se reconecta automáticamente.

## 5. Refuerzo de seguridad

| Corrección | Ubicación |
| :--- | :--- |
| Path traversal y truncado por `\r\n` en el tratamiento de imágenes de cámara, con la escritura fuera del event loop | `webserver.py:306-313` |
| Límite de `Content-Length` de 16 MiB (`413`) y rechazo de peticiones mal formadas (`400`) | `httpserver/utils.py:116`, `httpserver/server.py:328-341` |
| Token Bearer comparado con `hmac.compare_digest`; `401` si no coincide | `websocket.py:154-172` |
| Secretos redactados en los logs (`WEBSOCKET_AUTH_KEY`) | `helpers/env.py:15`, `:31-35`, `run.py:97` |
| Certificados persistentes en `/data/certs`, número de serie criptográfico y clave privada `0600` | `helpers/ssl.py:12`, `:42`, `:57-58` |
| El esquema del add-on marca la clave de autenticación como `password?` | `config.yaml:38` |

## 6. Higiene asíncrona

Upstream usaba bucles `asyncio.sleep` para esperar respuestas y vaciar colas, lo que consume ciclos y añade latencia fija. El fork espera sobre eventos y finalización de cola (`visonic_client.py:460-505`, `:222`) y usa `time.monotonic()` para los temporizadores (`watchdog.py:73`, `server.py:158`), de modo que un cambio de reloj no puede alargar ni colapsar un timeout.

## 7. Puertas de calidad

- `tests/` contiene ocho suites: `test_concurrency_flow_and_mapper.py`, `test_p0_security_and_stability.py`, `test_p1_reliability_and_addon.py`, `test_p2_cleanup_and_events.py`, `test_storage_and_websocket.py`, `test_webserver.py`, `test_httpserver_transport.py`, `test_stealth_guard.py`.
- La CI (`.github/workflows/ci.yml`) ejecuta `unittest`, `ruff check visonic_proxy` y `mypy` en Python 3.12 y 3.13.
- El alcance de MyPy es una lista explícita de 15 módulos tipados, no todo el árbol (ver limitaciones).

## 8. Empaquetado y UX del add-on

- `pyproject.toml` es la única fuente de metadatos; la versión se lee de `visonic_proxy.__VERSION__`.
- Las opciones del add-on se agrupan en `websocket: {enabled, ssl, auth_key}`, mientras que las claves planas, los ficheros de opciones antiguos y las variables de entorno siguen funcionando (`helpers/env.py:117-126`).
- Los nombres de opción, las descripciones y las notas de puertos están traducidos a español e inglés (`translations/es.yaml`, `translations/en.yaml`) y la pestaña Documentación del add-on renderiza `DOCS.md`.
- Solo se construyen `aarch64` y `amd64` (`config.yaml`, `build.yaml`), en línea con la imagen publicada.

## 9. Documentación

Este fork también rehizo su propia documentación: un conjunto bilingüe EN/ES con una única fuente de verdad por tema (`DOCS.md` para la elección de modo/puerto, [install.md](install.md) para la puesta en marcha, [architecture.md](architecture.md) para el flujo de mensajes, [websocket-api.md](websocket-api.md) para la API y [development.md](development.md) para quien contribuya), y el texto heredado del upstream se corrigió en lugar de copiarse (ver sección 11).

## 10. Cómo verificarlo

Desde la raíz del repositorio:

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

Última verificación: **29-11-2026** (versión 1.4.7), Python 3.13.17:

| Comando | Resultado |
| :--- | :--- |
| `python -m unittest discover -s tests` | `Ran 79 tests` → 6 errores de entorno en el equipo de verificación (permisos de `tempfile` bajo sandbox, `requests` no instalado); la CI ejecuta la suite completa en verde en Python 3.12 y 3.13 |
| `python -m ruff check visonic_proxy` | `All checks passed!` |
| `python -m mypy …` (15 módulos) | `Success: no issues found in 15 source files` |

## 11. Qué se corrigió en la documentación heredada

| Corrección | Motivo |
| :--- | :--- |
| Puertos a bloquear a PowerManage `5001` y `8442` → **`5001`, `8442` y `8443`** | El proxy habla con PowerManage por `8443` (`const.py`, `WEBSERVER_PORT`) y además sirve `8442` para las subidas de fotogramas de cámara del panel (`WEBSERVER_ALT_PORT`). |
| «Requires Python 3.12» → **3.12+** (contenedor en 3.13) | `pyproject.toml` declara `>=3.12`; la imagen es `3.13-alpine3.21`. |
| `./run.py` dentro de `visonic_proxy/` → **`python -m visonic_proxy.run`** | No existe `run.py` en la raíz del repositorio. |
| `websocket_auth_key` / `websocket_ssl` → **`websocket.auth_key` / `websocket.ssl`** | El esquema del add-on se anidó en 1.3.0; los nombres planos solo sobreviven como entrada compatible. |
| «Las imágenes se envían como mensaje binario WebSocket» → **`new_image` en JSON con el contenido en hex** | `websocket.py:258-265`. |
| TODO heredado del upstream sobre requisitos del panel para imágenes PIR | Sustituido por el comportamiento verificado y una nota explícita de *no verificado*. |

## 12. Limitaciones conocidas

- Sigue en **beta** y solo para paneles **PowerMaster** con módulo PowerLink 3.1 (probado en PM10 y PM30).
- No hay test de integración contra un panel real ni contra la integración de Home Assistant: las suites son tests unitarios con stubs (`tests/_stubs.py`).
- MyPy cubre 15 módulos, no todo el paquete.
- El protocolo del cloud de Visonic está ingeniería inversa; un cambio del fabricante puede romperlo de formas que ningún test puede prever.

## 13. Atribución y licencia

Trabajo original © **Mark Parker (`@msp1974`)**, con licencia MIT (ver [LICENSE](../../LICENSE)). El código del servidor HTTP en `visonic_proxy/connections/httpserver/` deriva de trabajo con licencia Apache-2.0; ver [NOTICE](../../NOTICE) y las cabeceras de los ficheros.
