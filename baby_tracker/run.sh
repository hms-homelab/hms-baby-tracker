#!/usr/bin/with-contenv bashio
# shellcheck shell=bash
#
# Baby Tracker add-on entrypoint.
#
# `with-contenv`, not `env`: the base image runs under s6-overlay, which resets
# the environment for what it starts, so SUPERVISOR_TOKEN never reached this
# script or the app ("no supervisor token found" on a real install, 2026-12-05).
# Without it there is no Supervisor discovery, no MQTT service lookup and no
# add-on slug. with-contenv puts the container's environment back, as in Home
# Assistant's own add-ons.
#
# MQTT broker resolution — Supervisor auto-discovery is the PRIMARY path and the
# default for ~90% of installs: with the Mosquitto add-on (or any add-on that
# provides the `mqtt` service) the Supervisor hands us host/port/user/pass and
# NOTHING needs configuring. The `mqtt_host` option is a FALLBACK, used only when
# the Supervisor has no MQTT service to offer — e.g. an EXTERNAL broker like EMQX
# on another host. Final precedence lives in app/config.py: the env vars exported
# here (from the Supervisor service) win; the mqtt_host option fills in only when
# they're absent.

set -e

# Whether the Supervisor injected our API token (needed for MQTT auto-discovery
# below and for phone notifications via the core notify proxy). Never print the
# token itself. Accept the legacy HASSIO_TOKEN name too (some Supervisor
# versions use it instead), mirrored forward so the app picks it up either way.
# No token is a normal, silently-handled case, not an error: notifications and
# MQTT auto-discovery are just skipped, everything else runs as usual.
if [ -z "${SUPERVISOR_TOKEN:-}" ] && [ -n "${HASSIO_TOKEN:-}" ]; then
    export SUPERVISOR_TOKEN="${HASSIO_TOKEN}"
fi
if [ -n "${SUPERVISOR_TOKEN:-}" ]; then
    echo "[baby-tracker] supervisor token present, HA notify proxy available"
else
    echo "[baby-tracker] no supervisor token found, phone notifications via HA are disabled (everything else works as normal)"
fi

if [ -n "${SUPERVISOR_TOKEN:-}" ] && bashio::services.available "mqtt" 2>/dev/null; then
    # PRIMARY: broker supplied by the Supervisor (Mosquitto add-on, etc.)
    export MQTT_HOST="$(bashio::services mqtt 'host' 2>/dev/null)"
    export MQTT_PORT="$(bashio::services mqtt 'port' 2>/dev/null)"
    export MQTT_USERNAME="$(bashio::services mqtt 'username' 2>/dev/null)"
    export MQTT_PASSWORD="$(bashio::services mqtt 'password' 2>/dev/null)"
    echo "[baby-tracker] MQTT: using the Supervisor-provided broker at ${MQTT_HOST}:${MQTT_PORT} (auto-discovered, no config needed)"
else
    # FALLBACK: external broker from the mqtt_host option (read by app/config.py).
    # Also the only path when there's no Supervisor token to query the API with.
    MQTT_HOST_OPT="$(python3 -c 'import json;print(json.load(open("/data/options.json")).get("mqtt_host") or "")' 2>/dev/null || true)"
    if [ -n "${MQTT_HOST_OPT}" ]; then
        echo "[baby-tracker] MQTT: no Supervisor broker; using external mqtt_host=${MQTT_HOST_OPT} (fallback)"
    else
        echo "[baby-tracker] MQTT: no Supervisor broker and no mqtt_host set — bridge disabled (install Mosquitto, or set mqtt_host)"
    fi
fi

cd /app
exec uvicorn app.main:app --host 0.0.0.0 --port 8099
