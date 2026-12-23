# Softwarepraktikum-Clawmachine

Steuerbarer Greifautomat auf Basis von ESP32-Boards, einem zentralen Python-Server und einem MQTT-Broker (Eclipse Mosquitto via Docker).

---

## Schnellstart

Alle Verwaltungsaufgaben laufen über ein Werkzeug: **`uv run manage <befehl>`**
(Paket `clawmachine_manage/`, Python-Abhängigkeiten in `pyproject.toml` + `uv.lock`).
`uv run manage --help` bzw. `uv run manage <befehl> --help` zeigt alle Optionen.

### Lokale Entwicklung (Entwicklungsrechner)

```bash
./scripts/setup/init_project.sh      # installiert uv falls nötig, dann: manage setup dev
uv run manage start
```

`setup dev` richtet PlatformIO, die Bluepad32-/ESP-IDF-Komponenten und `config.local.ini` (aus der Vorlage) ein.
Die Python-Abhängigkeiten installiert `uv sync`.

### Server-Setup (Ubuntu / Raspberry Pi)

```bash
./scripts/setup/setup_server.sh      # installiert uv falls nötig, dann: manage setup server
uv run manage start
```

Ist uv schon installiert, reicht `uv run manage setup server`. Befehle, die root brauchen, fragen selbst per `sudo` nach.
Der Ablauf zeigt den Systemzustand, plant die Schritte (Docker, uv sync, WLAN-Hotspot, Mosquitto-Passwortdatei) und fragt vor der Ausführung nach Bestätigung.

---

## `manage` – Befehle

| Befehl | Zweck |
|---|---|
| `manage start` | Alle Docker-Services bauen + starten, danach Server-Logs live (Strg+C: Container laufen weiter) |
| `manage stop` | Alle Docker-Services stoppen (`captive-dns` bleibt für den Hotspot an) |
| `manage dashboard` | Alle Services starten, ein Log-Tile pro Container; Strg+C stoppt alle Container |
| `manage logs [service]` | Logs eines Services live (Standard: `mqtt-broker`) |
| `manage mqtt-messages [topic]` | Alle MQTT-Nachrichten mitschneiden (Standard: `#`) |
| `manage broker-password <user>` | Passwort eines MQTT-Benutzers setzen |
| `manage emulate [emulated\|steering]` | Simulierten ESP32 starten (`emulated` = nur Uptime, `steering` = Tastatursteuerung X/Y/Z + Klaue) |
| `manage ota <env> [--no-build] …` | Firmware bauen und OTA-Update per MQTT anstoßen |
| `manage generate firmware-config` | `config.ini` → `include/firmware_config.h` |
| `manage generate frontend-environment` | `config.ini` → `frontend/src/environments/environment.ts` |
| `manage setup dev [-y]` | Lokale Entwicklungsumgebung einrichten |
| `manage setup server [-y]` | Server einrichten (root) |
| `manage setup hotspot [-y] [--uninstall]` | WLAN-Hotspot einrichten bzw. zurückbauen (root) |
| `manage internet enable\|disable\|status` | Internet des Servers an Hotspot-Geräte weitergeben (NAT + captive-dns im Internet-Modus, die Switch bleibt auf der second_page; root) |
| `manage setup install-debs` | `.deb`-Pakete aus `data/deb_files/` installieren (Offline, root) |

Die alten Skripte unter `scripts/` (z.B. `python3 scripts/run/start_project.py`) gibt es weiterhin als
dünne Wrapper, die an `manage` weiterleiten. Eigene Logik haben nur noch `scripts/setup/setup_server.sh` und
`scripts/setup/init_project.sh` (installieren uv beim ersten Mal) sowie der PlatformIO-Buildhook
`scripts/dev/add_network_include.py`.

---

### Abläufe

```
╔══════════════════════════════════════════════════════════════════╗
║  EINMALIG – Lokale Entwicklung (Dev-PC)                          ║
╚══════════════════════════════════════════════════════════════════╝

  ./scripts/setup/init_project.sh
  ├── uv installieren (falls nicht vorhanden)
  ├── uv sync                         (.venv aus pyproject.toml + uv.lock)
  └── uv run manage setup dev
          - PlatformIO-Python-Umgebung + Projektabhängigkeiten
          - Bluepad32-/ESP-IDF-Komponenten in local_components/
          - config.local.ini aus Vorlage


╔══════════════════════════════════════════════════════════════════╗
║  EINMALIG – Server-Setup (Raspberry Pi)                          ║
╚══════════════════════════════════════════════════════════════════╝

  ./scripts/setup/setup_server.sh     (bzw. uv run manage setup server)  ← TUI ✦
  ├── uv installieren + uv sync
  ├── apt-get update / upgrade
  ├── Docker CE + Compose installieren, Benutzer → docker-Gruppe
  ├── mosquitto-clients
  ├── manage setup hotspot            ← TUI ✦
  │       - Erkennt WLAN-Interface (wlan0 / wlo1)
  │       - Liest SSID + Passwort aus config.ini
  │       - Konfiguriert hostapd + dnsmasq + Boot-Dienst
  └── Mosquitto-Passwortdatei aus config.ini


╔══════════════════════════════════════════════════════════════════╗
║  NACH JEDER config.ini-ÄNDERUNG (Dev-PC)                         ║
╚══════════════════════════════════════════════════════════════════╝

  uv run manage generate firmware-config
  │   Liest config.ini (+ config.local.ini)
  └── Schreibt include/firmware_config.h
          └──► pio run -e <env>   (ESP flashen)


╔══════════════════════════════════════════════════════════════════╗
║  Projekt starten / stoppen                                       ║
╚══════════════════════════════════════════════════════════════════╝

  uv run manage start                 ← TUI ✦
  ├── Mosquitto-Passwortdatei sicherstellen
  ├── docker compose build        (mqtt-broker, captive-dns, frontend, server, second_page)
  ├── docker compose up -d
  └── docker compose logs -f server   (Strg+C → Container laufen weiter)

  uv run manage stop                  ← TUI ✦
  └── alle Services stoppen + entfernen, captive-dns bleibt an

  uv run manage dashboard             ← TUI ✦
  ├── build + up -d, ein Log-Tile pro Container
  └── Strg+C ──► docker compose down
```

