# Visonic Proxy

[English](README.md) | **Español** · *Sincronizado: 1.4.7*

Un proxy para centrales Visonic PowerMaster con módulo **PowerLink 3.1**, para que la app móvil de Visonic (PowerManage) y Home Assistant puedan hablar con el mismo panel a la vez.

[![CI](https://github.com/ShaneGooseman/visonic_proxy/actions/workflows/ci.yml/badge.svg)](https://github.com/ShaneGooseman/visonic_proxy/actions/workflows/ci.yml)
![Versión](https://img.shields.io/badge/version-1.4.7-blue)
![Licencia](https://img.shields.io/badge/license-MIT-green)

> **Aviso de fork:** este repositorio es un fork de [`msp1974/visonic_proxy`](https://github.com/msp1974/visonic_proxy), creado y desarrollado originalmente por **Mark Parker (`@msp1974`)** (commit upstream `7946a4c`, `v1.1.2`). Se conservan los avisos originales de copyright y licencia: MIT para el proyecto ([LICENSE](LICENSE)) y Apache-2.0 para `visonic_proxy/connections/httpserver/` ([NOTICE](NOTICE)).

## Por qué este fork

El proxy upstream funciona, pero un panel es un recurso casi en serie con tres interlocutores de latencia muy distinta: la central en la LAN, Home Assistant en la LAN y PowerManage en la WAN. Este fork reconstruye el flujo alrededor de ese hecho:

- **Un pipeline de envío independiente por enlace** (`ALARM`, `VISONIC`, `ALARM_MONITOR`) más ACKs por canal rápido, de modo que la latencia WAN del cloud ya no bloquea al panel ni a Home Assistant.
- **Arbitraje no bloqueante** entre la app de Visonic y Home Assistant, con secuencias `msg_id` aisladas por enlace y recálculo de CRC16.
- **Robustez de protocolo**: reensamblado de tramas TCP (PowerLink 3.1 y raw `0x0d..0x0a`), gestión de HELLO entre reconexiones, `TCP_NODELAY`, `ka_time` acotado, desconexión limpia al apagar y recuperación de enlaces obsoletos tras tres timeouts de ACK.
- **Refuerzo de seguridad**: límite de petición de 16 MiB, validación `400`/`413`, protección de path traversal en imágenes de cámara, comparación de token en tiempo constante, secretos redactados y certificados TLS persistentes con claves `0600`.
- **Puertas de calidad**: 8 suites de tests (68 tests), Ruff, MyPy y matriz de CI en Python 3.12/3.13.

Comparativa completa y evidencias: **[docs/es/fork-changes.md](docs/es/fork-changes.md)**.

## Compatibilidad

| Integración de Home Assistant | `websocket.enabled` | Puerto para HA |
| :--- | :--- | :--- |
| [Visonic Alarm Panel](https://github.com/ShaneGooseman/visonic) — modo socket, **recomendada** (fork de `davesmeghead/visonic`, ajustado a este proxy) | `false` (Off) | **`5002`** |
| [Visonic Alarm Panel](https://github.com/davesmeghead/visonic) — modo socket | `false` (Off) | **`5002`** |
| [Visonic Powerlink](https://github.com/msp1974/visonic_powerlink) — modo WebSocket | `true` (On) | **`8082`** |

Los puertos `5001`, `8442` y `8443` son del panel (TCP PowerLink 3.1 y HTTPS); no los uses nunca en la integración de Home Assistant.

Diseñado solo para paneles **PowerMaster**; probado con **PowerMaster 10** y **PowerMaster 30**. El proyecto sigue en beta.

> **Limitación conocida (verificada el 30-11-2026):** el vídeo *bajo demanda* de la app móvil no funciona detrás del proxy en el hardware probado. El módulo sube el film de las cámaras directamente a PowerManage, y la regla de firewall que mantiene al panel fuera de PowerManage (imprescindible para el proxy) hace que esa subida falle. Los sensores del panel, su estado y el armado/desarmado siguen funcionando. Ver [docs/es/camera-video.md](docs/es/camera-video.md) para las evidencias y las opciones.

## Puesta en marcha rápida (add-on de Home Assistant)

1. **Ajustes → Complementos → Tienda de complementos → ⋮ → Repositorios**: añade `https://github.com/ShaneGooseman/visonic_proxy`, refresca e instala **Visonic Proxy**.
2. En **Configuración**, desactiva `websocket.enabled` para el modo socket (el valor de fábrica es `true`).
3. Apunta el panel a este add-on (`IP RCVR 2`, reporte `all *backup`) y bloquea el acceso del panel a PowerManage.
4. En Home Assistant, añade la integración Visonic por **Ethernet** en el puerto **`5002`**.

Configuración del panel paso a paso, detalles de firewall, instalación standalone/Docker y resolución de problemas: **[docs/es/install.md](docs/es/install.md)**.

## Configuración

| Opción | Default | Significado |
| :--- | :--- | :--- |
| `visonic_host` | `52.58.105.181` | Servidor PowerManage al que se conecta el proxy. |
| `websocket.enabled` | `true` | `true` = WebSocket en `8082`, `false` = socket TCP en `5002`. |
| `websocket.ssl` | `false` | TLS para el listener WebSocket (certificados en `/data/certs`). |
| `websocket.auth_key` | vacío | Token Bearer exigido en el handshake WebSocket. |
| `message_log_level` | `1` | `1` conexiones … `5` tramas completas de protocolo. |
| `log_level` | `info` | `debug`, `info`, `warning`, `error`, `critical`. |

Detalle y equivalencia con variables de entorno: [docs/es/install.md](docs/es/install.md#opciones).

## Seguridad

- En modo WebSocket configura `websocket.auth_key` **y** activa `websocket.ssl` siempre que el puerto `8082` sea accesible desde fuera del add-on; con la clave vacía se acepta cualquier cliente.
- Expón solo el puerto que necesite tu integración y mantén `5001`/`8442`/`8443` dentro de tu LAN.
- El proxy no guarda credenciales de Visonic: suplanta al panel frente a PowerManage, así que trata el acceso a sus puertos como acceso a tu alarma.

## Documentación

| Documento | Para |
| :--- | :--- |
| [docs/es/install.md](docs/es/install.md) | Instalación, configuración del panel, firewall y problemas. |
| [docs/es/architecture.md](docs/es/architecture.md) | Flujo de mensajes, pipelines, arbitraje y ciclo de vida. |
| [docs/es/camera-video.md](docs/es/camera-video.md) | Imágenes de cámaras PIR y vídeo *bajo demanda*: comportamiento verificado, diagnóstico y alternativas. |
| [docs/es/websocket-api.md](docs/es/websocket-api.md) | Referencia de la API JSON WebSocket. |
| [docs/es/fork-changes.md](docs/es/fork-changes.md) | Qué cambia respecto al upstream y cómo se verifica. |
| [docs/es/development.md](docs/es/development.md) | Tests, linters, CI y checklist de release. |

Las versiones en inglés están junto a cada documento (`README.md`, `DOCS.md`) y en [docs/](docs/).

Comprobaciones: `python -m unittest discover -s tests -v` y `python -m ruff check visonic_proxy` deben coincidir con la CI; la invocación completa de MyPy y la checklist de release están en [docs/es/development.md](docs/es/development.md).

## Incidencias

Repórtalas en <https://github.com/ShaneGooseman/visonic_proxy/issues>, con logs útiles (`message_log_level: 3` o superior), el modelo de panel y las versiones de firmware del panel y del módulo PowerLink.

## Licencia

MIT para el proyecto (© Mark Parker y colaboradores), Apache-2.0 para `visonic_proxy/connections/httpserver/`. Ver [LICENSE](LICENSE) y [NOTICE](NOTICE).
