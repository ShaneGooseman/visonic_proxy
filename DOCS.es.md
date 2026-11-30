# Add-on Visonic Proxy

[English](https://github.com/ShaneGooseman/visonic_proxy/blob/main/DOCS.md) | **Español** · *Sincronizado: 1.4.7*

Proxy para centrales Visonic PowerMaster (10 / 30) con módulo PowerLink 3.1, para
que Home Assistant y la app móvil de Visonic (PowerManage) funcionen a la vez.

## ¿Qué puerto y modo debo usar?

| Integración de Home Assistant | `websocket.enabled` | Puerto para la integración |
|---|---|---|
| **Visonic Alarm Panel (fork recomendado)** (`ShaneGooseman/visonic`) | `false` (Off) | **`5002`** (Socket TCP) |
| **Visonic Alarm Panel** (`davesmeghead/visonic`) | `false` (Off) | **`5002`** (Socket TCP) |
| **Visonic Powerlink** (`msp1974/visonic_powerlink`) | `true` (On) | **`8082`** (WebSocket) |

> Los puertos **`5001`**, **`8442`** y **`8443`** son exclusivos de la central física
> (PowerLink 3.1). No los introduzcas en tu integración de Home Assistant.
>
> El add-on se instala con `websocket.enabled: true`; con ese default solo queda
> abierto el puerto `8082` para Home Assistant. Desactívalo para usar modo socket.

## Puesta en marcha rápida en modo socket (recomendado)

1. En la pestaña **Configuración**, desactiva `websocket.enabled`.
2. Guarda y reinicia el add-on.
3. En la integración Visonic de Home Assistant elige **Ethernet**, introduce la IP
   de Home Assistant y el puerto **`5002`**.

## Puesta en marcha rápida en modo WebSocket

1. En la pestaña **Configuración**, activa `websocket.enabled`.
2. Activa `websocket.ssl` y define una `websocket.auth_key` robusta si el puerto
   `8082` es accesible desde fuera del add-on.
3. Guarda y reinicia, y conecta `msp1974/visonic_powerlink` al puerto **`8082`**
   usando la misma `auth_key`.

## Antes de que Home Assistant pueda conectar

El panel debe enviar su tráfico PowerLink a este add-on (`IP RCVR 2`, reporte
`all *backup`) y debe tener bloqueado el acceso directo a PowerManage. Los dos
pasos son obligatorios; la guía de instalación detalla las opciones del panel.

## Documentación completa

- Instalación, configuración del panel y problemas: <https://github.com/ShaneGooseman/visonic_proxy/blob/main/docs/es/install.md>
- Arquitectura y flujo de mensajes: <https://github.com/ShaneGooseman/visonic_proxy/blob/main/docs/es/architecture.md>
- Imágenes de cámaras PIR y vídeo *bajo demanda*: <https://github.com/ShaneGooseman/visonic_proxy/blob/main/docs/es/camera-video.md>
- API WebSocket: <https://github.com/ShaneGooseman/visonic_proxy/blob/main/docs/es/websocket-api.md>
- Por qué este fork, con evidencias: <https://github.com/ShaneGooseman/visonic_proxy/blob/main/docs/es/fork-changes.md>
