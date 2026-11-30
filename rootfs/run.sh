#!/usr/bin/with-contenv bashio
export VISONIC_HOST="$(bashio::config 'visonic_host')"
export MESSAGE_PORT="$(bashio::config 'message_port')"
export WEBSERVER_PORT="$(bashio::config 'webserver_port')"
export WEBSERVER_ALT_PORT="$(bashio::config 'webserver_alt_port')"
export POWERLINK_INTERCEPTION="$(bashio::config 'powerlink_interception')"
POWERLINK_TARGET_IP="$(bashio::config 'powerlink_target_ip')"
export POWERLINK_TARGET_IP="${POWERLINK_TARGET_IP:-80.24.100.224}"
POWERLINK_PANEL_IP="$(bashio::config 'powerlink_panel_ip')"
export POWERLINK_PANEL_IP="${POWERLINK_PANEL_IP:-192.168.1.32}"
export WEBSOCKET_MODE="$(bashio::config 'websocket.enabled')"
export WEBSOCKET_SSL="$(bashio::config 'websocket.ssl')"
export WEBSOCKET_AUTH_KEY="$(bashio::config 'websocket.auth_key')"
export MESSAGE_LOG_LEVEL="$(bashio::config 'message_log_level')"
export LOG_LEVEL="$(bashio::config 'log_level')"

cd /visonic_proxy
exec python3 ./run.py
