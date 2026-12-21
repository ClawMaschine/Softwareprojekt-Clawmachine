"""
Clawmachine – Server-Setup TUI
Installiert Docker, uv + Python-Abhängigkeiten und richtet den WLAN-Hotspot ein.
Idempotent – sicher mehrfach ausführbar. Muss als root laufen (siehe common.require_root).
"""

import shutil
import subprocess
import sys
from pathlib import Path

from rich import box
from rich.panel import Panel
from rich.prompt import Confirm
from rich.rule import Rule
from rich.table import Table

from clawmachine_manage.common import (
    REPOSITORY_ROOT as _REPO_ROOT,
    as_invoking_user,
    console,
    find_uv_executable,
    invoking_user_name,
    run_command as _run,
    stream_command as _stream,
)
from clawmachine_manage.hotspot import run_hotspot_setup
from clawmachine_manage.mosquitto import ensure_mosquitto_password_file, mosquitto_password_file_exists

_VENV = _REPO_ROOT / ".venv"
_UV_INSTALLER_URL = "https://astral.sh/uv/install.sh"


def _bash(script: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True)


# ─── Zustandsabfragen ─────────────────────────────────────────────────────────

def _docker_version() -> str:
    return _run(["docker", "--version"]).stdout.strip()


def _check_state() -> dict:
    docker_ok = bool(shutil.which("docker"))
    return {
        "docker":            docker_ok,
        "docker_compose":    _run(["docker", "compose", "version"]).returncode == 0 if docker_ok else False,
        "docker_version":    _docker_version() if docker_ok else "",
        "uv":                find_uv_executable() is not None,
        "venv":              (_VENV / "bin" / "python").exists(),
        "mosquitto_clients": bool(shutil.which("mosquitto_pub")),
    }


# ─── TUI-Panels ───────────────────────────────────────────────────────────────

def _show_header() -> None:
    console.print()
    console.print(Panel(
        "[bold cyan]Clawmachine[/] – Server Setup\n"
        "[dim]Installiert Docker, uv + Python-Abhängigkeiten und richtet den WLAN-Hotspot ein.[/dim]",
        title="[bold]Server Setup[/]",
        border_style="cyan",
    ))


def _show_state(state: dict) -> None:
    def dot(ok: bool, ok_t: str = "vorhanden", no_t: str = "fehlt") -> str:
        return f"[green]● {ok_t}[/]" if ok else f"[red]○ {no_t}[/]"

    t = Table(box=box.ROUNDED, border_style="blue", title="Aktueller Systemzustand")
    t.add_column("Komponente", style="bold")
    t.add_column("Status")
    t.add_column("Details", style="dim")
    t.add_row("docker",           dot(state["docker"]),            state["docker_version"])
    t.add_row("docker compose",   dot(state["docker_compose"]),    "")
    t.add_row("uv",               dot(state["uv"]),                find_uv_executable() or "")
    t.add_row(".venv",            dot(state["venv"]),              str(_VENV) if state["venv"] else "")
    t.add_row("mosquitto-clients",dot(state["mosquitto_clients"]), "")
    console.print(t)


def _show_planned(state: dict) -> None:
    rows: list[tuple[str, str]] = []
    if not state["docker"]:
        rows.append(("[blue]📦[/]", "Docker + Docker Compose installieren (offizielle apt-Quelle)"))
    else:
        rows.append(("[green]✓ [/]", f"Docker bereits installiert ({state['docker_version']})"))
    if not state["mosquitto_clients"]:
        rows.append(("[blue]📦[/]", "mosquitto-clients installieren"))
    if not state["uv"]:
        rows.append(("[blue]📦[/]", "uv installieren (astral.sh)"))
    if not state["venv"]:
        rows.append(("[green]➕[/]", ".venv erstellen + Python-Abhängigkeiten installieren (uv sync)"))
    else:
        rows.append(("[yellow]✏ [/]", "Python-Abhängigkeiten aktualisieren (uv sync)"))
    rows.append(("[cyan]▶ [/]", "WLAN-Hotspot einrichten (manage setup hotspot)"))
    if not mosquitto_password_file_exists():
        rows.append(("[green]➕[/]", "Mosquitto-Passwortdatei erzeugen (aus config.ini)"))

    t = Table(box=box.ROUNDED, border_style="yellow", title="Geplante Schritte")
    t.add_column("", width=3)
    t.add_column("Schritt")
    for icon, desc in rows:
        t.add_row(icon, desc)
    console.print(t)


# ─── Installationsschritte ────────────────────────────────────────────────────

