# CLAUDE.md – Projektkontext Clawmachine

## Was ist dieses Projekt?

Ein steuerbarer **Greifautomat (Claw Machine)** als Softwarepraktikum-Projekt. Spieler steuern die
Maschine über ein Control-Panel (Taster), einen Nintendo-Switch-2-Joy-Con (BLE) oder das Webinterface.
Die Logik ist auf mehrere ESP32-Boards und einen zentralen Server-Rechner verteilt, die über MQTT
kommunizieren. Eine ESP32-CAM liefert das Kamerabild für die Spielerseite.

Ausführliche Doku: [README.md](README.md) (Setup, `manage`-Befehle, Konfiguration) und
[docs/mqtt_architektur.md](docs/mqtt_architektur.md) (alle Topics, Datenflüsse, Homing).

---

## Systemarchitektur

```
[Control-Panel]   [Switch-2-Joy-Con]    [Webinterface (Angular)]
 claw_panel_input  claw_switch2_scanner   Browser, MQTT über WebSocket :9001
        \                 |                  /
         v                v                 v
        [MQTT-Broker: Mosquitto :1883 / :9001]  <-->  [Python-Server "server"]
         ^                |                               (FastAPI :8000, Kamera-Proxy, OTA-Firmware)
         |                v
 [claw_endstop]   [claw_motor_controller]          [claw_camera: ESP32-CAM, MJPEG :81]
 Endschalter       X/Y/Z-Stepper + Greifer-Servo     --> second_page (Spielerseite, Port 80)
```

Kernprinzip: **Eingabegeräte sprechen nie direkt mit den Motoren.** Nur der Server schreibt auf
`clawmachine/motor_controller/*`. Beim Start fährt der Server eine Homing-Sequenz anhand der Endstops.

---

## Infrastruktur

| Komponente          | Ort / Port                         | Details                                                    |
|---------------------|------------------------------------|------------------------------------------------------------|
| Server-Rechner      | Intel-Celeron-PC, `192.168.0.103`  | Kein Raspberry Pi. Spannt den WLAN-Hotspot auf             |
| WLAN                | SSID aus `config.ini` `[wifi]`     | Hotspot des Servers (hostapd + dnsmasq), DHCP .100–.200     |
| MQTT-Broker         | Docker `mqtt-broker`, 1883 + 9001  | Mosquitto, Login Pflicht (Benutzer/Passwort aus `config.ini`) |
| Python-Server       | Docker `server`, Port 8000         | `python_server/` (FastAPI + paho-mqtt)                      |
| Webinterface        | Docker `frontend`, Port 8080       | `frontend/` (Angular)                                       |
| Spielerseite        | Docker `second_page`, Port 80      | `second_page/` (statisches HTML, Kamerabild); captive-dns leitet hierher |
| Captive DNS         | Docker `captive-dns`, Host-Netz :53 | Leitet alle DNS-Anfragen im Hotspot auf den Server um      |
| ESP32-CAM           | feste IP `192.168.0.50`, Port 81   | `[camera] esp32_static_ip` in `config.ini`                  |

---

## ESP32-Boards (PlatformIO, Arduino-Framework)

| PlatformIO env               | Quellordner                   | MQTT-Client-ID          | Rolle                                            |
|------------------------------|-------------------------------|-------------------------|--------------------------------------------------|
| `claw_motor_controller`      | `src_claw_motor_controller/`  | `claw_motor_controller` | X/Y/Z-Schrittmotoren + Greifer-Servo (Adafruit Motor Shield V2) |
| `claw_endstop`               | `src_claw_endstop/`           | `claw_endstop`          | Meldet Endschalter-Zustände                      |
| `claw_panel_input`           | `src_claw_panel_input/`       | `claw_player_input`     | Physische Taster des Spielers (Client-ID bewusst alt belassen) |
| `claw_switch2_scanner`       | `src_claw_switch2_scanner/`   | `claw_switch2_scanner`  | Switch-2-Joy-Con per BLE (NimBLE)                |
| `claw_camera`                | `src_claw_camera/`            | `claw_camera`           | ESP32-CAM (AI-Thinker), MJPEG-Stream, OTA-fähig  |
| `claw_camera_access_point`   | `src_claw_camera/`            | –                       | Testvariante: eigenes WLAN, kein MQTT/OTA        |
| `esp_test`                   | `src_esp_test/`               | –                       | Hardware-Test (Motoren/Servo)                    |

