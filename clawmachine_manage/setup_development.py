"""Lokale Entwicklungsumgebung einrichten (Port von scripts/setup/init_project.sh).

Python-Abhängigkeiten laufen über `uv sync`. Hier geht es um alles andere:
PlatformIO-Python-Umgebung, PlatformIO-Projektabhängigkeiten, Bluepad32-/ESP-IDF-
Komponenten in local_components/ und config.local.ini aus der Vorlage.
"""

import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path

from rich.prompt import Confirm
from rich.rule import Rule

from clawmachine_manage.common import REPOSITORY_ROOT, console, find_uv_executable

PLATFORMIO_INSTALLER_URL = (
    "https://raw.githubusercontent.com/platformio/platformio-core-installer/master/get-platformio.py"
)
BLUEPAD32_TEMPLATE_URL = "https://github.com/ricardoquesada/esp-idf-arduino-bluepad32-template.git"
LOCAL_COMPONENTS_DIRECTORY = REPOSITORY_ROOT / "local_components"
# click >= 8.2 bricht PlatformIO/esptool
PLATFORMIO_CLICK_REQUIREMENT = "click==8.1.8"


class SetupError(Exception):
    pass


def _print_step(title: str) -> None:
    console.print()
    console.print(Rule(f"[bold]{title}[/]", style="blue"))


def _platformio_directory() -> Path:
    return Path(os.environ.get("PLATFORMIO_CORE_DIR", Path.home() / ".platformio"))


def _is_python_supported_by_esptool(python_executable: str | Path) -> bool:
    result = subprocess.run(
        [str(python_executable), "-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"],
        capture_output=True,
    )
    return result.returncode == 0


def _python_version(python_executable: str | Path) -> str:
    return subprocess.run(
        [str(python_executable), "--version"], capture_output=True, text=True
    ).stdout.strip()


def _find_compatible_python() -> str | None:
    """Ein Python >= 3.10 für den PlatformIO-Installer finden."""
    candidates: list[str] = []
    # Explizite Auswahl hat höchste Priorität.
    if os.environ.get("PLATFORMIO_INSTALLER_PYTHON"):
        candidates.append(os.environ["PLATFORMIO_INSTALLER_PYTHON"])
    for version in ("3.13", "3.12", "3.11", "3.10"):
        candidates.append(f"python{version}")
    candidates.append("python3")
    for directory in ("/usr/local/bin", "/usr/bin"):
        for version in ("3.13", "3.12", "3.11", "3.10", ""):
            candidates.append(f"{directory}/python{version or '3'}")

    for candidate in candidates:
        executable = candidate if "/" in candidate else shutil.which(candidate)
        if executable and os.access(executable, os.X_OK) and _is_python_supported_by_esptool(executable):
            return executable

    # Fallback: von uv verwaltetes Python (installiert es bei Bedarf)
    uv_executable = find_uv_executable()
    if uv_executable:
        result = subprocess.run([uv_executable, "python", "find", ">=3.10"], capture_output=True, text=True)
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    return None


