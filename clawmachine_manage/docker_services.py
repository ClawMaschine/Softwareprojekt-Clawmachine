"""Docker-Services des Projekts: starten, stoppen, Dashboard, Logs."""

import shlex
import signal
import subprocess
import threading
import time
from collections import deque

from rich import box
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

from clawmachine_manage.common import (
    ADMIN_SERVICE,
    COMPOSE_ENVIRONMENT_FILE_PATH,
    COMPOSE_FILE_PATH,
    REPOSITORY_ROOT,
    classify_log_line,
    compose_command,
    compose_service_names,
    console,
    ensure_docker_and_compose_file,
    is_docker_available,
    is_inside_admin_container,
    print_log_line,
    run_command,
    stream_command,
)
from clawmachine_manage.mosquitto import BROKER_CONTAINER_NAME, ensure_mosquitto_password_file

# Bleiben beim Stoppen an: captive-dns (DNS für den Hotspot) und die Admin-Web-UI,
# über die man alles andere wieder starten kann.
ALWAYS_RUNNING_SERVICES = ("captive-dns", ADMIN_SERVICE)
SERVER_SERVICE = "server"
# Image des Admin-Containers (image: in docker-compose.yml), dient auch als
# Hilfscontainer, der den Admin-Container von außen neu erstellt.
ADMIN_IMAGE = "clawmachine-admin"
ADMIN_UPDATER_CONTAINER_NAME = "clawmachine-admin-updater"

_TILE_HISTORY = 200
_TILE_COLUMNS = 2


# ─── Zustand ──────────────────────────────────────────────────────────────────

def _compose_service_states() -> list[dict]:
    """Parst `docker compose ps` zu einer Liste von Dicts."""
    lines = run_command(compose_command("ps")).stdout.strip().splitlines()
    services = []
    for line in lines[1:]:  # Kopfzeile überspringen
        parts = line.split()
        if not parts:
            continue
        status = next(
            (part for part in parts if part.lower().startswith(("up", "exit", "creat", "dead", "remov"))), "?"
        )
        ports = " ".join(part for part in parts if "->" in part or part.startswith("0.0.0.0"))
        services.append({"name": parts[0], "status": status, "ports": ports})
    return services


def _show_state() -> None:
    table = Table(box=box.ROUNDED, border_style="blue", title="Systemzustand")
    table.add_column("Komponente", style="bold")
    table.add_column("Status")
    table.add_column("Details", style="dim")

    is_docker_present = is_docker_available()
    docker_version = run_command(["docker", "--version"]).stdout.strip() if is_docker_present else ""
    table.add_row("Docker", "[green]● vorhanden[/]" if is_docker_present else "[red]○ fehlt[/]", docker_version)

    if is_docker_present and COMPOSE_FILE_PATH.exists():
        services = _compose_service_states()
        for service in services:
            is_running = service["status"].lower().startswith("up")
            table.add_row(
                f"  {service['name']}",
                "[green]● running[/]" if is_running else f"[yellow]○ {service['status']}[/]",
                service["ports"],
            )
        if not services:
            table.add_row("  (keine Container)", "[dim]–[/]", "noch nicht gestartet")

    console.print(table)


# ─── Bauen + Starten ──────────────────────────────────────────────────────────

def _services_to_build_and_start() -> list[str]:
    """Alle Services — im Admin-Container ohne ihn selbst: `up` würde ihn bei
    geänderter Konfiguration neu erstellen und damit den laufenden Befehl beenden."""
    if not is_inside_admin_container():
        return []  # leer = alle
    return [name for name in compose_service_names() if name != ADMIN_SERVICE]


def _build_and_start_services() -> bool:
    service_names = _services_to_build_and_start()
    # Gebaut wird immer: sind Base-Images und Layer lokal vorhanden, klappt das auch
    # ohne Internet. Scheitert der Build (z.B. offline bei geändertem Code), werden die
    # zuletzt gebauten Images weiterverwendet.
    should_use_existing_images = False
    if not stream_command(compose_command("build", *service_names), "Images bauen"):
        console.print("  [yellow]⚠ Build fehlgeschlagen (offline?) – es werden die zuletzt "
                      "gebauten Images verwendet[/]")
        should_use_existing_images = True

    # --no-build: fehlendes Image ist dann ein Fehler, kein Neubau
    up_command = compose_command("up", "-d", *service_names)
    if should_use_existing_images:
        up_command.append("--no-build")
    return stream_command(up_command, "Services starten")


