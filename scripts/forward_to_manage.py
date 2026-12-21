#!/usr/bin/env python3
"""
Leitet die alten Skriptpfade unter scripts/ an `uv run manage …` weiter.

Verwendung (von den Wrappern):
    python3 scripts/forward_to_manage.py <manage-befehl> [argumente …]

Nur Standardbibliothek: läuft mit jedem python3, auch bevor die venv existiert.
"""

import os
import pwd
import shutil
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
VENV_PYTHON = REPOSITORY_ROOT / ".venv" / "bin" / "python"


def find_uv_executable() -> str | None:
    found = shutil.which("uv")
    if found:
        return found
    # Unter sudo fehlt ~/.local/bin des aufrufenden Benutzers im PATH
    user_name = os.environ.get("SUDO_USER") or os.environ.get("USER")
    if user_name and user_name != "root":
        home_directory = Path(pwd.getpwnam(user_name).pw_dir)
        for candidate in (home_directory / ".local" / "bin" / "uv", home_directory / ".cargo" / "bin" / "uv"):
            if candidate.exists():
                return str(candidate)
    return None


def forward_to_manage(manage_arguments: list[str]) -> None:
    print(f"Hinweis: veralteter Aufruf – künftig: uv run manage {' '.join(manage_arguments)}", file=sys.stderr)
    os.chdir(REPOSITORY_ROOT)

    if os.geteuid() == 0:
        # Als root kein `uv run`: das würde .venv-Dateien root gehören lassen.
        # Die venv direkt nutzen — manage braucht für Root-Befehle eh root.
        if not VENV_PYTHON.exists():
            sys.exit("Keine .venv gefunden. Zuerst als normaler Benutzer ausführen: uv sync")
        os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), "-m", "clawmachine_manage", *manage_arguments])

    uv_executable = find_uv_executable()
    if uv_executable is None:
        sys.exit(
            "uv nicht gefunden. Installieren mit:\n"
            "  curl -LsSf https://astral.sh/uv/install.sh | sh\n"
            "oder für die Erstinstallation: scripts/setup/setup_server.sh bzw. scripts/setup/init_project.sh"
        )
    os.execv(uv_executable, [uv_executable, "run", "--project", str(REPOSITORY_ROOT), "manage", *manage_arguments])


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(f"Verwendung: {sys.argv[0]} <manage-befehl> [argumente …]")
    forward_to_manage(sys.argv[1:])
