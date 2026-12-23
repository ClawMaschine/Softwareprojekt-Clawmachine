"""Gemeinsame Helfer aller manage-Befehle: Pfade, Docker-Compose-Aufruf,
Subprozesse mit Log-Einfärbung und Root-Rechte."""

import os
import pwd
import re
import shutil
import subprocess
import sys
from configparser import ConfigParser
from pathlib import Path

from rich.console import Console

console = Console()

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
CONFIG_INI_PATH = REPOSITORY_ROOT / "config.ini"
CONFIG_LOCAL_INI_PATH = REPOSITORY_ROOT / "config.local.ini"

COMPOSE_FILE_PATH = REPOSITORY_ROOT / "docker" / "docker-compose.yml"
# Lokaler, nicht eingecheckter Override (siehe docker/docker-compose.override.yml).
# Mit explizitem -f wird er von docker compose NICHT automatisch geladen.
COMPOSE_OVERRIDE_FILE_PATH = COMPOSE_FILE_PATH.with_name("docker-compose.override.yml")
# Reicht die USB-Webcam an den Server-Container durch. Nur dabei, wenn sie gebraucht wird
# und angeschlossen ist: ein fehlendes Gerät in devices: verhindert sonst den Containerstart.
USB_CAMERA_COMPOSE_FILE_PATH = COMPOSE_FILE_PATH.with_name("docker-compose.usb-camera.yml")
USB_CAMERA_DEVICE_ENVIRONMENT_VARIABLE = "CLAWMACHINE_CAMERA_DEVICE"


def usb_camera_device_path() -> Path | None:
    """/dev/video<device_index> bei [camera] source = usb, sonst None (Bild kommt von der ESP32-CAM)."""
    config = ConfigParser()
    config.read([CONFIG_INI_PATH, CONFIG_LOCAL_INI_PATH])
    if config.get("camera", "source", fallback="usb").strip().lower() != "usb":
        return None
    return Path(f"/dev/video{config.getint('camera', 'device_index', fallback=0)}")


def compose_command(*arguments: str) -> list[str]:
    """`docker compose -f ... [-f usb-camera] [-f override] <arguments>` als Befehlsliste."""
    file_arguments = ["-f", str(COMPOSE_FILE_PATH)]
    camera_device_path = usb_camera_device_path()
    if camera_device_path is not None and camera_device_path.exists():
        file_arguments += ["-f", str(USB_CAMERA_COMPOSE_FILE_PATH)]
        # Von docker-compose.usb-camera.yml gelesen; subprocess erbt die Umgebung.
        os.environ[USB_CAMERA_DEVICE_ENVIRONMENT_VARIABLE] = str(camera_device_path)
    if COMPOSE_OVERRIDE_FILE_PATH.exists():
        file_arguments += ["-f", str(COMPOSE_OVERRIDE_FILE_PATH)]
    return ["docker", "compose", *file_arguments, *arguments]


def compose_service_names() -> list[str]:
    result = run_command(compose_command("config", "--services"))
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


# ─── Log-Level-Erkennung ─────────────────────────────────────────────────────
# Erkennt Level aus: uvicorn, FastAPI, paho-mqtt, apt, docker

_LEVEL_PATTERNS = [
    (re.compile(r"\b(CRITICAL|FATAL)\b"),                                            "CRIT ", "bold red"),
    (re.compile(r"\b(ERROR|error|Fehler|failed|FAILED|Exception|Traceback)\b"),      "ERROR", "red"),
    (re.compile(r"\b(WARNING|Warning|WARN|Warnung|DeprecationWarning)\b"),           "WARN ", "yellow"),
    (re.compile(r"\bDEBUG\b"),                                                       "DEBUG", "dim blue"),
    (re.compile(r"\b(Started|Running|Connected|Startup|ready|started|connected)\b"), "INFO ", "green"),
    (re.compile(r"^\s*(INFO|info)\b|INFO:"),                                         "INFO ", "cyan"),
    (re.compile(r"\b(Pulling|pulled|Creating|created|Starting|done|Done|OK|bereits|already)\b"), "INFO ", "cyan"),
]


