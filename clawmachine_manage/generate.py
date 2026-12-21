#!/usr/bin/env python3
"""
Generiert Konfigurationsdateien aus config.ini (und config.local.ini falls vorhanden):

  firmware-config       → include/firmware_config.h  (danach Firmware neu bauen)
  frontend-environment  → frontend/src/environments/environment.ts

Verwendung:
    uv run manage generate firmware-config
    uv run manage generate frontend-environment

Bewusst nur Standardbibliothek und ohne Importe aus dem restlichen Paket: der
Frontend-Docker-Build (docker/frontend/Dockerfile) führt diese Datei direkt aus
(`python3 clawmachine_manage/generate.py frontend-environment`), ohne uv/venv.
"""

import sys
from configparser import ConfigParser
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
CONFIG_INI_PATH = REPOSITORY_ROOT / "config.ini"
CONFIG_LOCAL_INI_PATH = REPOSITORY_ROOT / "config.local.ini"
FIRMWARE_CONFIG_HEADER_PATH = REPOSITORY_ROOT / "include" / "firmware_config.h"
FRONTEND_ENVIRONMENT_PATH = REPOSITORY_ROOT / "frontend" / "src" / "environments" / "environment.ts"


def load_config() -> ConfigParser:
    config = ConfigParser()
    config.read([CONFIG_INI_PATH, CONFIG_LOCAL_INI_PATH])
    return config


# ─── firmware_config.h ────────────────────────────────────────────────────────

def replace_define(content: str, name: str, value: str) -> str:
    """Ersetzt den Wert eines #define in firmware_config.h."""
    result = []
    for line in content.splitlines(keepends=True):
        if line.strip().startswith(f"#define {name} "):
            result.append(f"#define {name} {value}\n")
        else:
            result.append(line)
    return "".join(result)


def quote_c_string(value: str) -> str:
    return f'"{value}"'


def generate_firmware_config() -> int:
    config = load_config()

    mqtt_broker = config.get("mqtt", "broker", fallback="localhost")
    mqtt_port = config.getint("mqtt", "port", fallback=1883)
    mqtt_user = config.get("mqtt", "username", fallback="")
    mqtt_password = config.get("mqtt", "password", fallback="")
    wifi_ssid = config.get("wifi", "ssid", fallback="")
    wifi_password = config.get("wifi", "password", fallback="")

    content = FIRMWARE_CONFIG_HEADER_PATH.read_text(encoding="utf-8")
    content = replace_define(content, "CLAW_MQTT_BROKER_HOST", quote_c_string(mqtt_broker))
    content = replace_define(content, "CLAW_MQTT_BROKER_PORT", str(mqtt_port))
    content = replace_define(content, "CLAW_MQTT_USER_USERNAME", quote_c_string(mqtt_user))
    content = replace_define(content, "CLAW_MQTT_USER_PASSWORD", quote_c_string(mqtt_password))
    content = replace_define(content, "CLAW_CLIENT_WIFI_SSID", quote_c_string(wifi_ssid))
    content = replace_define(content, "CLAW_CLIENT_WIFI_PASSWORD", quote_c_string(wifi_password))

    FIRMWARE_CONFIG_HEADER_PATH.write_text(content, encoding="utf-8")
    print("firmware_config.h aktualisiert:")
    print(f"  CLAW_MQTT_BROKER_HOST    = {quote_c_string(mqtt_broker)}")
    print(f"  CLAW_MQTT_BROKER_PORT    = {mqtt_port}")
    print(f"  CLAW_CLIENT_WIFI_SSID    = {quote_c_string(wifi_ssid)}")
    print(f"  CLAW_CLIENT_WIFI_PASSWORD = {'(gesetzt)' if wifi_password else '(leer)'}")
    print()

    if not wifi_password:
        print("Hinweis: wifi.password in config.ini ist leer — ESP kann sich nicht mit WiFi verbinden.")
    if mqtt_broker == "localhost":
        print("Hinweis: mqtt.broker ist 'localhost' — für ESP-Firmware sollte das die Server-IP sein.")
        print("  Für lokale Entwicklung: config.local.ini mit broker = 192.168.0.103 anlegen,")
        print("  dann diesen Befehl erneut ausführen.")
    return 0


# ─── environment.ts ───────────────────────────────────────────────────────────

def replace_field(content: str, name: str, value: str) -> str:
    """Ersetzt den Wert eines Felds im environment-Objekt (z.B. `mqttUsername: '...',`)."""
    result = []
    for line in content.splitlines(keepends=True):
        if line.strip().startswith(f"{name}:"):
            indent = line[: len(line) - len(line.lstrip())]
            result.append(f"{indent}{name}: {value},\n")
        else:
            result.append(line)
    return "".join(result)


def quote_typescript_string(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def generate_frontend_environment() -> int:
    config = load_config()

    mqtt_websocket_port = config.getint("mqtt", "websocket_port", fallback=9001)
    mqtt_username = config.get("mqtt", "username", fallback="")
    mqtt_password = config.get("mqtt", "password", fallback="")

    content = FRONTEND_ENVIRONMENT_PATH.read_text(encoding="utf-8")
    content = replace_field(content, "mqttWebsocketPort", str(mqtt_websocket_port))
    content = replace_field(content, "mqttUsername", quote_typescript_string(mqtt_username))
    content = replace_field(content, "mqttPassword", quote_typescript_string(mqtt_password))

    FRONTEND_ENVIRONMENT_PATH.write_text(content, encoding="utf-8")
    print("environment.ts aktualisiert:")
    print(f"  mqttWebsocketPort = {mqtt_websocket_port}")
    print(f"  mqttUsername      = {quote_typescript_string(mqtt_username)}")
    print(f"  mqttPassword      = {'(gesetzt)' if mqtt_password else '(leer)'}")
    return 0


GENERATORS = {
    "firmware-config": generate_firmware_config,
    "frontend-environment": generate_frontend_environment,
}


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in GENERATORS:
        sys.exit(f"Verwendung: {sys.argv[0]} {{{'|'.join(GENERATORS)}}}")
    sys.exit(GENERATORS[sys.argv[1]]())
