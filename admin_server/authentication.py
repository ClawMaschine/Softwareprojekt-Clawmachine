import hmac
import secrets
import threading
import time

from fastapi import HTTPException, Request

from admin_server.configuration import load_admin_configuration

SESSION_COOKIE_NAME = "clawmachine_admin_session"
# Bremst das Durchprobieren von Passwörtern (Spieler hängen im selben Hotspot-WLAN).
FAILED_LOGIN_DELAY_SECONDS = 1.5


class SessionStore:
    """Angemeldete Browser, nur im Speicher: nach einem Neustart des Containers
    muss man sich neu anmelden."""

    def __init__(self):
        self.expiry_by_session_token: dict[str, float] = {}
        self.lock = threading.Lock()

    def create_session(self) -> str:
        session_token = secrets.token_urlsafe(32)
        lifetime_seconds = load_admin_configuration().session_lifetime_hours * 3600
        with self.lock:
            self.expiry_by_session_token[session_token] = time.time() + lifetime_seconds
        return session_token

    def is_valid(self, session_token: str | None) -> bool:
        if not session_token:
            return False
        with self.lock:
            expiry = self.expiry_by_session_token.get(session_token)
            if expiry is None:
                return False
            if expiry < time.time():
                del self.expiry_by_session_token[session_token]
                return False
            return True

    def end_session(self, session_token: str | None):
        with self.lock:
            self.expiry_by_session_token.pop(session_token or "", None)


session_store = SessionStore()


def is_password_configured() -> bool:
    return bool(load_admin_configuration().password)


def is_correct_password(entered_password: str) -> bool:
    configured_password = load_admin_configuration().password
    if not configured_password:
        return False
    # Vergleich in konstanter Zeit, verrät nichts über die Länge des Treffers.
    is_correct = hmac.compare_digest(entered_password.encode(), configured_password.encode())
    if not is_correct:
        time.sleep(FAILED_LOGIN_DELAY_SECONDS)
    return is_correct


def require_session(request: Request):
    """FastAPI-Dependency für alle geschützten Endpunkte."""
    if not session_store.is_valid(request.cookies.get(SESSION_COOKIE_NAME)):
        raise HTTPException(status_code=401, detail="Nicht angemeldet")