Altlasten, nicht mehr in Gebrauch (nicht ohne Rückfrage löschen):
- `platformio.ini` enthält noch `src_claw_bluetooth_devices_test` und `claw_bt_scanner`; die Ordner dazu existieren nicht mehr.
- `src/`, `CMakeLists.txt`, `sdkconfig.*`, `local_components/`, `patches/` stammen vom früheren
  ESP-IDF/Bluepad32-Build für den alten Joy-Con-Empfänger `claw_player_input`.

---

## MQTT-Topics (Kurzfassung)

Alle Topics beginnen mit `clawmachine/`, die Namen stehen zentral in
`python_server/clawmachine/topics.py`. Vollständige Liste: `docs/mqtt_architektur.md`.

| Topic (ohne Präfix)                       | Richtung          | Inhalt                                         |
|-------------------------------------------|-------------------|------------------------------------------------|
| `<name>/status`, `<name>/metadata/uptime` | Gerät → Server    | Online-Status (LWT) und Heartbeat aller Geräte |
| `<name>/registered`                       | Server → Gerät    | Einmalige Bestätigung der Registrierung        |
| `player_input/panel`, `player_input/joycon` | Eingabe → Server | Tastenzustand als JSON                         |
| `endstop/state`                           | Endstop → Server  | Endschalter-Zustände                           |
| `motor_controller/motor/command`          | Server → Motor    | `X:<v>`, `Y:<v>`, `Z:<v>`, `stop:<Achse>`, Greifer |
| `motor_controller/settings`               | Server → Motor    | Geschwindigkeit/Beschleunigung                 |
| `web_interface/*`                         | Web ↔ Server      | Befehle und Antworten des Webinterface         |
| `<name>/ota`, `<name>/ota/status`         | manage → Gerät    | OTA-Update (Download-URL) und Rückmeldung      |
| `claw_camera/stream_url`                  | Kamera → Server   | Stream-URL der ESP32-CAM                       |

Es gibt kein Anmelde-Topic: Der Server registriert ein Gerät in der `DeviceRegistry`, sobald es zum
ersten Mal auf einem seiner Topics sendet.

---

## Gemeinsamer Code

- `lib/claw_mqtt_connection/` – `ClawMqttConnection`: WiFi + MQTT-Verbindung für alle ESP32-Boards.
- `lib/claw_ota/` – `ClawOtaUpdater`: OTA-Update per MQTT-Befehl + HTTP-Download vom Server.
- `lib/claw_motor/` – `ClawStepperMotor`, `ClawServoMotor`.
- `include/firmware_config.h` – **generiert** aus `config.ini` (`uv run manage generate firmware-config`),
  nicht von Hand bearbeiten.

---

## Python-Projekt (uv) und `manage`

Abhängigkeiten in `pyproject.toml` + `uv.lock` (Repo-Root).

```bash
uv sync                          # .venv anlegen/aktualisieren
uv run clawmachine-server        # Python-Server lokal starten (ohne Docker)
uv run manage --help             # start, stop, dashboard, logs, mqtt-messages, emulate, ota,
                                 # camera-emulator, generate, setup, ...
uv run manage start              # alle Docker-Services bauen + starten
uv run manage ota <env>          # Firmware bauen und per OTA verteilen
uv run manage internet enable    # Server-Internet an Hotspot-Geräte weitergeben (disable/status)
```

- `manage` ist das Paket `clawmachine_manage/` (Typer-CLI in `cli.py`, Fachlogik je Modul).
  Neue Verwaltungsaufgaben dort als Befehl ergänzen, nicht als neues Skript unter `scripts/`.