def classify_log_line(line: str) -> tuple[str, str]:
    """Liefert (Level-Tag, rich-Stil) für eine Logzeile."""
    for pattern, level, style in _LEVEL_PATTERNS:
        if pattern.search(line):
            return level, style
    return "INFO ", "dim"


def print_log_line(line: str) -> None:
    line = line.rstrip()
    if not line:
        return
    level, style = classify_log_line(line)
    console.print(f"  [{style}][{level}][/{style}] {line}", highlight=False, markup=True)


# ─── Subprozesse ──────────────────────────────────────────────────────────────

def run_command(command: list[str], **keyword_arguments) -> subprocess.CompletedProcess:
    """Führt einen Befehl still aus und fängt die Ausgabe ab."""
    return subprocess.run(command, capture_output=True, text=True, **keyword_arguments)


def stream_command(command: list[str], title: str, **keyword_arguments) -> bool:
    """Führt einen Befehl aus und streamt die Ausgabe mit Log-Level-Tags."""
    console.print(f"\n  [bold dim]▸ {title}[/]")
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **keyword_arguments
    )
    for line in process.stdout:
        print_log_line(line)
    process.wait()
    if process.returncode != 0:
        console.print(f"  [red]✗ {title} fehlgeschlagen (exit {process.returncode})[/]")
        return False
    console.print(f"  [green]✓ {title}[/]")
    return True


def is_docker_available() -> bool:
    return shutil.which("docker") is not None


def ensure_docker_and_compose_file() -> bool:
    if not is_docker_available():
        console.print("  [red]✗ docker nicht gefunden – bitte `uv run manage setup server` ausführen[/]")
        return False
    if not COMPOSE_FILE_PATH.exists():
        console.print(f"  [red]✗ {COMPOSE_FILE_PATH} nicht gefunden[/]")
        return False
    return True


# ─── Root-Rechte ──────────────────────────────────────────────────────────────

def require_root() -> None:
    """Startet den aktuellen manage-Aufruf per sudo neu, falls nicht root.

    Nutzt das Python der Projekt-venv statt `uv`, weil `uv` unter sudo meist nicht
    im PATH liegt (liegt in ~/.local/bin des aufrufenden Benutzers).
    """
    if os.geteuid() == 0:
        return
    console.print("[dim]Root-Rechte nötig – starte per sudo neu …[/]")
    command = ["sudo", sys.executable, "-m", "clawmachine_manage", *sys.argv[1:]]
    os.chdir(REPOSITORY_ROOT)
    os.execvp("sudo", command)


def invoking_user_name() -> str | None:
    """Der Benutzer hinter sudo (bzw. der aktuelle, wenn nicht per sudo)."""
    user_name = os.environ.get("SUDO_USER") or os.environ.get("USER")
    if not user_name or user_name == "root":
        return None
    return user_name


def as_invoking_user(command: list[str]) -> list[str]:
    """Befehl als ursprünglicher Benutzer ausführen, wenn wir per sudo laufen —
    sonst gehören z.B. .venv-Dateien danach root."""
    user_name = invoking_user_name()
    if os.geteuid() == 0 and user_name:
        return ["sudo", "-u", user_name, "-H", *command]
    return command


def find_uv_executable() -> str | None:
    """`uv` finden, auch unter sudo (dort fehlt ~/.local/bin im PATH)."""
    found = shutil.which("uv")
    if found:
        return found
    user_name = invoking_user_name()
    if user_name:
        home_directory = Path(pwd.getpwnam(user_name).pw_dir)
        for candidate in (home_directory / ".local" / "bin" / "uv", home_directory / ".cargo" / "bin" / "uv"):
            if candidate.exists():
                return str(candidate)
    return None
