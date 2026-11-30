# Imágenes de cámaras PIR y vídeo bajo demanda

**Idioma:** Español | [English](../camera-video.md) · **Sincronizado:** 1.4.7

Todo lo de esta página está verificado contra hardware real el **30-11-2026** (panel PowerMaster con módulo PowerLink 3.1, cuenta de PowerManage y firewall en el router). Documenta cómo funciona la función, el fallo que se reprodujo y las opciones cuando el vídeo *bajo demanda* de la app móvil no llega.

## 1. Cómo funciona

1. La app de Visonic crea un trabajo de imágenes/vídeo en PowerManage.
2. PowerManage pide el film al panel con un mensaje `0xAD 0x0B` (zona + número de fotogramas) por el enlace TCP PowerLink.
3. El panel captura los fotogramas de la cámara PIR y el módulo **los sube por HTTPS a `/scripts/pir_film.php` del servidor PowerManage que conoce**.
4. El proxy sirve ese endpoint en `8443` (`WEBSERVER_PORT`) y en `8442` (`WEBSERVER_ALT_PORT`). Por cada fotograma:
   - lo decodifica y guarda una copia local en `./images`,
   - emite un envío `new_image` para Home Assistant,
   - lo reenvía a PowerManage con `UPLOAD_FORWARD_TIMEOUT` (20 s) y responde `502` si PowerManage no lo acepta.

Desde **1.4.5** el proxy además:

- reconoce la petición y registra `IMAGE REQUEST: zone N, M frame(s)`,
- abre una ventana de silencio (`IMAGE_TRANSFER_QUIET_SECONDS = 90`) en la que descarta las peticiones de Home Assistant al panel, para dejarle el enlace libre durante la captura; la ventana se cierra 5 s después de llegar el primer fotograma,
- registra un aviso accionable (`No film frames received …`) si no llega ningún fotograma en `IMAGE_TRANSFER_WARN_SECONDS = 60`.

> La petición `image` de la API WebSocket (`{"request": "image", "zone": 2}`) usa el mismo camino, así que también sirve para disparar un film en pruebas.

## 2. Lo verificado y el fallo encontrado

Verificado con `IP RCVR 1` = proxy (LAN) e `IP RCVR 2` = PowerManage (se mantiene porque el camino de reporting GPRS por SIM lo necesita), con el panel bloqueado hacia PowerManage en todos los puertos:

| Observación | Valor |
| :--- | :--- |
| La petición llegó al panel a través del proxy | sí, en todos los intentos |
| El módulo aceptó la captura (`0d ad 0d 0b`) | sí, en **68-100 ms** |
| Fotogramas recibidos por el proxy en `8442` o `8443` | **ninguno** |
| Conexiones extra del módulo al proxy | **ninguna** |
| Consultas DNS del módulo | **ninguna** |
| Silencio en el enlace PowerLink tras aceptar | **26-49 s**, repetido |

Ese silencio es la firma de un `connect` TCP **descartado** por un firewall: el módulo reintenta el SYN hasta rendirse. Es decir, **el módulo sube el film a PowerManage, no al receptor configurado en el panel**, así que el mismo bloqueo que mantiene funcionando al proxy (el panel no debe alcanzar PowerManage o abre una sesión en competencia) es lo que hace fallar el film.

Levantar ese bloqueo **no** es una solución: con el panel alcanzando PowerManage, el panel abre su propia sesión, las dos llevan el mismo número de serie, PowerManage tumba la del proxy y la app deja de conectar con la alarma. Se reprodujo: 21 caídas de sesión en 29 minutos, `requested to disconnect` repetidos y la app sin conectar hasta restaurar el bloqueo.

## 3. Topologías y qué da cada una

| Topología | Sensores/estado del panel en HA | App: estado y armado | Vídeo *bajo demanda* en la app | `new_image` en HA |
| :--- | :--- | :--- | :--- | :--- |
| **Proxy**, panel bloqueado hacia PowerManage | ✅ en tiempo real | ✅ | ❌ | ❌ |
| **Panel en directo** a PowerManage, sin proxy | ❌ (solo polling en la nube) | ✅ | ✅ | ❌ |
| **Proxy + redirección de red** del film al proxy (ver §5) | ✅ en tiempo real | ✅ | ✅ | ✅ |