> **✦ TUI-Befehle** zeigen vor der Ausführung den aktuellen Systemzustand,
> die geplanten Änderungen und fragen nach Bestätigung.
> Sie sind idempotent – mehrfach ausführbar.

---

## Topic-Struktur

| TOPIC | retained | Beschreibung |
| --- | --- | --- | 
| `clawmachine/<device_id>/announce` | ja | beim Boot gesendet|
| `clawmachine/<device_id>/status` | nein | online/offline (via LWT) |
| `clawmachine/<device_id>/telemetry` | nein | laufende Daten (z.B. Motorposition) |
| `clawmachine/<device_id>/cmd` | nein | Server → Controller (Befehle) |

---

## Konfiguration

Die Projektkonfiguration liegt in zwei Dateien im Projektroot:

| Datei | Zweck | In git? |
|---|---|---|
| `config.ini` | Standardwerte für den Server-Betrieb | ja |
| `config.local.ini` | Lokale Überschreibungen (z. B. Broker-IP) | nein (gitignored) |

`config.local.ini` überschreibt `config.ini`. Es genügt, nur die abweichenden Werte einzutragen.

### config.ini — Felder

```ini
[mqtt]
broker = 192.168.0.103       # Adresse des MQTT-Brokers
                             # Server: localhost (Broker läuft lokal)
                             # Lokal:  192.168.0.103 (Broker auf dem Pi)
port = 1883                  # MQTT-Port (Standard: 1883)
username = clawmachine       # MQTT-Benutzername
password = claw_secret       # MQTT-Passwort

# Nur Python-Server
client_id = server
connect_timeout_seconds = 5

[wifi]
# ESP-Firmware — wird via generate_firmware_config.py in firmware_config.h geschrieben
ssid = clawmachine_server    # SSID des Raspberry Pi Hotspots
password = claw_secret       # WiFi-Passwort

[hotspot]
# Raspberry Pi Access Point — wird von setup_hotspot.py verwendet
# SSID und Passwort kommen aus [wifi]
ip = 192.168.0.103           # Feste IP des Pi im Hotspot-Netz
prefix = 24
dhcp_start = 192.168.0.100   # DHCP-Bereich für ESP32-Boards
dhcp_end = 192.168.0.200
dhcp_lease = 12h
channel = 6
```

### Lokale Entwicklung: config.local.ini anlegen

```bash
cp config.local.ini.example config.local.ini
# broker-Zeile anpassen, z. B.:
#   broker = 192.168.0.103
```

Die Datei wird von git ignoriert.

### ESP-Firmware-Konfiguration generieren

Geteilte Werte (MQTT-Broker-Adresse, WiFi-Zugangsdaten) werden aus `config.ini`/`config.local.ini` in `include/firmware_config.h` geschrieben:

```bash
python scripts/dev/generate_firmware_config.py
# danach ESP bauen:
pio run -e claw_motor_controller
```

---

## Python-Server manuell starten

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r python_server/requirements.txt
python -m python_server
```

---

## Docker-Services (MQTT-Broker, CaptiveDNS, Frontend, Server)

Alle Services laufen als ein Docker-Compose-Stack und werden gemeinsam gestartet/gestoppt:

```bash
python3 scripts/run/start_project.py  # bauen + starten, Server-Logs live
python3 scripts/run/stop_project.py   # stoppen
./scripts/dev/mqtt_broker_logs.sh     # nur Broker-Logs anzeigen
./scripts/dev/mqtt_message_logs.sh    # alle MQTT-Nachrichten mitschneiden
```

---

## ESP32-Firmware bauen

```bash
pio run -e claw_motor_controller   # Motor-Controller
pio run -e claw_server             # Control Panel
pio run -e claw_player_input       # Joy-Con Empfänger
```

Gemeinsame compile-time Konfiguration: `include/firmware_config.h`  
Geteilte Werte aus `config.ini` generieren: `python scripts/dev/generate_firmware_config.py`

---

## Emulator (ohne Hardware testen)

```bash
./scripts/dev/run_emulated_esp_once.sh              # generischer ESP (nur Uptime)
./scripts/dev/run_emulated_esp_once.sh steering      # Tastatursteuerung (WASD + Q/E + O/C),
                                                      # sendet X:/Y:/Z:/claw:-Befehle an den Server,
                                                      # der Server leitet sie an den Motor-Controller weiter
```

Simuliert ein ESP-Gerät und sendet Uptime-Daten an den Broker.
