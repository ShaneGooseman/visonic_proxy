# Desarrollo

**Idioma:** Español | [English](../development.md) · **Sincronizado:** 1.4.7

Todo lo necesario para modificar este proxy con seguridad: estructura, comandos, CI y checklist de release. Los comandos de abajo son los que ejecuta la CI, así que una ejecución local en verde implica una build en verde.

## Estructura del repositorio

```
visonic_proxy/            paquete (run.py es el punto de entrada)
  connections/            listeners (ALARM, ALARM_MONITOR), cliente del cloud, servidor HTTPS, WebSocket
  managers/               flow manager, router de mensajes, mapper de msg_id, gestores de comandos/almacenamiento
  transcoders/            códecs B0/estándar, framing PowerLink 3.1 y referencias CRC16
  helpers/               resolución de opciones/variables del add-on, certificados TLS, CRC16, redacción
tests/                    suites unittest y _stubs.py
docs/                     documentación (EN) y docs/es/ (ES)
docs/es/                  espejo en español de docs/
rootfs/run.sh             entrypoint del add-on, copiado a /run.sh por el Dockerfile
scripts/                  scripts locales de ayuda (build, start)
translations/             traducciones de opciones del add-on (en.yaml, es.yaml)
config.yaml               manifiesto del add-on, esquema de opciones y puertos
build.yaml / Dockerfile   definición de la imagen
```

## Preparación

```bash
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt ruff mypy
```

Se requiere Python **3.12+** (`requires-python = ">=3.12"`); la CI ejecuta 3.12 y 3.13.

## Comprobaciones

```bash
# Tests unitarios (68 tests, 8 suites)
python -m unittest discover -s tests -v

# Linting
python -m ruff check visonic_proxy

# Tipado estático (el alcance exacto que usa la CI)
python -m mypy --ignore-missing-imports \
  visonic_proxy/const.py \
  visonic_proxy/events.py \
  visonic_proxy/logger.py \
  visonic_proxy/message.py \
  visonic_proxy/proxy.py \
  visonic_proxy/helpers/env.py \
  visonic_proxy/helpers/ssl.py \
  visonic_proxy/helpers/crc16.py \
  visonic_proxy/connections/protocol.py \
  visonic_proxy/managers/command_manager.py \
  visonic_proxy/managers/message_filter.py \
  visonic_proxy/managers/message_id_mapper.py \
  visonic_proxy/transcoders/b0_basic_decoder.py \
  visonic_proxy/transcoders/helpers.py \
  visonic_proxy/transcoders/pl31_decoder.py
```

Ejecutar una suite o un test concreto:

```bash
python -m unittest tests.test_concurrency_flow_and_mapper -v
python -m unittest tests.test_p0_security_and_stability.NombreClase.nombre_test -v
```

### Sobre los tests

- Las suites son tests unitarios con objetos de Home Assistant/WebSocket simulados (`tests/_stubs.py`); nunca abren un socket contra un panel real.
- `test_concurrency_flow_and_mapper.py` cubre pipelines por enlace, la deferencia no bloqueante de HA y `TCP_NODELAY`; las suites `test_p0_*`, `test_p1_*` y `test_p2_*` cubren las correcciones de seguridad, fiabilidad y ciclo de vida del add-on.
- Si un test necesita un directorio temporal y el entorno bloquea su creación (algunos sandboxes), es un error de entorno y no una regresión: reprodúcelo fuera del sandbox antes de investigar.

## CI

| Workflow | Disparador | Qué hace |
| :--- | :--- | :--- |
| `.github/workflows/ci.yml` | push a `main`/`dev`, pull requests | Matriz Python 3.12/3.13 → `unittest`, `ruff check visonic_proxy`, `mypy` (15 módulos). |
| `.github/workflows/test.yml` | release publicada, push a `main` | Build de prueba con el builder de Home Assistant para cada arquitectura de `build.yaml`. |

## Convenciones

- **El código, los identificadores, los mensajes de log y las claves de opción/servicio se mantienen en inglés.** La documentación de usuario es bilingüe (EN canónico, espejo ES).
- Mantén el camino asíncrono sin bloqueos: nada de `time.sleep`, HTTP síncrono ni E/S de fichero bloqueante; usa `asyncio.to_thread` para las llamadas bloqueantes inevitables.
- Empareja siempre la creación con la liberación de recursos (sockets, tareas, listeners, sesiones) y cancela tareas al desconectar.
- Las constantes nuevas de protocolo van en `visonic_proxy/const.py`; todo timeout nuevo debe documentarse en [architecture.md](architecture.md#9-constantes-que-definen-el-comportamiento).
- Registra secretos a través de `redact_config_value`; nunca añadas tokens ni credenciales a líneas de log, URLs o diagnósticos.

## Mapa de documentación

Cada dato tiene un único documento propietario; el resto enlaza a él.

| Dato | Propietario |
| :--- | :--- |
| Elección de modo/puerto para Home Assistant | [`DOCS.md`](../../DOCS.md) (y su espejo en español) |
| Opciones, defaults y configuración del panel | [install.md](install.md) |
| Comportamiento del protocolo, timeouts y ciclo de vida | [architecture.md](architecture.md) |
| Imágenes de cámaras PIR y vídeo *bajo demanda* (comportamiento verificado, diagnóstico, alternativas) | [camera-video.md](camera-video.md) |
| Contrato de petición/respuesta WebSocket | [websocket-api.md](websocket-api.md) |
| Comparativa con upstream | [fork-changes.md](fork-changes.md) |
| Comandos de verificación | [development.md](development.md) y [fork-changes.md](fork-changes.md#10-cómo-verificarlo) |
| Historial de versiones | [`CHANGELOG.md`](../../CHANGELOG.md) |

Orden de lectura para quien llega nuevo: [`README.es.md`](../../README.es.md) → [install.md](install.md) → [architecture.md](architecture.md).

## Reglas de documentación

1. Cada documento lleva una línea `Sincronizado: <versión>` y un selector de idioma.
2. Un cambio de contenido se hace **en ambos idiomas en el mismo commit**.
3. Cada dato tiene un único documento propietario; el resto enlaza a él (ver la tabla anterior).
4. Las afirmaciones sobre comportamiento citan `archivo:línea` para poder reverificarlas tras un refactor.

## Checklist de release

1. Actualiza la versión en **tres** sitios: `config.yaml` (`version`), `visonic_proxy/__init__.py` (`__VERSION__`) y `Dockerfile` (`io.hass.version`).
2. Añade la entrada en `CHANGELOG.md` (Added / Changed / Fixed / Removed) para la nueva versión.
3. Actualiza el badge de versión y las líneas `Sincronizado`/`Last synced` de la documentación, en ambos idiomas.
4. Ejecuta las tres comprobaciones y confirma que los resultados coinciden con el baseline anterior.
5. Confirma que los enlaces de la documentación resuelven: cada enlace Markdown relativo debe apuntar a un archivo existente.
6. Haz commit, etiqueta y publica la release; el workflow del builder genera la imagen.