def configure_platformio_python_environment() -> None:
    _print_step("PlatformIO-Python-Umgebung prüfen")
    platformio_environment_directory = _platformio_directory() / "penv"
    platformio_python = platformio_environment_directory / "bin" / "python"

    system_python = _find_compatible_python()
    if system_python is None:
        raise SetupError(
            "Keine Python-Version ab 3.10 gefunden. Bitte Python 3.10 oder neuer installieren "
            "oder PLATFORMIO_INSTALLER_PYTHON explizit setzen."
        )
    console.print(f"Verwende Python für PlatformIO: {system_python}")
    console.print(f"Python-Version: {_python_version(system_python)}")

    if platformio_python.exists():
        if _is_python_supported_by_esptool(platformio_python):
            console.print(f"PlatformIO verwendet eine kompatible Python-Version: {_python_version(platformio_python)}")
        else:
            console.print(f"[yellow]Warnung: PlatformIO verwendet eine zu alte Python-Version: "
                          f"{_python_version(platformio_python)} – Umgebung wird neu erstellt.[/]")
            shutil.rmtree(platformio_environment_directory)

    if not platformio_python.exists():
        _print_step("PlatformIO-Python-Umgebung mit Python 3.10 oder neuer erstellen")
        with tempfile.TemporaryDirectory() as temporary_directory:
            installer_path = Path(temporary_directory) / "get-platformio.py"
            try:
                with urllib.request.urlopen(PLATFORMIO_INSTALLER_URL) as response:
                    installer_path.write_bytes(response.read())
            except OSError as error:
                raise SetupError(f"PlatformIO-Installer konnte nicht heruntergeladen werden: {error}") from error
            if subprocess.run([system_python, str(installer_path)]).returncode != 0:
                raise SetupError("PlatformIO-Python-Umgebung konnte nicht erstellt werden.")

    if not platformio_python.exists():
        raise SetupError(f"PlatformIO-Python wurde nicht gefunden: {platformio_python}")
    if not _is_python_supported_by_esptool(platformio_python):
        raise SetupError(
            f"PlatformIO verwendet weiterhin eine inkompatible Python-Version: {_python_version(platformio_python)}"
        )

    if subprocess.run([str(platformio_python), "-m", "pip", "--version"], capture_output=True).returncode != 0:
        _print_step("pip in der PlatformIO-Umgebung installieren")
        subprocess.run([str(platformio_python), "-m", "ensurepip", "--upgrade"], check=True)

    _print_step("Kompatible Click-Version für PlatformIO/esptool installieren")
    subprocess.run(
        [str(platformio_python), "-m", "pip", "install", "--disable-pip-version-check",
         "--force-reinstall", PLATFORMIO_CLICK_REQUIREMENT],
        check=True,
    )
    click_version = subprocess.run(
        [str(platformio_python), "-c", 'import importlib.metadata; print(importlib.metadata.version("click"))'],
        capture_output=True, text=True,
    ).stdout.strip()
    console.print(f"PlatformIO-Python: {_python_version(platformio_python)}")
    console.print(f"PlatformIO-Click:  {click_version}")


def install_platformio_project_dependencies() -> None:
    _print_step("PlatformIO-Projektabhängigkeiten installieren")
    platformio_executable = _platformio_directory() / "penv" / "bin" / "pio"
    arduinojson_directory = REPOSITORY_ROOT / ".pio" / "libdeps" / "claw_player_input" / "ArduinoJson" / "src"

    if not platformio_executable.exists():
        raise SetupError(f"PlatformIO wurde nicht gefunden: {platformio_executable}")

    subprocess.run(
        [str(platformio_executable), "pkg", "install",
         "--project-dir", str(REPOSITORY_ROOT), "--environment", "claw_player_input"],
        check=True,
    )
    if not arduinojson_directory.is_dir():
        raise SetupError(
            f"ArduinoJson wurde nicht korrekt installiert: {arduinojson_directory} – "
            "bitte den lib_deps-Eintrag in platformio.ini prüfen."
        )
    console.print(f"ArduinoJson vorhanden: {arduinojson_directory}")


def install_bluepad32_components() -> None:
    _print_step("Bluepad32-Komponenten prüfen")
    LOCAL_COMPONENTS_DIRECTORY.mkdir(exist_ok=True)

    if (LOCAL_COMPONENTS_DIRECTORY / "bluepad32").is_dir():
        console.print(f"Bluepad32-Komponente bereits vorhanden: {LOCAL_COMPONENTS_DIRECTORY / 'bluepad32'}")
        return

    _print_step("Bluepad32-Komponenten herunterladen")
    with tempfile.TemporaryDirectory() as temporary_directory:
        template_directory = Path(temporary_directory) / "bluepad32_template"
        subprocess.run(["git", "clone", "--recursive", BLUEPAD32_TEMPLATE_URL, str(template_directory)], check=True)

        for component_name in ("bluepad32", "bluepad32_arduino", "btstack", "arduino"):
            target_directory = LOCAL_COMPONENTS_DIRECTORY / component_name
            if target_directory.is_dir():
                console.print(f"Komponente bereits vorhanden: {component_name}")
                continue
            source_directory = template_directory / "components" / component_name
            if not source_directory.is_dir():
                raise SetupError(f"Komponente im Template nicht gefunden: {component_name}")
            shutil.copytree(source_directory, target_directory, symlinks=True)
            console.print(f"Komponente hinzugefügt: {component_name}")