- `scripts/` enthält nur noch Wrapper, die an `manage` weiterleiten, plus die uv-Bootstrap-Skripte
  `scripts/setup/{setup_server,init_project}.sh` und den PlatformIO-Hook `scripts/dev/add_network_include.py`.
- `clawmachine_manage/generate.py` bleibt reine Standardbibliothek: der Frontend-Docker-Build ruft es direkt auf.
- `typer`/`rich` sind in der `dev`-Gruppe; das Server-Image nutzt `uv sync --no-dev`.

Konfiguration: `config.ini` (+ optional `config.local.ini`, gitignored) im Repo-Root. Abschnitte:
`[mqtt]`, `[wifi]`, `[hotspot]`, `[camera]`, `[positioning]`, `[motor_speed]`. Nach Änderungen
`firmware-config` bzw. `frontend-environment` neu generieren und betroffene Boards neu flashen.

---

## PlatformIO Build-Regeln

**Vor jeder Änderung: `platformio.ini` lesen.**

Jedes Board hat ein eigenes `[env:...]`. Source-Ordner werden über `build_src_filter` gesteuert
(`+<../src_xyz/*> -<*>`), nicht über `src_dir` (pro Environment wirkungslos).

```bash
pio run -e claw_motor_controller
pio run -e claw_camera
pio run -e claw_switch2_scanner
```

Wenn gemeinsamer Code (`lib/` oder `include/`) geändert wird: alle betroffenen Environments bauen.
Upload-Geschwindigkeit bewusst 115200 (CP2102-Adapter sind bei höheren Raten instabil).

---

## Projektstruktur

```
platformio.ini              ← Build-Konfiguration aller ESP32-Boards
config.ini                  ← zentrale Konfiguration (Server + Firmware)
include/firmware_config.h   ← generiert aus config.ini
lib/                        ← gemeinsame ESP32-Libraries (MQTT, OTA, Motoren)
src_claw_*/, src_esp_test/  ← Firmware je Board
python_server/              ← zentrale Steuerlogik (FastAPI + MQTT), emulierte ESPs
frontend/                   ← Angular-Webinterface
second_page/                ← Spielerseite mit Kamerabild
clawmachine_manage/         ← `uv run manage …`: Docker, Setup, Hotspot, OTA, Generatoren, Emulatoren
docker/                     ← Compose-Dateien + Dockerfiles aller Services
firmware_updates/           ← gebaute .bin-Dateien für OTA (vom Server ausgeliefert)
docs/                       ← MQTT-Architektur, Klassendiagramm, Berichte, Präsentation
scripts/                    ← Wrapper → manage; uv-Bootstrap in scripts/setup/*.sh
```

---

## Namens- und Codierungsregeln

- **Lesbarkeit vor Kürze** – keine kryptischen Abkürzungen (`serverConnectionState` statt `srvSt`)
- Boolesche Variablen mit Präfix: `is`, `has`, `should`, `can`
- Pin-Namen vollständig: `clawOpenLimitSwitchPin` statt `sw1Pin`
- Funktionen mit Verb: `initializeWifiConnection()`, `readClawPosition()`
- Konstanten sprechend: `kStatusSendIntervalMs` oder `STATUS_SEND_INTERVAL_MS`
- Gemeinsamer Code gehört in `lib/` oder `include/`, nicht per Copy-Paste in mehrere `src_*`
- Kein Board-spezifischer Code (feste Pins, Hostnamen, Rollenlogik) in `lib/`
- Keine Ordnerstruktur ohne ausdrücklichen Auftrag umbauen, Environments/Ordner nicht ungefragt umbenennen
- Keine ungetesteten Hardware-Behauptungen machen

## Commit-Nachrichten

Kurz und aussagekräftig, mit betroffenem Board bzw. Bereich als Präfix, z.B.
`claw_camera: MJPEG-Stream auf 20 FPS begrenzt`, `server: Kamera-Proxy für second_page`,
`manage: setup hotspot --uninstall`. Keine Platzhalter-Nachrichten wie `.`.
