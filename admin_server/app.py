"""Admin-Web-UI: Docker-Services steuern, Projekt aktualisieren, Firmware per OTA,
MQTT-Nachrichten pro Board mitlesen.

Alles, was eine Aktion wirklich tut, steckt in `manage` (clawmachine_manage/) bzw.
`docker compose`. Dieser Server startet nur die passenden Befehle und zeigt deren
Ausgabe an, damit Terminal und Web-UI dasselbe machen.
"""

import sys
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from admin_server.authentication import (
    SESSION_COOKIE_NAME,
    is_correct_password,
    is_password_configured,
    require_session,
    session_store,
)
from admin_server.configuration import load_admin_configuration
from admin_server.jobs import JobAlreadyRunningError, job_runner
from admin_server.mqtt_monitor import mqtt_monitor
from admin_server.system_status import (
    read_git_state,
    read_ota_environments,
    read_service_logs,
    read_service_states,
)
from clawmachine_manage.common import ADMIN_SERVICE, compose_command, compose_service_names

STATIC_DIRECTORY = Path(__file__).parent / "static"
MANAGE_COMMAND = [sys.executable, "-m", "clawmachine_manage"]
MAXIMUM_LOG_TAIL_LINES = 2000



@asynccontextmanager
async def lifespan(_app: FastAPI):
    mqtt_monitor.start()
    yield
    mqtt_monitor.stop()


app = FastAPI(title="Clawmachine Admin", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


# ─── Anmeldung ────────────────────────────────────────────────────────────────

class LoginRequest(BaseModel):
    password: str


@app.get("/")
def index_page():
    return FileResponse(STATIC_DIRECTORY / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/api/session")
def session_state(request: Request):
    return {
        "isAuthenticated": session_store.is_valid(request.cookies.get(SESSION_COOKIE_NAME)),
        "isPasswordConfigured": is_password_configured(),
    }


@app.post("/api/login")
def login(login_request: LoginRequest, response: Response):
    if not is_password_configured():
        raise HTTPException(status_code=403, detail="Kein Admin-Passwort gesetzt ([admin] password in config.local.ini)")
    if not is_correct_password(login_request.password):
        raise HTTPException(status_code=401, detail="Falsches Passwort")

    response.set_cookie(
        SESSION_COOKIE_NAME,
        session_store.create_session(),
        max_age=int(load_admin_configuration().session_lifetime_hours * 3600),
        httponly=True,
        # Strict: andere Seiten (z.B. die Spieler-Seiten) können keine Aktionen auslösen.
        samesite="strict",
    )
    return {"ok": True}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    session_store.end_session(request.cookies.get(SESSION_COOKIE_NAME))
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"ok": True}


# ─── Zustand ──────────────────────────────────────────────────────────────────

@app.get("/api/overview", dependencies=[Depends(require_session)])
def overview():
    return {
        "services": read_service_states(),
        "git": read_git_state(),
        "otaEnvironments": read_ota_environments(),
        "job": job_runner.current_job_snapshot(offset=10**9),  # nur Kopfdaten, keine Zeilen
    }


@app.get("/api/job", dependencies=[Depends(require_session)])
def current_job(offset: int = 0):
    return {"job": job_runner.current_job_snapshot(offset)}


@app.get("/api/logs/{service_name}", dependencies=[Depends(require_session)])
def service_logs(service_name: str, tail: int = 300):
    _require_known_service(service_name)
    tail_line_count = max(1, min(tail, MAXIMUM_LOG_TAIL_LINES))
    return {"service": service_name, "logs": read_service_logs(service_name, tail_line_count)}


@app.get("/api/mqtt/boards", dependencies=[Depends(require_session)])
def mqtt_boards():
    return mqtt_monitor.boards_snapshot()


@app.get("/api/mqtt/messages", dependencies=[Depends(require_session)])
def mqtt_messages(board: str | None = None, after: int = 0):
    """board leer = alle Boards; after = zuletzt gesehene Sequenznummer (nur Neues holen)."""
    return mqtt_monitor.messages_snapshot(board or None, after)


# ─── Aktionen ─────────────────────────────────────────────────────────────────

class ActionRequest(BaseModel):
    service: str | None = None
    environment: str | None = None


def _require_known_service(service_name: str | None) -> str:
    if not service_name or service_name not in compose_service_names():
        raise HTTPException(status_code=400, detail=f"Unbekannter Service: {service_name}")
    return service_name


def _require_other_service(service_name: str | None) -> str:
    service_name = _require_known_service(service_name)
    if service_name == ADMIN_SERVICE:
        # Würde den Container beenden, der den Befehl ausführt. Die Admin-Web-UI
        # wird über "Projekt aktualisieren" neu gebaut (per Hilfscontainer).
        raise HTTPException(status_code=400, detail="Die Admin-Web-UI kann sich nicht selbst steuern")
    return service_name


def _build_action(action: str, action_request: ActionRequest) -> tuple[str, list[str]]:
    """(Titel, Befehl) zu einer Aktion — nur feste Befehle, Parameter werden geprüft."""
    match action:
        case "start-all":
            return "Alle Services bauen und starten", [*MANAGE_COMMAND, "start", "--no-follow"]
        case "stop-all":
            return "Alle Services stoppen", [*MANAGE_COMMAND, "stop"]
        case "update":
            return "Projekt aktualisieren (git pull + neu bauen)", [*MANAGE_COMMAND, "update"]
        case "generate-firmware-config":
            return "firmware_config.h aus config.ini erzeugen", [*MANAGE_COMMAND, "generate", "firmware-config"]
        case "ota":
            environment = action_request.environment
            if environment not in read_ota_environments():
                raise HTTPException(status_code=400, detail=f"Unbekanntes Environment: {environment}")
            return f"OTA-Update: {environment}", [*MANAGE_COMMAND, "ota", environment]
        case "service-start":
            service_name = _require_other_service(action_request.service)
            return f"{service_name} starten", compose_command("up", "-d", "--no-deps", service_name)
        case "service-stop":
            service_name = _require_other_service(action_request.service)
            return f"{service_name} stoppen", compose_command("stop", service_name)
        case "service-restart":
            service_name = _require_other_service(action_request.service)
            return f"{service_name} neu starten", compose_command("restart", service_name)
        case "service-rebuild":
            service_name = _require_other_service(action_request.service)
            return (f"{service_name} neu bauen und starten",
                    compose_command("up", "-d", "--build", "--no-deps", service_name))
    raise HTTPException(status_code=404, detail=f"Unbekannte Aktion: {action}")


@app.post("/api/actions/{action}", dependencies=[Depends(require_session)])
def run_action(action: str, action_request: ActionRequest):
    title, command = _build_action(action, action_request)
    try:
        job = job_runner.start(title, command)
    except JobAlreadyRunningError as error:
        raise HTTPException(status_code=409, detail=f"Es läuft bereits: {error}")
    return {"job": job.to_dict()}


def run():
    uvicorn.run(app, host="0.0.0.0", port=load_admin_configuration().http_port)
