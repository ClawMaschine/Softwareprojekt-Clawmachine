"""Zustand des Systems für die Web-UI: Container, Git-Stand, OTA-fähige Boards."""

import json
import re

from clawmachine_manage.common import (
    ADMIN_SERVICE,
    REPOSITORY_ROOT,
    compose_command,
    compose_service_names,
    run_command,
)

PLATFORMIO_INI_PATH = REPOSITORY_ROOT / "platformio.ini"
ENVIRONMENT_SECTION_PATTERN = re.compile(r"^\[env:([^\]]+)\](.*?)(?=^\[|\Z)", re.MULTILINE | re.DOTALL)
# Wie in clawmachine_manage/ota.py: nur Environments mit eigener Client-ID können per
# OTA aktualisiert werden (sie lauschen auf clawmachine/<client-id>/ota).
CLIENT_ID_FLAG_PATTERN = re.compile(r"-DCLAW_\w+_CLIENT_ID=")


def _parse_compose_ps_output(output: str) -> list[dict]:
    """`docker compose ps --format json` liefert je nach Version eine JSON-Liste
    oder ein JSON-Objekt pro Zeile."""
    output = output.strip()
    if not output:
        return []
    if output.startswith("["):
        return json.loads(output)
    return [json.loads(line) for line in output.splitlines() if line.strip()]


def read_service_states() -> list[dict]:
    """Alle Services aus docker-compose.yml, auch noch nie gestartete."""
    service_names = compose_service_names()
    ps_result = run_command(compose_command("ps", "--all", "--format", "json"))
    containers_by_service = {
        container.get("Service"): container
        for container in _parse_compose_ps_output(ps_result.stdout)
    }

    service_states = []
    for service_name in service_names:
        container = containers_by_service.get(service_name)
        published_ports = sorted({
            publisher["PublishedPort"]
            for publisher in (container or {}).get("Publishers") or []
            if publisher.get("PublishedPort")
        })
        service_states.append({
            "name": service_name,
            "state": container.get("State", "unknown") if container else "not created",
            "status": container.get("Status", "") if container else "",
            "health": container.get("Health", "") if container else "",
            "publishedPorts": published_ports,
            "isAdmin": service_name == ADMIN_SERVICE,
        })
    return service_states


def read_git_state() -> dict:
    def git(*arguments: str) -> str:
        return run_command(["git", *arguments], cwd=REPOSITORY_ROOT).stdout.strip()

    changed_files = [line for line in git("status", "--porcelain", "--untracked-files=no").splitlines() if line]
    return {
        "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "commit": git("log", "-1", "--format=%h %s"),
        "commitAge": git("log", "-1", "--format=%cr"),
        "changedFileCount": len(changed_files),
    }


def read_ota_environments() -> list[str]:
    content = PLATFORMIO_INI_PATH.read_text()
    return [
        match.group(1)
        for match in ENVIRONMENT_SECTION_PATTERN.finditer(content)
        if CLIENT_ID_FLAG_PATTERN.search(match.group(2))
    ]


def read_service_logs(service_name: str, tail_line_count: int) -> str:
    result = run_command(compose_command(
        "logs", "--no-color", "--timestamps", "--tail", str(tail_line_count), service_name
    ))
    return result.stdout + result.stderr
