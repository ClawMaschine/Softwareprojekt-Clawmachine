from configparser import ConfigParser
from dataclasses import dataclass

from clawmachine_manage.common import CONFIG_INI_PATH, CONFIG_LOCAL_INI_PATH


@dataclass(frozen=True)
class AdminConfiguration:
    http_port: int
    # Leer = Anmeldung gesperrt, siehe [admin] in config.ini
    password: str
    session_lifetime_hours: float


def load_admin_configuration() -> AdminConfiguration:
    """Wird bei jeder Anmeldung neu gelesen: ein geändertes Passwort gilt sofort,
    ohne den Container neu zu starten."""
    config_parser = ConfigParser()
    config_parser.read([CONFIG_INI_PATH, CONFIG_LOCAL_INI_PATH])
    return AdminConfiguration(
        http_port=config_parser.getint("admin", "http_port", fallback=8090),
        password=config_parser.get("admin", "password", fallback="").strip(),
        session_lifetime_hours=config_parser.getfloat("admin", "session_lifetime_hours", fallback=12.0),
    )
