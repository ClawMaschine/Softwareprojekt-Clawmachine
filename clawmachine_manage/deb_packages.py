"""Offline-Installation: .deb-Pakete aus data/deb_files/ installieren (Raspberry Pi)."""

import subprocess

from clawmachine_manage.common import REPOSITORY_ROOT, console

DEB_FILES_DIRECTORY = REPOSITORY_ROOT / "data" / "deb_files"


def install_deb_packages() -> int:
    """Muss als root laufen (siehe common.require_root)."""
    deb_package_paths = sorted(path for path in DEB_FILES_DIRECTORY.glob("*.deb") if path.is_file())
    if not deb_package_paths:
        console.print(f"[red]Keine .deb-Dateien gefunden in: {DEB_FILES_DIRECTORY}[/]")
        return 1

    console.print(f"Installiere {len(deb_package_paths)} Paket(e) aus {DEB_FILES_DIRECTORY}")
    if subprocess.run(["apt-get", "update"]).returncode != 0:
        return 1
    result = subprocess.run(["apt-get", "install", "-y", *map(str, deb_package_paths)])
    if result.returncode == 0:
        console.print("Installation abgeschlossen.")
    return result.returncode
