"""Kamera-Emulator auf dem eigenen Rechner: Webcam statt ESP32-CAM (Docker-Container).

Eigenes Compose-Projekt (docker/camera_emulator/docker-compose.yml), unabhängig von
den Server-Services. Die Logik steckt in python_server/emulated_esp/camera.py.
"""

import os
import subprocess
from pathlib import Path

from clawmachine_manage.common import REPOSITORY_ROOT, console, is_docker_available, run_command, stream_command

CAMERA_EMULATOR_COMPOSE_FILE_PATH = REPOSITORY_ROOT / "docker" / "camera_emulator" / "docker-compose.yml"
CAMERA_EMULATOR_SERVICE = "camera-emulator"
VIDEO_DEVICE_VARIABLE = "CLAWMACHINE_CAMERA_EMULATOR_VIDEO_DEVICE"


def camera_emulator_compose_command(*arguments: str) -> list[str]:
    return ["docker", "compose", "-f", str(CAMERA_EMULATOR_COMPOSE_FILE_PATH), *arguments]


def _require_docker() -> bool:
    if not is_docker_available():
        console.print("  [red]✗ docker nicht gefunden[/]")
        return False
    return True


def start(video_device: str, should_follow_logs: bool) -> int:
    if not _require_docker():
        return 1
    if not Path(video_device).exists():
        console.print(f"  [red]✗ {video_device} gibt es nicht — Webcam angeschlossen? (`v4l2-ctl --list-devices`)[/]")
        return 1

    environment = {**os.environ, VIDEO_DEVICE_VARIABLE: video_device}
    if not stream_command(camera_emulator_compose_command("up", "-d", "--build"),
                          f"Kamera-Emulator bauen und starten (Webcam {video_device})", env=environment):
        return 1
    console.print("  [dim]Wird aktiv, sobald der Rechner im WLAN der Maschine ist; "
                  "die echte ESP32-CAM vorher abziehen.[/]")
    if should_follow_logs:
        return follow_logs()
    return 0


def stop() -> int:
    if not _require_docker():
        return 1
    # down statt stop: sonst startet restart: unless-stopped ihn nach einem Neustart
    # von Docker nicht wieder — down entfernt den Container ganz.
    return 0 if stream_command(camera_emulator_compose_command("down"), "Kamera-Emulator stoppen") else 1


def follow_logs() -> int:
    if not _require_docker():
        return 1
    try:
        return subprocess.run(
            camera_emulator_compose_command("logs", "-f", "--tail", "50", CAMERA_EMULATOR_SERVICE)
        ).returncode
    except KeyboardInterrupt:
        return 0


def status() -> int:
    if not _require_docker():
        return 1
    result = run_command(camera_emulator_compose_command("ps", "--all"))
    console.print(result.stdout.strip() or "Kamera-Emulator läuft nicht")
    return 0
