# Instalación y configuración

**Idioma:** Español | [English](../install.md) · **Sincronizado:** 1.4.8

Esta guía lleva un panel PowerMaster con módulo PowerLink 3.1 hasta un proxy funcionando, bien como add-on de Home Assistant (recomendado) o en modo standalone/Docker. Los valores, defaults y puertos proceden de `config.yaml`, `visonic_proxy/const.py` y `rootfs/run.sh` en la versión 1.4.8.

## Requisitos

- Panel PowerMaster (probado con **PowerMaster 10** y **PowerMaster 30**) con módulo **PowerLink 3.1** instalado y dado de alta en un servicio de monitorización.
- Cuenta de Visonic PowerManage, que debe seguir activa: el proxy suplanta al panel frente a PowerManage para que la app móvil siga funcionando.
- Home Assistant OS o Supervised para la vía del add-on; Python 3.12+ o Docker para la vía standalone.
- Panel y Home Assistant en la misma LAN, con el panel capaz de alcanzar el host del add-on.
- La interceptación transparente requiere además una IPv4 reservada/estática para el panel y acceso a la red del host mediante `NET_ADMIN` (se detalla abajo). Está desactivada de forma predeterminada.

## Elige el modo primero

El add-on abre los puertos `5001`, `8442` y `8443` para el panel **siempre**. Solo conmuta el listener de Home Assistant:

| Integración de Home Assistant | `websocket.enabled` | Puerto para la integración |
| :--- | :--- | :--- |
| **Visonic Alarm Panel** (`ShaneGooseman/visonic`, recomendada) | `false` (Off) | **`5002`** (Socket TCP) |
| **Visonic Alarm Panel** (`davesmeghead/visonic`) | `false` (Off) | **`5002`** (Socket TCP) |
| **Visonic Powerlink** (`msp1974/visonic_powerlink`) | `true` (On) | **`8082`** (WebSocket) |

> `5001`, `8442` y `8443` son **exclusivos del panel**. No los introduzcas nunca en la integración de Home Assistant.
> El add-on se instala con `websocket.enabled: true`, así que en una instalación nueva el puerto `5002` está cerrado hasta que desactives el modo WebSocket. El modo Socket es la configuración recomendada.

## Instalar como add-on de Home Assistant

1. **Ajustes → Complementos → Tienda de complementos → ⋮ → Repositorios**, añade `https://github.com/ShaneGooseman/visonic_proxy` y refresca la tienda.
2. Instala **Visonic Proxy** y abre la pestaña **Configuración**.
3. Pon `websocket.enabled` en `false` para modo Socket (o déjalo activo para modo WebSocket), pulsa **Guardar** y **Iniciar**.
4. Vigila el log: el proxy informa de su versión, entorno y modo, y más tarde de `CONNECTIONS: Alarm: 1, Visonic: 1, HA: <n>` (nivel de mensajes 2 o superior).

### Opciones

| Opción | Default del add-on | Variable de entorno (standalone) | Significado |
| :--- | :--- | :--- | :--- |
| `visonic_host` | `52.58.105.181` | `VISONIC_HOST` | Servidor PowerManage al que se conecta el proxy. |
| `message_port` | `5001` | `MESSAGE_PORT` | Listener TCP PowerLink y puerto PowerManage correspondiente. |
| `webserver_port` | `8443` | `WEBSERVER_PORT` | Listener HTTPS principal y puerto HTTPS de PowerManage. |
| `webserver_alt_port` | `8442` | `WEBSERVER_ALT_PORT` | Listener HTTPS secundario; `0` lo desactiva. |
| `powerlink_interception` | `false` | `POWERLINK_INTERCEPTION` | Activa redirección IPv4 TCP del host para el panel y destino configurados. |
| `powerlink_target_ip` | `80.24.100.224` | `POWERLINK_TARGET_IP` | IPv4 PowerManage interceptada, independiente de `visonic_host`. |
| `powerlink_panel_ip` | `192.168.1.32` | `POWERLINK_PANEL_IP` | IPv4 del módulo PowerLink; resérvala en DHCP. |
| `websocket.enabled` | `true` | `WEBSOCKET_MODE` | `true` = listener WebSocket en `8082`; `false` = listener TCP en `5002`. |
| `websocket.ssl` | `false` | `WEBSOCKET_SSL` | TLS en el listener WebSocket, con `/data/certs`. |
| `websocket.auth_key` | vacío | `WEBSOCKET_AUTH_KEY` | Token Bearer exigido en el handshake WebSocket. |
| `message_log_level` | `1` | `MESSAGE_LOG_LEVEL` | `1` conexiones · `2` +enviados · `3` +ACKs · `4` +recibidos · `5` +tramas completas. |
| `log_level` | `info` | `LOG_LEVEL` | `debug`, `info`, `warning`, `error` o `critical`. |

