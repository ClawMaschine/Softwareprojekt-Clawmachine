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
app.add_typer(setup_app, name="setup")
app.add_typer(generate_app, name="generate")

AssumeYesOption = Annotated[
    bool, typer.Option("--yes", "-y", help="Alle Rückfragen mit dem Standardwert beantworten.")
]


# ─── Docker-Services ──────────────────────────────────────────────────────────

@app.command()
def start(
    no_follow: Annotated[bool, typer.Option("--no-follow", help="Nach dem Start keine Server-Logs anzeigen.")] = False,
) -> None:
    """Alle Docker-Services bauen + starten, danach Server-Logs live (Strg+C: Container laufen weiter)."""
    from clawmachine_manage import docker_services
    raise typer.Exit(docker_services.start(should_follow_logs=not no_follow))


@app.command()
def stop() -> None:
    """Alle Docker-Services stoppen (captive-dns und die Admin-Web-UI bleiben an)."""
    from clawmachine_manage import docker_services
    raise typer.Exit(docker_services.stop())


@app.command()
def update() -> None:
    """git pull, danach alle Docker-Services neu bauen und starten (auch die Admin-Web-UI)."""
    from clawmachine_manage import docker_services
    raise typer.Exit(docker_services.update())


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


@app.command()
def emulate(
    kind: Annotated[
        EmulatorKind,
        typer.Argument(help="emulated = nur Uptime, steering = Tastatursteuerung X/Y/Z + Klaue."),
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


def main() -> None:
    app()
