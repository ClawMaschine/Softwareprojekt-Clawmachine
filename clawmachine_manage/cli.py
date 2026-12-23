"""Einstiegspunkt `manage` (siehe [project.scripts] in pyproject.toml).

Jeder Befehl reicht nur an das zuständige Fachmodul weiter. Fachmodule werden
erst im Befehl importiert, damit `manage --help` schnell bleibt und z.B.
`generate` ohne Docker/paho funktioniert.
"""

import runpy
from enum import Enum
from typing import Annotated, Optional

import typer

from clawmachine_manage.common import require_root

app = typer.Typer(
    name="manage",
    help="Clawmachine – Projektverwaltung (Docker-Services, Setup, Firmware, Entwicklung).",
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode="rich",
)
setup_app = typer.Typer(help="Einmalige Einrichtung (Entwicklungsrechner, Server, Hotspot).", no_args_is_help=True)
generate_app = typer.Typer(help="Konfigurationsdateien aus config.ini erzeugen.", no_args_is_help=True)
camera_emulator_app = typer.Typer(
    help="Webcam des eigenen Rechners als Kamera der Maschine (Docker, ersetzt die ESP32-CAM).",
    no_args_is_help=True,
)
app.add_typer(setup_app, name="setup")
app.add_typer(generate_app, name="generate")
internet_app = typer.Typer(
    help="Internet des Servers an die Geräte im Hotspot weitergeben (Switch bleibt auf der second_page).",
    no_args_is_help=True,
)
app.add_typer(camera_emulator_app, name="camera-emulator")
app.add_typer(internet_app, name="internet")

AssumeYesOption = Annotated[
    bool, typer.Option("--yes", "-y", help="Alle Rückfragen mit dem Standardwert beantworten.")
]


# ─── Docker-Services ──────────────────────────────────────────────────────────

@app.command()
def start() -> None:
    """Alle Docker-Services bauen + starten, danach Server-Logs live (Strg+C: Container laufen weiter)."""
    from clawmachine_manage import docker_services
    raise typer.Exit(docker_services.start())


@app.command()
def stop() -> None:
    """Alle Docker-Services stoppen (captive-dns bleibt für den Hotspot an)."""
    from clawmachine_manage import docker_services
    raise typer.Exit(docker_services.stop())


@app.command()
def dashboard() -> None:
    """Alle Services starten, jeden Container in einem eigenen Log-Tile zeigen (Strg+C: alle stoppen)."""
    from clawmachine_manage import docker_services
    raise typer.Exit(docker_services.dashboard())


@app.command()
def logs(
    service: Annotated[str, typer.Argument(help="Compose-Service, z.B. server, frontend, mqtt-broker.")] = "mqtt-broker",
) -> None:
    """Logs eines Docker-Services live verfolgen."""
    from clawmachine_manage import docker_services
    raise typer.Exit(docker_services.follow_logs(service))


@app.command("mqtt-messages")
def mqtt_messages(
    topic: Annotated[str, typer.Argument(help="MQTT-Topic-Filter.")] = "#",
) -> None:
    """Alle MQTT-Nachrichten im Broker mitschneiden (mosquitto_sub im Container)."""
    from clawmachine_manage import docker_services
    raise typer.Exit(docker_services.follow_mqtt_messages(topic))


@app.command("broker-password")
def broker_password(
    username: Annotated[str, typer.Argument(help="MQTT-Benutzername.")],
) -> None:
    """Passwort eines MQTT-Benutzers setzen (legt die Passwortdatei bei Bedarf an)."""
    from clawmachine_manage import mosquitto
    raise typer.Exit(mosquitto.set_broker_password(username))


# ─── Entwicklung ──────────────────────────────────────────────────────────────

class EmulatorKind(str, Enum):
    emulated = "emulated"
    steering = "steering"
    camera = "camera"


@app.command()
def emulate(
    kind: Annotated[
        EmulatorKind,
        typer.Argument(help="emulated = nur Uptime, steering = Tastatursteuerung X/Y/Z + Klaue, "
                            "camera = Webcam statt ESP32-CAM (ohne Docker, braucht root; "
                            "sonst `manage camera-emulator start`)."),
    ] = EmulatorKind.emulated,
) -> None:
    """Simulierten ESP32 starten, der sich am Broker meldet."""
    try:
        runpy.run_module(f"python_server.emulated_esp.{kind.value}", run_name="__main__")
    except KeyboardInterrupt:
        pass


@app.command()
def ota(
    environment: Annotated[str, typer.Argument(help="PlatformIO-Environment, z.B. claw_motor_controller.")],
    device: Annotated[Optional[str], typer.Option(help="MQTT-Gerätename (Standard: Client-ID aus platformio.ini).")] = None,
    download_host: Annotated[Optional[str], typer.Option(help="Host in der Download-URL (Standard: \\[mqtt] broker aus config.ini).")] = None,
    download_port: Annotated[int, typer.Option(help="HTTP-Port des Servers.")] = 8000,
    timeout: Annotated[int, typer.Option(help="Sekunden auf Status-Antwort des Geräts warten.")] = 180,
    no_build: Annotated[bool, typer.Option("--no-build", help="Nicht neu bauen, vorhandenes firmware.bin nutzen.")] = False,
    host_pio: Annotated[bool, typer.Option("--host-pio", help="Mit lokal installiertem PlatformIO statt im Docker-Container bauen.")] = False,
) -> None:
    """Firmware eines Boards bauen und das OTA-Update per MQTT anstoßen."""
    from clawmachine_manage.ota import run_ota_update
    raise typer.Exit(run_ota_update(
        environment, device=device, download_host=download_host, download_port=download_port,
        timeout=timeout, no_build=no_build, host_pio=host_pio,
    ))