Se siguen aceptando las claves planas del add-on (`websocket_mode`, `websocket_ssl`, `websocket_auth_key`) por compatibilidad con configuraciones antiguas; la sección anidada `websocket:` es la forma soportada.

> **Seguridad:** en modo WebSocket configura `websocket.auth_key` y activa `websocket.ssl` siempre que el puerto `8082` sea accesible desde fuera del add-on. Con la clave vacía el servidor acepta cualquier cliente y avisa de ello en el arranque.

## Configurar el panel

El panel debe apuntar al proxy en lugar de a PowerManage, y después hay que bloquear su acceso a PowerManage.

### Con la app de instalador

1. Entra en el panel con la app y abre el módulo PowerLink → **Configuración**.
2. En **Central Station Reporting**, pon **Report Events to Central Station** en `all *backup`.
3. Configura **Receiver 2 IP** con la IP del host de Home Assistant que ejecuta el add-on.

### Con el teclado del panel

Entra en **Modo Instalador** con el **código de Instalador Maestro** (por defecto `9999`, no el código de instalador `8888`).

1. `Comunicación` (opción 04) → `C.S Reporting` (opción 03) → `Report Events` (opción 01) → `all *backup`.
2. Vuelve a `C.S Reporting`, selecciona `IP RCVR 2` (opción 22) e introduce la IP del host de Home Assistant.
3. Sal del modo instalador.

> **Mantén configurado el Receiver 1.** Dejar `IP RCVR 1` apuntando a PowerManage te permite volver al servidor oficial si dejas de usar el proxy.
>
> **El orden importa si el panel tiene SIM.** Con un módulo GSM/GPRS que reporta a PowerManage, `IP RCVR 2` debe seguir apuntando a PowerManage (la red móvil no puede enrutar a una dirección de LAN), así que el proxy va en `IP RCVR 1`. Los dos órdenes funcionan para el proxy; el verificado y su efecto sobre el vídeo de las cámaras están documentados en [camera-video.md](camera-video.md).

### Bloquear el acceso del panel a PowerManage

El panel no debe poder alcanzar PowerManage directamente, o seguirá saltándose el proxy. El proxy sí habla con PowerManage por `5001`/`8443`, así que el bloqueo debe aplicarse **solo al panel** (control parental, regla de firewall o filtro de servicios de red sobre la IP del panel).

- Mínimo: bloquea el tráfico saliente del panel a **`5001`**, **`8442`** y **`8443`**.
- **No** bloquees la salida de Home Assistant: el add-on la necesita para llegar a PowerManage.
- Si el panel no conecta la primera vez, desconecta su cable Ethernet unos 30 s y vuelve a conectarlo; el log del proxy muestra cuándo se conecta el panel.

El proxy sirve el mismo handler en `WEBSERVER_PORT` y en `WEBSERVER_ALT_PORT` cuando no es cero. El endpoint del film (`/scripts/pir_film.php`) está disponible en ambos. Consulta [camera-video.md](camera-video.md) para el comportamiento observado en el módulo.

## Interceptación transparente del PowerLink (opcional)

### Topología y flujo de tráfico

La dirección de receptor del PowerLink sigue siendo el host de Home Assistant. Si la conexión TCP se dirige a la IP PowerManage configurada, `nat/PREROUTING` del host compara **la IP de origen del panel y la IP destino** y redirige cada puerto admitido al mismo puerto local. El proxy atiende la sesión y abre aparte su conexión hacia `VISONIC_HOST`.

```text
PowerLink (IP reservada del panel)
  └─ TCP a powerlink_target_ip: MESSAGE_PORT / WEBSERVER_PORT / WEBSERVER_ALT_PORT
       └─ host PREROUTING → REDIRECT local en el mismo puerto
            └─ Visonic Proxy → VISONIC_HOST (upstream independiente)
```

Los puertos se leen de la `Config` efectiva del proxy después de cargar opciones y variables de entorno. Se omiten duplicados, el puerto `0` y los puertos de integración Home Assistant `5002` y `8082`. UDP y otros puertos TCP quedan intactos. Mantén el Receiver del panel apuntando al host del complemento: esta interceptación es una regla adicional para conexiones dirigidas a PowerManage, no cambia el receptor guardado en el panel.

### Acceso al host, requisitos y seguridad