def _prepare_start() -> bool:
    if not ensure_docker_and_compose_file():
        return False
    # Ohne Passwortdatei startet der Broker-Container nicht (Restart-Schleife).
    if not ensure_mosquitto_password_file():
        console.print("  [red]✗ Ohne Mosquitto-Passwortdatei startet der Broker nicht – Abbruch[/]")
        return False
    return True


def _follow_logs_until_interrupted(service_name: str, tail_lines: int = 50) -> None:
    process = subprocess.Popen(
        compose_command("logs", "-f", "--tail", str(tail_lines), service_name),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        for line in process.stdout:
            print_log_line(line)
        process.wait()
    except KeyboardInterrupt:
        console.print("\n  [yellow]Log-Anzeige beendet (Container laufen weiter) …[/]")
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


def start(should_follow_logs: bool = True) -> int:
    """Baut und startet alle Services, zeigt danach die Server-Logs."""
    console.print()
    console.print(Panel(
        "[bold cyan]Clawmachine[/] – Projekt starten\n"
        "[dim]Baut und startet alle Docker-Services (MQTT-Broker, CaptiveDNS, Frontend, Server).[/dim]",
        title="[bold]Start[/]",
        border_style="cyan",
    ))

    console.print()
    console.print(Rule("[bold]1 · Systemzustand[/]", style="blue"))
    if not _prepare_start():
        return 1
    _show_state()

    console.print()
    console.print(Rule("[bold]2 · Docker Services (Build + Start)[/]", style="blue"))
    if not _build_and_start_services():
        console.print("[red]✗ Docker Services konnten nicht gestartet werden.[/]")
        return 1
    for service in _compose_service_states():
        icon = "[green]●[/]" if service["status"].lower().startswith("up") else "[yellow]○[/]"
        console.print(f"  {icon} [bold]{service['name']}[/]  [dim]{service['ports']}[/dim]")

    if not should_follow_logs:
        console.print()
        console.print(Panel("[green]✓ Alle Services gestartet[/]", border_style="green"))
        return 0

    console.print()
    console.print(Rule("[bold]3 · Python-Server (Container-Logs)[/]", style="blue"))
    console.print("  [dim](Strg+C beendet nur die Log-Anzeige – Container laufen weiter,"
                  " zum Stoppen: uv run manage stop)[/dim]\n")
    _follow_logs_until_interrupted(SERVER_SERVICE)

    console.print()
    console.print(Panel(
        "[green]✓ Log-Anzeige beendet[/]\n\n"
        "[dim]Alle Container laufen weiter im Hintergrund.\n"
        "Stoppen:  uv run manage stop[/dim]",
        border_style="green",
    ))
    return 0


# ─── Stoppen ──────────────────────────────────────────────────────────────────

def stop() -> int:
    """Stoppt alle Services außer captive-dns und der Admin-Web-UI."""
    console.print()
    console.print(Panel(
        "[bold cyan]Clawmachine[/] – Projekt stoppen\n"
        "[dim]Stoppt alle Docker-Services (MQTT-Broker, Frontend, Server); captive-dns und "
        "die Admin-Web-UI bleiben an.[/dim]",
        title="[bold]Stop[/]",
        border_style="cyan",
    ))
    if not ensure_docker_and_compose_file():
        return 1

    console.print()
    console.print(Rule("[bold]Docker Services stoppen[/]", style="blue"))
    services_to_stop = [name for name in compose_service_names() if name not in ALWAYS_RUNNING_SERVICES]
    if not stream_command(
        compose_command("rm", "--stop", "--force", *services_to_stop),
        "Services stoppen (captive-dns und Admin-Web-UI bleiben an)",
    ):
        return 1

    console.print()
    console.print(Panel("[green]✓ Clawmachine gestoppt[/]", border_style="green"))
    return 0


# ─── Aktualisieren ────────────────────────────────────────────────────────────

def _recreate_admin_service() -> bool:
    """Baut und startet den Admin-Container neu.

    Im Admin-Container selbst geht das nicht direkt: docker compose würde den eigenen
    Container stoppen und damit sich selbst mitten im Neuerstellen beenden. Dann
    übernimmt ein kurzlebiger Hilfscontainer (gleiches Image), der unabhängig weiterläuft.
    """
    if not is_inside_admin_container():
        return stream_command(
            compose_command("up", "-d", "--build", "--no-deps", ADMIN_SERVICE),
            "Admin-Web-UI neu bauen und starten",
        )

    run_command(["docker", "rm", "--force", ADMIN_UPDATER_CONTAINER_NAME])
    updater_command = [
        "docker", "run", "--detach", "--rm",
        "--name", ADMIN_UPDATER_CONTAINER_NAME,
        "--volume", "/var/run/docker.sock:/var/run/docker.sock",
        "--volume", f"{REPOSITORY_ROOT}:{REPOSITORY_ROOT}",
        "--workdir", str(REPOSITORY_ROOT),
        # Als root: braucht nur den Docker-Socket, schreibt nichts ins Repo.
        "--user", "root",
        "--env", "CLAWMACHINE_INSIDE_ADMIN_CONTAINER=0",
        ADMIN_IMAGE,
        # Kurz warten, damit die Web-UI das Ende des laufenden Befehls noch anzeigen kann.
        "sh", "-c",
        f"sleep 3 && docker compose --env-file {shlex.quote(str(COMPOSE_ENVIRONMENT_FILE_PATH))} "
        f"{shlex.join(compose_command()[2:])} up -d --build --no-deps {ADMIN_SERVICE}",
    ]
    if not stream_command(updater_command, "Hilfscontainer zum Neustart der Admin-Web-UI starten"):
        return False
    console.print("  [cyan]Die Admin-Web-UI wird in wenigen Sekunden neu gebaut und gestartet "
                  "und ist währenddessen kurz nicht erreichbar.[/]")
    return True


def update() -> int:
    """git pull, danach alle Services neu bauen und starten, zuletzt die Admin-Web-UI."""
    console.print()
    console.print(Panel(
        "[bold cyan]Clawmachine[/] – Projekt aktualisieren\n"
        "[dim]git pull (nur Fast-Forward), danach alle Docker-Services neu bauen und starten.[/dim]",
        title="[bold]Update[/]",
        border_style="cyan",
    ))
    if not _prepare_start():
        return 1

    console.print()
    console.print(Rule("[bold]1 · Code holen (git pull)[/]", style="blue"))
    git_status = run_command(["git", "status", "--porcelain", "--untracked-files=no"], cwd=REPOSITORY_ROOT)
    if git_status.stdout.strip():
        console.print("  [yellow]⚠ Lokale, nicht committete Änderungen im Repo — git pull übernimmt "
                      "sie, solange sie nicht mit dem Update kollidieren:[/]")
        for line in git_status.stdout.splitlines():
            console.print(f"    {line}", highlight=False)
    if not stream_command(["git", "pull", "--ff-only"], "git pull --ff-only", cwd=REPOSITORY_ROOT):
        console.print("  [red]✗ git pull fehlgeschlagen — Services bleiben unverändert.[/]")
        return 1

    console.print()
    console.print(Rule("[bold]2 · Docker Services (Build + Start)[/]", style="blue"))
    if not _build_and_start_services():
        console.print("[red]✗ Docker Services konnten nicht gestartet werden.[/]")
        return 1

    console.print()
    console.print(Rule("[bold]3 · Admin-Web-UI[/]", style="blue"))
    if not _recreate_admin_service():
        return 1

    console.print()
    console.print(Panel("[green]✓ Projekt aktualisiert[/]", border_style="green"))
    return 0


# ─── Dashboard ────────────────────────────────────────────────────────────────

class LogTile:
    """Folgt den Logs eines Services in einem Hintergrund-Thread."""

    def __init__(self, service_name: str):
        self.service_name = service_name
        self.lines: deque[str] = deque(maxlen=_TILE_HISTORY)
        self._process: subprocess.Popen | None = None

    def start(self) -> None:
        self._process = subprocess.Popen(
            compose_command("logs", "-f", "--tail", "30", self.service_name),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        threading.Thread(target=self._read_lines, daemon=True).start()

    def _read_lines(self) -> None:
        for line in self._process.stdout:
            self.lines.append(line.rstrip())

    def stop(self) -> None:
        if self._process is not None:
            self._process.terminate()

    def render(self, height: int) -> Panel:
        text = Text()
        for line in list(self.lines)[-max(height, 1):]:
            _, style = classify_log_line(line)
            text.append(line + "\n", style="" if style == "dim" else style)
        return Panel(text, title=f"[bold]{self.service_name}[/]", border_style="blue")


def _build_tile_layout(service_names: list[str]) -> Layout:
    layout = Layout()
    rows = [service_names[index:index + _TILE_COLUMNS] for index in range(0, len(service_names), _TILE_COLUMNS)]
    row_layouts = []
    for row in rows:
        row_layout = Layout()
        row_layout.split_row(*[Layout(name=name) for name in row])
        row_layouts.append(row_layout)
    layout.split_column(*row_layouts)
    return layout


def dashboard() -> int:
    """Startet alle Services und zeigt jeden Container in einem eigenen Log-Tile."""
    console.print()
    console.print(Panel(
        "[bold cyan]Clawmachine[/] – Projekt-Dashboard\n"
        "[dim]Baut + startet alle Docker-Services und zeigt jeden Container in einem eigenen Tile.\n"
        "Strg+C stoppt alle Container wieder.[/dim]",
        title="[bold]Dashboard[/]",
        border_style="cyan",
    ))
    if not _prepare_start() or not _build_and_start_services():
        return 1

    service_names = compose_service_names()
    if not service_names:
        console.print("  [red]✗ Keine Services in der docker-compose.yml gefunden[/]")
        return 1

    tiles = {name: LogTile(name) for name in service_names}
    for tile in tiles.values():
        tile.start()

    layout = _build_tile_layout(service_names)
    console.print("\n  [dim]Dashboard startet … (Strg+C stoppt alle Container)[/dim]")
    time.sleep(1)

    try:
        with Live(layout, console=console, refresh_per_second=4, screen=True):
            while True:
                for name, tile in tiles.items():
                    tile_height = layout[name].size or 20
                    layout[name].update(tile.render(tile_height - 2))
                time.sleep(0.25)
    except KeyboardInterrupt:
        pass
    finally:
        # Weiteres Strg+C (oder ein zweites SIGINT an die Prozessgruppe) darf das
        # Herunterfahren nicht mittendrin abbrechen — sonst bleiben Container halb gestoppt.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        for tile in tiles.values():
            tile.stop()
        console.print("\n  [yellow]Stoppe alle Container …[/]")
        subprocess.run(compose_command("down"), start_new_session=True)
        console.print("  [green]✓ Alle Container gestoppt[/]")
    return 0


# ─── Logs ─────────────────────────────────────────────────────────────────────

def follow_logs(service_name: str) -> int:
    """`docker compose logs -f <service>` (Strg+C beendet)."""
    try:
        return subprocess.run(compose_command("logs", "-f", service_name)).returncode
    except KeyboardInterrupt:
        return 0


def follow_mqtt_messages(topic: str) -> int:
    """Schneidet alle MQTT-Nachrichten im Broker-Container mit."""
    from python_server.configuration_loader import load_mqtt_configuration

    mqtt_configuration = load_mqtt_configuration()
    command = ["docker", "exec", "-i", BROKER_CONTAINER_NAME,
               "mosquitto_sub", "-h", "localhost", "-p", "1883", "-t", topic, "-v"]
    # Broker erlaubt keine anonymen Clients (allow_anonymous false)
    if mqtt_configuration.username:
        command += ["-u", mqtt_configuration.username, "-P", mqtt_configuration.password or ""]
    try:
        return subprocess.run(command).returncode
    except KeyboardInterrupt:
        return 0
