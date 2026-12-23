#!/usr/bin/env python3
"""
Generiert Konfigurationsdateien aus config.ini (und config.local.ini falls vorhanden):

  firmware-config       → include/firmware_config.h  (danach Firmware neu bauen)
  frontend-environment  → frontend/src/environments/environment.ts
  second-page           → Kamera-Adresse in second_page/index.html + camera-frame.html

Verwendung:
    uv run manage generate firmware-config
    uv run manage generate frontend-environment
    uv run manage generate second-page

Bewusst nur Standardbibliothek und ohne Importe aus dem restlichen Paket: der
Frontend-Docker-Build (docker/frontend/Dockerfile) führt diese Datei direkt aus
(`python3 clawmachine_manage/generate.py frontend-environment`), ohne uv/venv.
Ebenso der Build der Spielerseite (docker/second_page/Dockerfile, `second-page`).
"""

import ipaddress
import re
import sys
from configparser import ConfigParser
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
CONFIG_INI_PATH = REPOSITORY_ROOT / "config.ini"
CONFIG_LOCAL_INI_PATH = REPOSITORY_ROOT / "config.local.ini"
FIRMWARE_CONFIG_HEADER_PATH = REPOSITORY_ROOT / "include" / "firmware_config.h"
FRONTEND_ENVIRONMENT_PATH = REPOSITORY_ROOT / "frontend" / "src" / "environments" / "environment.ts"
SECOND_PAGE_INDEX_PATH = REPOSITORY_ROOT / "second_page" / "index.html"
SECOND_PAGE_CAMERA_FRAME_PATH = REPOSITORY_ROOT / "second_page" / "camera-frame.html"
SERVER_SNAPSHOT_PATH = "/camera/snapshot"
SERVER_STREAM_PATH = "/camera/stream"
# Port des MJPEG-Streams der ESP32-CAM (CLAW_CAMERA_HTTP_PORT in src_claw_camera/main.cpp)
ESP32_CAMERA_STREAM_PORT = 81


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
    camera_static_ip = read_camera_static_ip(config)
    hotspot_gateway_ip = config.get("hotspot", "ip", fallback="192.168.0.103").strip()
    hotspot_prefix_length = config.getint("hotspot", "prefix", fallback=24)

    content = FIRMWARE_CONFIG_HEADER_PATH.read_text(encoding="utf-8")
    content = replace_define(content, "CLAW_MQTT_BROKER_HOST", quote_c_string(mqtt_broker))
    content = replace_define(content, "CLAW_MQTT_BROKER_PORT", str(mqtt_port))
    content = replace_define(content, "CLAW_MQTT_USER_USERNAME", quote_c_string(mqtt_user))
    content = replace_define(content, "CLAW_MQTT_USER_PASSWORD", quote_c_string(mqtt_password))
    content = replace_define(content, "CLAW_CLIENT_WIFI_SSID", quote_c_string(wifi_ssid))
    content = replace_define(content, "CLAW_CLIENT_WIFI_PASSWORD", quote_c_string(wifi_password))
    content = replace_define(content, "CLAW_CAMERA_STATIC_IP", quote_c_string(camera_static_ip))
    content = replace_define(content, "CLAW_HOTSPOT_GATEWAY_IP", quote_c_string(hotspot_gateway_ip))
    content = replace_define(content, "CLAW_HOTSPOT_PREFIX_LENGTH", str(hotspot_prefix_length))

    FIRMWARE_CONFIG_HEADER_PATH.write_text(content, encoding="utf-8")
    print("firmware_config.h aktualisiert:")
    print(f"  CLAW_MQTT_BROKER_HOST    = {quote_c_string(mqtt_broker)}")
    print(f"  CLAW_MQTT_BROKER_PORT    = {mqtt_port}")
    print(f"  CLAW_CLIENT_WIFI_SSID    = {quote_c_string(wifi_ssid)}")
    print(f"  CLAW_CLIENT_WIFI_PASSWORD = {'(gesetzt)' if wifi_password else '(leer)'}")
    print(f"  CLAW_CAMERA_STATIC_IP    = {quote_c_string(camera_static_ip)}"
          f"{'' if camera_static_ip else ' (DHCP)'}")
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


# ─── second_page (Spielerseite) ───────────────────────────────────────────────