La red normal de un complemento Home Assistant está aislada del host. `NET_ADMIN` por sí solo solo permite administrar la red del contenedor; no captura paquetes que entran por la LAN del host. Por eso, este complemento declara `host_network: true` y la capacidad `NET_ADMIN`, la configuración integrada mínima para que las reglas usen el espacio de red del host. También instala el comando `iptables`. Estos permisos son estáticos y se aplican aunque la interceptación esté desactivada.

El complemento obtiene acceso potente a la red del host y baja su clasificación de seguridad. Home Assistant recomienda evitar la red del host salvo que sea necesaria y solicitar solo las capacidades necesarias ([referencia de configuración](https://developers.home-assistant.io/docs/apps/configuration/), [guía de seguridad](https://developers.home-assistant.io/docs/apps/security/)). No actives la interceptación en una alarma de producción hasta comprobar arranque, registros y flujo de paquetes en la misma versión de Home Assistant OS/Supervised y hardware. Este repositorio no puede validar desde una estación de desarrollo la política del Supervisor, AppArmor, backend iptables/nftables ni tu LAN; una prueba unitaria no demuestra que el host aceptara o aplicara las reglas.

Antes de activarla: (1) reserva la IPv4 del PowerLink y configúrala en `powerlink_panel_ip`; usa en `powerlink_target_ip` la IPv4 que contacta realmente el módulo (default `80.24.100.224`); (2) comprueba en el log `PowerLink interception active` y los puertos esperados; la cadena se llama `VISONIC_POWERLINK`; (3) comprueba cada flujo desde el panel y que HA aún conecta por `5002` o `8082` antes de depender de esta ruta.

Con `host_network`, los listeners se enlazan directamente al host; las asignaciones `ports:` dejan de aplicarse. Limita el acceso LAN con el firewall al panel y a los clientes de integración. Las reglas solo coinciden con la IP origen configurada, la IP destino y los tres puertos TCP del proxy. Si cambia la IP del panel, se usa otra IP PowerManage, IPv6 u otros puertos, el tráfico no coincide. `VISONIC_HOST` es el servidor upstream y no el destino interceptado.

### HTTPS y certificados

El tráfico HTTPS **termina en el proxy**, no es un túnel TLS: el handshake del panel termina en el listener HTTPS con el certificado autofirmado generado en `/data/certs/cert.pem`; después, el proxy crea otra petición HTTPS a `VISONIC_HOST`. El cliente HTTP upstream actual usa `verify=False`. DNAT no hace que el PowerLink confíe en el certificado generado y no hemos verificado si el módulo valida o fija el certificado. Por tanto, la redirección HTTPS podría fallar aunque TCP llegue al complemento. Pruébala con el módulo real; un puerto abierto o una conexión TCP correcta no demuestran que TLS funcione. Este cambio no descifra TLS arbitrario ni instala un certificado de confianza en el panel.

### Ciclo de vida, rollback y problemas

Al arrancar, el programa limpia/reconcilia las reglas antiguas de su cadena dedicada aunque la opción esté desactivada. Si está activada, instala un salto y una regla `REDIRECT` exacta por puerto. El cierre normal elimina salto y cadena; los reinicios no duplican reglas. Un cierre forzado puede impedir la limpieza; el próximo arranque la reconcilia. Para volver atrás, pon `powerlink_interception` en `false`, guarda y reinicia; confirma la limpieza en el log y restaura los cambios del panel o la red. No vacíes toda la tabla NAT del host.

Si el complemento no arranca y quedan reglas, desde una consola confiable del host elimina solo esta cadena:

```sh
while iptables -w -t nat -C PREROUTING -j VISONIC_POWERLINK 2>/dev/null; do
  iptables -w -t nat -D PREROUTING -j VISONIC_POWERLINK
done
iptables -w -t nat -F VISONIC_POWERLINK 2>/dev/null || true
iptables -w -t nat -X VISONIC_POWERLINK 2>/dev/null || true
```

| Síntoma | Qué revisar |
| :--- | :--- |
| Error de permisos/backend/`iptables` al iniciar | Verifica `host_network`, `NET_ADMIN`, el paquete iptables y los registros/versiones de Supervisor y OS. `NET_ADMIN` dentro de una red aislada no basta. |
| El PowerLink aún llega a PowerManage | Verifica la reserva/IP del panel, IP destino y puertos efectivos; inspecciona solo `iptables -t nat -S VISONIC_POWERLINK`; confirma TCP IPv4. IPv6 y otros puertos se excluyen. |
| TCP llega, pero HTTPS falla | Revisa el log TLS y si el módulo acepta el certificado autofirmado; no se ha confirmado si lo valida o fija. |
| HA dejó de conectar | Confirma modo Socket `5002` o WebSocket `8082`; ambos siempre se excluyen de interceptación. |
| Reglas duplicadas/antiguas tras caída | Reinicia el complemento para reconciliar su cadena; si no inicia, usa los comandos de rollback anteriores. |

## Conectar Home Assistant

- **Modo Socket** (`websocket.enabled: false`): instala `ShaneGooseman/visonic` (o `davesmeghead/visonic`), elige **Ethernet**, introduce la IP del host del add-on y el puerto **`5002`**.
- **Modo WebSocket** (`websocket.enabled: true`): instala `msp1974/visonic_powerlink`, introduce la IP del host del add-on y el puerto **`8082`**, y reutiliza `websocket.auth_key` si la configuraste.

Cuando la integración conecta, el estado del panel está disponible en Home Assistant en unos segundos. El cliente WebSocket necesita 5–10 s para calentar su caché tras la primera conexión del panel; las peticiones anteriores devuelven `server not initialised` (ver [API WebSocket](websocket-api.md)).

## Standalone y Docker

### Standalone (Python)

```bash
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m visonic_proxy.run
```

- Ejecútalo desde la raíz del repositorio (`python -m visonic_proxy.run`) o como `cd visonic_proxy && python run.py`; el lanzador añade la raíz del repositorio a `sys.path`.
- Configúralo con las variables de entorno de la tabla de opciones (para lo que no definas se aplican los defaults del código).
- Los certificados se generan en el primer arranque en `visonic_proxy/certs/` (`cert.pem`, `private.key`, con permisos `0600` en la clave en POSIX) salvo que `SSL_CERT_PATH` apunte a otra ruta.
- `SIGINT`/`SIGTERM` apagan el proxy de forma ordenada y envían una desconexión limpia PowerLink 3.1 a los paneles conectados.

### Docker

```bash
scripts/build.sh
scripts/start.sh
```

La imagen usa el mismo entrypoint que el add-on, con `/data` como directorio de trabajo, y publica `5001`, `5002`, `8082`, `8442` y `8443`.

## Resolución de problemas

| Síntoma | Qué revisar |
| :--- | :--- |
| El panel no aparece | El log debe mostrar la conexión del panel en `5001`. Revisa `IP RCVR 2`, el ajuste `all *backup` y que PowerManage esté bloqueado para el panel (no para HA). Reconecta el cable del panel unos 30 s. |
| Home Assistant no conecta | El modo Socket usa `5002` y el modo WebSocket `8082`; solo hay uno abierto a la vez y hay que usar la integración correspondiente. |
| Desconexiones repetidas de PowerManage | Normalmente una sesión obsoleta del panel. Confirma que estás en 1.4.x (reensamblado de tramas y gestión de HELLO) y revisa el log con `message_log_level: 3`. |
| El enlace muere tras ~2 min de silencio | Corregido en **1.4.7**: el watchdog (`WATCHDOG_TIMEOUT = 120 s`) acepta ahora el polling de `/scripts/update.php` como señal de vida, así que un panel ocupado se mantiene en lugar de cerrarse. En versiones anteriores verás `WATCHDOG -> Disconnecting … due to inactivity` seguido de una tormenta de reconexiones. |
| El cliente WebSocket recibe HTTP 401 | Se exige `Authorization: Bearer <websocket.auth_key>` y se compara completo. |
| Las imágenes de cámara o el vídeo de la app nunca llegan | Casi siempre es la subida del film saliendo del panel hacia PowerManage en lugar de hacia el proxy; ver [camera-video.md](camera-video.md). Comprobación rápida: `IMAGE REQUEST: zone N, M frame(s)` significa que la petición llegó; `WEB REQUEST … /scripts/pir_film.php` que el film alcanzó el proxy; `No film frames received …` a los 60 s que el módulo no subió nada aquí. Un `502` significa que PowerManage rechazó el fotograma que el proxy reenvió. |
| Necesitas detalle de protocolo | Sube `message_log_level` a `4` o `5` y `log_level` a `debug`; vuelve a bajarlos después, son muy verbosos. |

## Ver también

- [Arquitectura y flujo de mensajes](architecture.md) — puertos, pipelines, arbitraje y ciclo de vida.
- [Imágenes de cámaras PIR y vídeo](camera-video.md) — cómo funciona la subida del film, qué se verificó y qué hacer cuando el vídeo de la app no llega.
- [API WebSocket](websocket-api.md) — peticiones, respuestas y envíos asíncronos.
- [Por qué este fork](fork-changes.md) — qué cambia respecto al upstream y cómo se verifica.
