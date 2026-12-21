"""Mosquitto-Passwortdatei: beim Start/Setup sicherstellen und Passwörter setzen.

mosquitto.conf verlangt password_file (allow_anonymous false) — ohne diese
Datei kommt der Broker-Container gar nicht erst hoch (Restart-Schleife,
"Unable to open pwfile").
"""

import subprocess
import time

from clawmachine_manage.common import (
    REPOSITORY_ROOT,
    compose_command,
    console,
    run_command,
    stream_command,
)

MOSQUITTO_CONFIG_DIRECTORY = REPOSITORY_ROOT / "docker" / "mosquitto" / "config"
MOSQUITTO_PASSWORDS_PATH = MOSQUITTO_CONFIG_DIRECTORY / "passwords"
BROKER_CONTAINER_NAME = "mqtt-broker"
MOSQUITTO_IMAGE = "eclipse-mosquitto:latest"


def mosquitto_password_file_exists() -> bool:
    return MOSQUITTO_PASSWORDS_PATH.exists()


def ensure_mosquitto_password_file() -> bool:
    """Erzeugt die Passwortdatei aus config.ini, falls sie fehlt. True, wenn sie danach existiert."""
    if mosquitto_password_file_exists():
        console.print("\n  [green]✓ Mosquitto-Passwortdatei bereits vorhanden[/]")
        return True

    console.print("\n  [bold dim]▸ Mosquitto-Passwortdatei erzeugen (nicht in Git, siehe .gitignore)[/]")

    # Zugangsdaten aus config.ini/config.local.ini wiederverwenden statt erneut zu parsen.
    from python_server.configuration_loader import load_mqtt_configuration

    mqtt_configuration = load_mqtt_configuration()
    if not mqtt_configuration.username or not mqtt_configuration.password:
        console.print("  [red]✗ [mqtt] username/password fehlen in config.ini/config.local.ini[/]")
        return False

    # chmod im selben Container: die Datei gehört danach root, und der Broker
    # (Benutzer "mosquitto") muss sie lesen können — von außen ginge das nur als root.
    is_created = stream_command(
        [
            "docker", "run", "--rm",
            "-v", f"{MOSQUITTO_CONFIG_DIRECTORY}:/mosquitto/config",
            "--entrypoint", "sh",
            MOSQUITTO_IMAGE,
            "-c",
            'mosquitto_passwd -b -c /mosquitto/config/passwords "$0" "$1"'
            " && chmod 644 /mosquitto/config/passwords",
            mqtt_configuration.username, mqtt_configuration.password,
        ],
        f"Mosquitto-Passwortdatei erzeugen (Benutzer '{mqtt_configuration.username}')",
    )
    return is_created and mosquitto_password_file_exists()


def _is_broker_running() -> bool:
    result = run_command(["docker", "ps", "--format", "{{.Names}}"])
    return BROKER_CONTAINER_NAME in result.stdout.split()


def set_broker_password(mqtt_username: str) -> int:
    """Setzt (interaktiv) das Passwort eines Broker-Benutzers und startet den Broker neu."""
    if not mosquitto_password_file_exists():
        # mosquitto_passwd kann eine fehlende Datei nur mit -c neu anlegen, nicht per
        # "docker exec" in einem Broker, der deswegen gar nicht erst läuft — deshalb
        # über einen eigenständigen Einmal-Container.
        console.print("Keine Passwortdatei gefunden – lege sie neu an...")
        result = subprocess.run([
            "docker", "run", "--rm", "-it",
            "-v", f"{MOSQUITTO_CONFIG_DIRECTORY}:/mosquitto/config",
            MOSQUITTO_IMAGE,
            "mosquitto_passwd", "-c", "/mosquitto/config/passwords", mqtt_username,
        ])
        if result.returncode != 0:
            return result.returncode
        try:
            MOSQUITTO_PASSWORDS_PATH.chmod(0o644)
        except PermissionError:
            pass
    else:
        if not _is_broker_running():
            console.print(f"Container '{BROKER_CONTAINER_NAME}' läuft nicht – starte ihn...")
            subprocess.run(compose_command("up", "-d", BROKER_CONTAINER_NAME))
            for _ in range(10):
                if _is_broker_running():
                    break
                time.sleep(0.5)
            if not _is_broker_running():
                console.print(f"[red]Fehler: Container '{BROKER_CONTAINER_NAME}' konnte nicht gestartet werden.[/]")
                return 1

        result = subprocess.run([
            "docker", "exec", "-it", BROKER_CONTAINER_NAME,
            "mosquitto_passwd", "/mosquitto/config/passwords", mqtt_username,
        ])
        if result.returncode != 0:
            return result.returncode

    run_command(compose_command("up", "-d", BROKER_CONTAINER_NAME))
    run_command(["docker", "restart", BROKER_CONTAINER_NAME])
    console.print(
        f"Passwort für '{mqtt_username}' gesetzt. Broker wurde neu gestartet, damit die Änderung greift."
    )
    return 0