def read_camera_static_ip(config: ConfigParser) -> str:
    """[camera] esp32_static_ip, geprüft gegen den DHCP-Bereich des Hotspots."""
    static_ip = config.get("camera", "esp32_static_ip", fallback="").strip()
    if not static_ip:
        return ""
    address = ipaddress.IPv4Address(static_ip)
    dhcp_start = config.get("hotspot", "dhcp_start", fallback="").strip()
    dhcp_end = config.get("hotspot", "dhcp_end", fallback="").strip()
    if dhcp_start and dhcp_end and \
            ipaddress.IPv4Address(dhcp_start) <= address <= ipaddress.IPv4Address(dhcp_end):
        print(f"Warnung: esp32_static_ip {static_ip} liegt im DHCP-Bereich {dhcp_start}-{dhcp_end} "
              f"— ein anderes Gerät kann dieselbe IP bekommen.")
    return static_ip


def replace_marked_value(content: str, pattern: str, value: str, file_name: str) -> str:
    """Ersetzt Gruppe 2 in `pattern` (Gruppe 1 und 3 bleiben stehen) genau einmal."""
    new_content, replacement_count = re.subn(pattern, lambda match: match.group(1) + value + match.group(3), content)
    if replacement_count != 1:
        sys.exit(f"{file_name}: Muster {pattern!r} {replacement_count}-mal gefunden statt einmal")
    return new_content


def generate_second_page() -> int:
    config = load_config()
    player_page_source = config.get("camera", "player_page_source", fallback="server").strip().lower()
    if player_page_source not in ("esp32", "server"):
        sys.exit(f"[camera] player_page_source muss 'esp32' oder 'server' sein, nicht '{player_page_source}'")

    if player_page_source == "esp32":
        camera_static_ip = read_camera_static_ip(config)
        if not camera_static_ip:
            sys.exit("[camera] player_page_source = esp32 braucht esp32_static_ip — "
                     "sonst kennt die Spielerseite die Adresse der Kamera nicht.")
        snapshot_url = f"http://{camera_static_ip}/capture"
        stream_url = f"http://{camera_static_ip}:{ESP32_CAMERA_STREAM_PORT}/stream"
        frame_rate = config.getfloat("camera", "player_page_frame_rate", fallback=4.0)
    else:
        snapshot_url = SERVER_SNAPSHOT_PATH
        stream_url = SERVER_STREAM_PATH
        frame_rate = config.getfloat("camera", "frame_rate", fallback=15.0)
    milliseconds_between_frames = max(50, round(1000 / frame_rate))
    refresh_seconds = f"{milliseconds_between_frames / 1000:g}"

    # Die Werte stehen in markierten Zeilen, siehe Kommentare in den beiden Dateien.
    index_content = SECOND_PAGE_INDEX_PATH.read_text(encoding="utf-8")
    index_content = replace_marked_value(
        index_content, r'(var cameraStreamUrl = ")([^"]*)(";)', stream_url, "index.html")
    index_content = replace_marked_value(
        index_content, r'(var cameraSnapshotUrl = ")([^"]*)(";)', snapshot_url, "index.html")
    index_content = replace_marked_value(
        index_content, r'(var minimumMillisecondsBetweenRequests = )(\d+)(;)',
        str(milliseconds_between_frames), "index.html")
    SECOND_PAGE_INDEX_PATH.write_text(index_content, encoding="utf-8")

    frame_content = SECOND_PAGE_CAMERA_FRAME_PATH.read_text(encoding="utf-8")
    frame_content = replace_marked_value(
        frame_content, r'(<img id="camera-snapshot" src=")([^"]*)(")', snapshot_url, "camera-frame.html")
    frame_content = replace_marked_value(
        frame_content, r'(<meta http-equiv="refresh" content=")([^"]*)(")', refresh_seconds, "camera-frame.html")
    SECOND_PAGE_CAMERA_FRAME_PATH.write_text(frame_content, encoding="utf-8")

    print("second_page aktualisiert:")
    print(f"  Livestream  = {stream_url}")
    print(f"  Einzelbild  = {snapshot_url} (Switch-Browser und Seite ohne JavaScript)")
    print(f"  Abstand     = {milliseconds_between_frames} ms pro Einzelbild und Zuschauer")
    return 0


GENERATORS = {
    "firmware-config": generate_firmware_config,
    "frontend-environment": generate_frontend_environment,
    "second-page": generate_second_page,
}


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in GENERATORS:
        sys.exit(f"Verwendung: {sys.argv[0]} {{{'|'.join(GENERATORS)}}}")
    sys.exit(GENERATORS[sys.argv[1]]())