# ─── Kamera-Emulator ──────────────────────────────────────────────────────────

@camera_emulator_app.command("start")
def camera_emulator_start(
    video_device: Annotated[str, typer.Option(help="Webcam des Rechners.")] = "/dev/video0",
    follow: Annotated[bool, typer.Option("--follow/--no-follow", help="Danach Logs live zeigen.")] = True,
) -> None:
    """Container bauen und starten. Läuft dauerhaft, aktiv nur im WLAN der Maschine."""
    from clawmachine_manage import camera_emulator
    raise typer.Exit(camera_emulator.start(video_device, follow))


@camera_emulator_app.command("stop")
def camera_emulator_stop() -> None:
    """Container stoppen und entfernen (nimmt die Kamera-IP vom Interface)."""
    from clawmachine_manage import camera_emulator
    raise typer.Exit(camera_emulator.stop())


@camera_emulator_app.command("logs")
def camera_emulator_logs() -> None:
    """Logs des Kamera-Emulators live verfolgen."""
    from clawmachine_manage import camera_emulator
    raise typer.Exit(camera_emulator.follow_logs())


@camera_emulator_app.command("status")
def camera_emulator_status() -> None:
    """Zeigt, ob der Container läuft."""
    from clawmachine_manage import camera_emulator
    raise typer.Exit(camera_emulator.status())


# ─── generate ─────────────────────────────────────────────────────────────────

@generate_app.command("firmware-config")
def generate_firmware_config() -> None:
    """config.ini → include/firmware_config.h (danach Firmware neu bauen)."""
    from clawmachine_manage import generate
    raise typer.Exit(generate.generate_firmware_config())


@generate_app.command("frontend-environment")
def generate_frontend_environment() -> None:
    """config.ini → frontend/src/environments/environment.ts."""
    from clawmachine_manage import generate
    raise typer.Exit(generate.generate_frontend_environment())


@generate_app.command("second-page")
def generate_second_page() -> None:
    """config.ini [camera] → Kamera-Adresse der Spielerseite (second_page/)."""
    from clawmachine_manage import generate
    raise typer.Exit(generate.generate_second_page())


# ─── setup ────────────────────────────────────────────────────────────────────

@setup_app.command("dev")
def setup_development(assume_yes: AssumeYesOption = False) -> None:
    """Lokale Entwicklungsumgebung: PlatformIO, Bluepad32-/ESP-IDF-Komponenten, config.local.ini."""
    from clawmachine_manage.setup_development import run_development_setup
    raise typer.Exit(run_development_setup(assume_yes))


@setup_app.command("server")
def setup_server(assume_yes: AssumeYesOption = False) -> None:
    """Server einrichten: Docker, uv sync, WLAN-Hotspot, Mosquitto-Passwortdatei (fragt nach sudo)."""
    require_root()
    from clawmachine_manage.setup_server import run_server_setup
    raise typer.Exit(run_server_setup(assume_yes))


@setup_app.command("hotspot")
def setup_hotspot(
    assume_yes: AssumeYesOption = False,
    uninstall: Annotated[bool, typer.Option("--uninstall", help="Hotspot-Einrichtung rückgängig machen.")] = False,
) -> None:
    """WLAN-Interface als Access Point einrichten bzw. mit --uninstall zurückbauen (fragt nach sudo)."""
    require_root()
    from clawmachine_manage import hotspot
    raise typer.Exit(hotspot.run_hotspot_uninstall() if uninstall else hotspot.run_hotspot_setup(assume_yes))


@setup_app.command("install-debs")
def setup_install_debs() -> None:
    """.deb-Pakete aus data/deb_files/ installieren (Offline-Installation, fragt nach sudo)."""
    require_root()
    from clawmachine_manage.deb_packages import install_deb_packages
    raise typer.Exit(install_deb_packages())



# ─── Internetzugang im Hotspot ────────────────────────────────────────────────

@internet_app.command("enable")
def internet_enable() -> None:
    """Internet an: NAT zum Internet-Interface, captive-dns fragt echte DNS-Server (fragt nach sudo)."""
    require_root()
    from clawmachine_manage import hotspot_internet
    raise typer.Exit(hotspot_internet.enable())


@internet_app.command("disable")
def internet_disable() -> None:
    """Internet aus: NAT-Regeln weg, captive-dns leitet wieder alles auf die second_page (fragt nach sudo)."""
    require_root()
    from clawmachine_manage import hotspot_internet
    raise typer.Exit(hotspot_internet.disable())


@internet_app.command("status")
def internet_status() -> None:
    """Zeigt, ob der Internetzugang an ist, mit DNS-Upstream und iptables-Regeln (fragt nach sudo)."""
    require_root()
    from clawmachine_manage import hotspot_internet
    raise typer.Exit(hotspot_internet.status())


@internet_app.command("apply", hidden=True)
def internet_apply() -> None:
    """Nur NAT-Regeln neu setzen, falls an (vom Boot-Dienst aufgerufen)."""
    require_root()
    from clawmachine_manage import hotspot_internet
    raise typer.Exit(hotspot_internet.apply())


def main() -> None:
    app()