def _install_docker() -> None:
    console.print()
    console.print(Rule("[bold]Docker Installation[/]", style="blue"))

    _stream(["apt-get", "install", "-y", "ca-certificates", "curl"], "ca-certificates + curl")
    _stream(["install", "-m", "0755", "-d", "/etc/apt/keyrings"], "Erstelle /etc/apt/keyrings")

    console.print("\n  [bold dim]▸ Docker GPG-Key herunterladen[/]")
    r = subprocess.run(
        ["curl", "-fsSL", "https://download.docker.com/linux/ubuntu/gpg",
         "-o", "/etc/apt/keyrings/docker.asc"],
        capture_output=True,
    )
    subprocess.run(["chmod", "a+r", "/etc/apt/keyrings/docker.asc"])
    console.print("  [green]✓ GPG-Key[/]" if r.returncode == 0 else "  [red]✗ GPG-Key Download fehlgeschlagen[/]")

    console.print("\n  [bold dim]▸ Docker apt-Quelle einrichten[/]")
    codename = _bash(". /etc/os-release && echo ${UBUNTU_CODENAME:-$VERSION_CODENAME}").stdout.strip()
    arch     = _bash("dpkg --print-architecture").stdout.strip()
    Path("/etc/apt/sources.list.d/docker.sources").write_text(
        f"Types: deb\n"
        f"URIs: https://download.docker.com/linux/ubuntu\n"
        f"Suites: {codename}\n"
        f"Components: stable\n"
        f"Architectures: {arch}\n"
        f"Signed-By: /etc/apt/keyrings/docker.asc\n"
    )
    console.print("  [green]✓ apt-Quelle[/]")

    _stream(["apt-get", "update"], "apt-get update")
    _stream(
        ["apt-get", "install", "-y",
         "docker-ce", "docker-ce-cli", "containerd.io",
         "docker-buildx-plugin", "docker-compose-plugin"],
        "Docker CE + Compose installieren",
    )


def _add_to_docker_group() -> None:
    user = invoking_user_name()
    if not user:
        console.print("\n  [yellow]⚠ Kein Benutzer erkannt – docker-Gruppe manuell hinzufügen.[/]")
        return
    result = subprocess.run(["usermod", "-aG", "docker", user], capture_output=True)
    if result.returncode == 0:
        console.print(f"\n  [green]✓ {user} zur docker-Gruppe hinzugefügt[/]")
        console.print(f"  [yellow]⚠ Neu anmelden, damit die Gruppe aktiv wird.[/]")
    else:
        console.print(f"\n  [yellow]⚠ usermod fehlgeschlagen (Gruppe ggf. schon gesetzt)[/]")


def _install_uv() -> None:
    """uv für den aufrufenden Benutzer installieren (landet in ~/.local/bin)."""
    _stream(
        as_invoking_user(["sh", "-c", f"curl -LsSf {_UV_INSTALLER_URL} | sh"]),
        "uv installieren",
    )


def _install_python_deps() -> None:
    console.print()
    console.print(Rule("[bold]Python-Abhängigkeiten (uv sync)[/]", style="blue"))
    uv_executable = find_uv_executable()
    if uv_executable is None:
        console.print("  [red]✗ uv nicht gefunden – Python-Abhängigkeiten übersprungen[/]")
        return
    # Als aufrufender Benutzer, sonst gehört .venv danach root
    _stream(as_invoking_user([uv_executable, "sync"]), "uv sync", cwd=_REPO_ROOT)


def _setup_mosquitto_password() -> None:
    ensure_mosquitto_password_file()


# ─── Hauptprogramm ────────────────────────────────────────────────────────────

def run_server_setup(assume_yes: bool) -> int:
    """Server einrichten (idempotent). Muss als root laufen (siehe common.require_root)."""
    _show_header()

    # 1. Zustand
    console.print()
    console.print(Rule("[bold]1 · Systemzustand[/]", style="blue"))
    state = _check_state()
    _show_state(state)

    # 2. Plan
    console.print()
    console.print(Rule("[bold]2 · Geplante Schritte[/]", style="blue"))
    _show_planned(state)

    # 3. Bestätigung
    console.print()
    if assume_yes:
        console.print("  Setup ausführen? [dim](-y: ja)[/]")
    elif not Confirm.ask("  Setup ausführen?", default=True):
        console.print("[yellow]Abgebrochen.[/]")
        sys.exit(0)

    # 4. Pakete aktualisieren
    console.print()
    console.print(Rule("[bold]3 · Pakete aktualisieren[/]", style="cyan"))
    _stream(["apt-get", "update"], "apt-get update")
    _stream(["apt-get", "upgrade", "-y"], "apt-get upgrade")

    # 5. Docker
    console.print()
    console.print(Rule("[bold]4 · Docker[/]", style="cyan"))
    if not state["docker"]:
        _install_docker()
    else:
        console.print(f"\n  [green]✓ Docker bereits installiert – {state['docker_version']}[/]")

    _add_to_docker_group()

    # 6. System-Pakete
    console.print()
    console.print(Rule("[bold]5 · System-Pakete[/]", style="cyan"))
    pkgs = ["curl", "mosquitto-clients"]
    _stream(["apt-get", "install", "-y"] + pkgs, f"Installiere {', '.join(pkgs)}")
    if not state["uv"]:
        _install_uv()

    # 7. Python-Abhängigkeiten
    _install_python_deps()

    # 8. Hotspot
    console.print()
    console.print(Rule("[bold]6 · WLAN-Hotspot[/]", style="cyan"))
    run_hotspot_setup(assume_yes)

    # 9. Mosquitto-Zugangsdaten
    console.print()
    console.print(Rule("[bold]7 · Mosquitto-Zugangsdaten[/]", style="cyan"))
    _setup_mosquitto_password()

    # Ergebnis
    console.print()
    console.print(Rule("[bold]Ergebnis[/]", style="green"))
    _show_state(_check_state())
    console.print(Panel(
        "[green]✓ Setup abgeschlossen[/]\n\n"
        "Nächste Schritte:\n"
        "  [dim]1. Neu anmelden (docker-Gruppe wirksam)\n"
        "  2. Projekt starten:  uv run manage start[/dim]",
        border_style="green",
    ))
    return 0