Si necesitas **eventos de sensores** en Home Assistant (movimiento, contactos, eventos de zona en el momento), el proxy es la única opción: la API REST en la nube solo da polling. En ese caso el vídeo de la app y el proxy son excluyentes salvo que redirijas el film a nivel de red.

### La configuración que aquí no se probó

La [guía de instalación](install.md) recomienda la topología del proyecto original: `IP RCVR 1` = PowerManage (bloqueado) e `IP RCVR 2` = proxy. El diagnóstico anterior usó la contraria (`RCVR 1` = proxy) porque `RCVR 2` tiene que seguir apuntando a PowerManage para el reporting GPRS.

**Si tu panel no necesita `RCVR 2` para una SIM**, merece la pena probar el orden original: puede que el módulo siga a `RCVR 2` para el film, que es la razón por la que el proyecto original sirve `8442`. Para comprobarlo, busca `WEB REQUEST … path='/scripts/pir_film.php'` en el log del proxy justo después de pedir un vídeo:

```text
IMAGE REQUEST: zone 2, 10 frame(s). Holding Home Assistant traffic to the panel for 90s
WEB REQUEST: … path='/scripts/pir_film.php'      <- el film llegó al proxy
RECEIVED CAMERA IMAGE 1 of 10
```

Si aparece esa línea, la función funciona de extremo a extremo y Home Assistant recibe además la imagen.

## 4. Diagnosticar un film que no llega

1. Pon `message_log_level: 5` y `log_level: info`.
2. Pide un vídeo desde la app **una sola vez** y busca, en este orden:

   | Línea | Significado |
   | :--- | :--- |
   | `IMAGE REQUEST: zone N, M frame(s)` | PowerManage pidió el film al panel a través del proxy |
   | `Holding Home Assistant requests …` | HA quedó retenido durante la captura |
   | `WEB REQUEST … /scripts/pir_film.php` | el film llegó al proxy |
   | `RECEIVED CAMERA IMAGE n of m` | el fotograma se decodificó, se guardó y se envió a HA |
   | `No film frames received …` | no llegó nada en 60 s |
   | Ráfaga de `ACK Timeout` / `Visonic … has disconnected` | el enlace del panel está degradado, no el film |

3. Si aparece `No film frames received`, captura el tráfico del panel para ver a dónde conecta el módulo. En una LAN conmutada necesitas un **mirror de puerto** (Omada y la mayoría de switches gestionados lo tienen) y Wireshark:

   ```text
   ip.addr == <IP del panel> && tcp.flags.syn == 1
   ```

   El `SYN` que aparezca dentro de la ventana de silencio te da la IP y el puerto de destino de la subida.

## 5. Redirigir el film al proxy (vídeo en la app e imágenes en HA)

Si la captura muestra que el film es HTTPS normal hacia PowerManage, un NAT de destino hacia el proxy hace que llegue al endpoint que el proxy ya sirve:

```bash
# en el Linux que actúe de puerta de enlace del panel
iptables -t nat -A PREROUTING -s <IP del panel> -p tcp --dport 8442 -j DNAT --to-destination <IP del proxy>:8442
iptables -t nat -A POSTROUTING -j MASQUERADE
```

Notas:

- Los routers Omada no pueden hacerlo: su ACL solo permite o deniega, y el Policy Routing solo elige una WAN. Hace falta un salto Linux (Raspberry, VM o contenedor con `NET_ADMIN`).
- Los puertos `8442`/`8443` de la regla deben coincidir con los que muestre la captura.
- Las subidas se reenvían a PowerManage en `WEBSERVER_PORT` (`8443`) sea cual sea el puerto por el que entren. Si PowerManage solo acepta films en `8442`, hay que cambiar ese reenvío: es una línea en `connections/webserver.py`.
- En cuanto el film llegue al proxy tendrás el vídeo en la app **y** `new_image` en Home Assistant, además de la copia local en `./images`.

## Ver también

- [Instalación y configuración](install.md) — opciones del panel y reglas de firewall.
- [Arquitectura y flujo de mensajes](architecture.md) — puertos, pipelines y el relay HTTPS.
- [API WebSocket](websocket-api.md) — la petición `image`.