def install_esp_idf_console_components() -> None:
    _print_step("ESP-IDF-Console-Komponenten prüfen")
    LOCAL_COMPONENTS_DIRECTORY.mkdir(exist_ok=True)
    esp_idf_directory = Path(os.environ.get("IDF_PATH", Path.home() / ".platformio" / "packages" / "framework-espidf"))
    source_base_directory = esp_idf_directory / "examples" / "system" / "console" / "advanced" / "components"

    for component_name in ("cmd_nvs", "cmd_system", "cmd_wifi"):
        target_directory = LOCAL_COMPONENTS_DIRECTORY / component_name
        if target_directory.is_dir():
            console.print(f"Komponente bereits vorhanden: {component_name}")
            continue
        source_directory = source_base_directory / component_name
        if not source_directory.is_dir():
            console.print(f"[yellow]Warnung: Komponente nicht gefunden: {source_directory}[/]")
            continue
        shutil.copytree(source_directory, target_directory, symlinks=True)
        console.print(f"Komponente hinzugefügt: {component_name}")


def patch_bluepad32_for_platformio() -> None:
    _print_step("Bluepad32 PlatformIO-Kompatibilität prüfen")
    files_to_patch = (
        LOCAL_COMPONENTS_DIRECTORY / "bluepad32" / "platform" / "uni_platform_unijoysticle.c",
        LOCAL_COMPONENTS_DIRECTORY / "bluepad32_arduino" / "arduino_platform.c",
    )
    for file_path in files_to_patch:
        if not file_path.is_file():
            console.print(f"[yellow]Warnung: Bluepad32-Datei nicht gefunden: {file_path}[/]")
            continue
        content = file_path.read_text()
        file_path.write_text(re.sub(r"[ \t]*cmd_system_version\(\);", "    // cmd_system_version();", content))
        console.print(f"Bluepad32 cmd_system_version-Patch angewendet: {file_path}")


def create_local_config() -> None:
    local_config_path = REPOSITORY_ROOT / "config.local.ini"
    local_config_example_path = REPOSITORY_ROOT / "config.local.ini.example"
    if local_config_path.exists():
        _print_step("Lokale Konfiguration bereits vorhanden")
        return
    _print_step("Lokale Konfiguration anlegen")
    shutil.copy(local_config_example_path, local_config_path)
    console.print("config.local.ini angelegt.")
    console.print(f"Bitte Broker-Adresse anpassen falls nötig: {local_config_path}")


def run_development_setup(assume_yes: bool) -> int:
    console.print(Rule("[bold cyan]Lokale Entwicklungsumgebung einrichten[/]", style="cyan"))
    console.print("Python-Abhängigkeiten: über uv bereits installiert (uv sync).")
    if not assume_yes and not Confirm.ask("Entwicklungsumgebung einrichten?", default=False):
        console.print("Abgebrochen.")
        return 0

    try:
        configure_platformio_python_environment()
        install_platformio_project_dependencies()
        install_bluepad32_components()
        install_esp_idf_console_components()
        patch_bluepad32_for_platformio()
        create_local_config()
    except (SetupError, subprocess.CalledProcessError) as error:
        console.print(f"[red]Fehler: {error}[/]")
        return 1

    _print_step("Einrichtung abgeschlossen")
    console.print("Nächste Schritte:")
    console.print("  1. config.local.ini prüfen (mqtt.broker = IP des Servers)")
    console.print("  2. Projekt starten: uv run manage start")
    console.print("\nFür Server-Setup: uv run manage setup server")
    return 0
