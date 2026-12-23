"""
Clawmachine Hotspot-Einrichtung
Wandelt ein WLAN-Interface in einen Access Point (SSID: praktikum) um.
Idempotent – sicher mehrfach ausführbar.
"""

import re
import shutil
import subprocess
import sys
import time
from configparser import ConfigParser
from pathlib import Path

from rich import box
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.rule import Rule
from rich.table import Table

from clawmachine_manage.common import (
    CONFIG_INI_PATH as _CONFIG_INI,
    CONFIG_LOCAL_INI_PATH as _CONFIG_LOCAL_INI,
    REPOSITORY_ROOT as _REPO_ROOT,
    console,
)

# ─── Konfiguration (aus config.ini / config.local.ini) ───────────────────────


def _load_config() -> ConfigParser:
    cfg = ConfigParser()
    cfg.read([_CONFIG_INI, _CONFIG_LOCAL_INI])
    return cfg


_cfg = _load_config()

SSID = _cfg.get("wifi", "ssid", fallback="praktikum")
WIFI_PASSWORD = _cfg.get("wifi", "password", fallback="")
AP_IP = _cfg.get("hotspot", "ip", fallback="192.168.0.103")
AP_PREFIX = _cfg.getint("hotspot", "prefix", fallback=24)
DHCP_START = _cfg.get("hotspot", "dhcp_start", fallback="192.168.0.100")
DHCP_END = _cfg.get("hotspot", "dhcp_end", fallback="192.168.0.200")
DHCP_LEASE = _cfg.get("hotspot", "dhcp_lease", fallback="12h")
AP_CHANNEL = _cfg.getint("hotspot", "channel", fallback=6)

_CONFIG_SOURCE = (
    f"{_CONFIG_INI.name} + {_CONFIG_LOCAL_INI.name}"
    if _CONFIG_LOCAL_INI.exists()
    else _CONFIG_INI.name
)

HOSTAPD_CONF = Path("/etc/hostapd/hostapd.conf")  # systemd-Unit prüft genau diesen Pfad (ConditionFileNotEmpty)
DNSMASQ_CONF = Path("/etc/dnsmasq.d/clawmachine-hotspot.conf")
NM_UNMANAGED_CONF = Path("/etc/NetworkManager/conf.d/99-clawmachine-unmanaged.conf")
WLAN_IP_SERVICE = Path("/etc/systemd/system/clawmachine-wlan-ip.service")
# Fuehrt `manage setup hotspot -y` bei jedem Boot aus (stellt den Hotspot bei Bedarf wieder her)
HOTSPOT_BOOT_SERVICE = Path("/etc/systemd/system/clawmachine-hotspot-boot.service")
# Docker erst nach IP + Hotspot starten: captive-dns bindet fest an AP_IP und beendet sich sonst
DOCKER_DROPIN = Path("/etc/systemd/system/docker.service.d/clawmachine-after-hotspot.conf")


# ─── System-Hilfsfunktionen ───────────────────────────────────────────────────

def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def _run_required(cmd: list[str], label: str) -> None:
    console.print(f"    [dim]▸[/] {label}")
    result = _run(cmd)
    if result.returncode != 0:
        msg = (result.stderr or result.stdout).strip()
        console.print(f"    [red]✗ Fehlgeschlagen:[/] {msg}")
        sys.exit(1)
    console.print("    [green]✓[/]")


def _is_active(service: str) -> bool:
    return _run(["systemctl", "is-active", "--quiet", service]).returncode == 0


def _is_enabled(service: str) -> bool:
    return _run(["systemctl", "is-enabled", "--quiet", service]).returncode == 0


def _is_wireless(iface: str) -> bool:
    p = Path(f"/sys/class/net/{iface}")
    return (p / "wireless").is_dir() or (p / "phy80211").is_dir()


def _get_wireless_interfaces() -> list[str]:
    result = _run(["iw", "dev"])
    if result.returncode == 0 and result.stdout.strip():
        found = re.findall(r"Interface (\S+)", result.stdout)
        # iw dev sollte nur WLAN-Interfaces zurückgeben, aber sicherheitshalber filtern
        found = [i for i in found if _is_wireless(i)]
        if found:
            return found
    return [p.name for p in Path("/sys/class/net").iterdir() if _is_wireless(p.name)]


def _get_iface_mode(iface: str) -> str:
    result = _run(["iw", "dev", iface, "info"])
    m = re.search(r"\btype (\S+)", result.stdout)
    return m.group(1) if m else "?"


def _get_iface_ip(iface: str) -> str:
    result = _run(["ip", "addr", "show", iface])
    m = re.search(r"inet (\S+)", result.stdout)
    return m.group(1) if m else "–"


def _get_iface_driver(iface: str) -> str:
    driver_link = Path(f"/sys/class/net/{iface}/device/driver")
    if driver_link.exists():
        return driver_link.resolve().name
    return "?"


def _check_state(iface: str) -> dict:
    return {
        "hostapd_active": _is_active("hostapd"),
        "hostapd_enabled": _is_enabled("hostapd"),
        "dnsmasq_active": _is_active("dnsmasq"),
        "dnsmasq_enabled": _is_enabled("dnsmasq"),
        "hostapd_conf": HOSTAPD_CONF.exists(),
        "dnsmasq_conf": DNSMASQ_CONF.exists(),
        "iface_mode": _get_iface_mode(iface),
        "iface_ip": _get_iface_ip(iface),
        "nm_active": _is_active("NetworkManager"),
        "nm_unmanaged": NM_UNMANAGED_CONF.exists(),
    }


def _is_fully_configured(state: dict) -> bool:
    return (
        state["hostapd_active"]
        and state["dnsmasq_active"]
        and state["hostapd_conf"]
        and state["dnsmasq_conf"]
        and state["iface_mode"] == "AP"
        and AP_IP in state["iface_ip"]
    )


def _is_partially_configured(state: dict) -> bool:
    return state["hostapd_conf"] or state["dnsmasq_conf"]


# ─── TUI-Panels ───────────────────────────────────────────────────────────────

def _show_header() -> None:
    console.print()
    console.print(Panel(
        "[bold cyan]Clawmachine[/] – WLAN Hotspot Einrichtung\n"
        "[dim]Konfiguriert ein WLAN-Interface als Access Point für die ESP32-Boards.[/dim]",
        title="[bold]Hotspot Setup[/]",
        border_style="cyan",
    ))


def _show_interface_table(interfaces: list[str], selected: str) -> None:
    t = Table(box=box.ROUNDED, border_style="blue", title="Erkannte WLAN-Interfaces")
    t.add_column("Interface", style="bold")
    t.add_column("Treiber")
    t.add_column("Modus")
    t.add_column("Aktuelle IP")
    t.add_column("", width=15)
    for iface in interfaces:
        t.add_row(
            iface,
            _get_iface_driver(iface),
            _get_iface_mode(iface),
            _get_iface_ip(iface),
            "[green]◀ ausgewählt[/]" if iface == selected else "",
        )
    console.print(t)


def _show_current_state(state: dict, iface: str) -> None:
    def dot(ok: bool, yes: str = "", no: str = "") -> str:
        if ok:
            return f"[green]●[/] {yes}" if yes else "[green]●[/]"
        return f"[red]○[/] {no}" if no else "[red]○[/]"

    lines = [
        f"  {dot(state['hostapd_active'], 'aktiv', 'inaktiv')}  [dim]hostapd[/]",
        f"  {dot(state['dnsmasq_active'], 'aktiv', 'inaktiv')}  [dim]dnsmasq[/]",
        f"  {dot(state['hostapd_conf'], str(HOSTAPD_CONF), 'nicht vorhanden')}  [dim]hostapd.conf[/]",
        f"  {dot(state['dnsmasq_conf'], str(DNSMASQ_CONF), 'nicht vorhanden')}  [dim]dnsmasq.conf[/]",
        f"  {dot(state['iface_mode'] == 'AP', 'AP', state['iface_mode'])}  [dim]{iface} Modus[/]",
        f"  {dot(AP_IP in state['iface_ip'], state['iface_ip'], state['iface_ip'])}  [dim]{iface} IP[/]",
    ]

    full = _is_fully_configured(state)
    partial = _is_partially_configured(state)
    label = (
        "[green]Vollständig konfiguriert[/]" if full
        else "[yellow]Teilweise konfiguriert[/]" if partial
        else "[red]Nicht konfiguriert[/]"
    )
    border = "green" if full else "yellow" if partial else "red"
    console.print(Panel("\n".join(lines), title=f"Aktueller Status – {label}", border_style=border))


def _show_planned_config(iface: str) -> None:
    t = Table(box=box.ROUNDED, border_style="cyan", title="Geplante Hotspot-Konfiguration")
    t.add_column("Parameter", style="bold")
    t.add_column("Wert", style="cyan")
    t.add_row("Interface", iface)
    t.add_row("SSID", SSID)
    t.add_row("Passwort", "[dim](offen – kein Passwort)[/dim]" if not WIFI_PASSWORD else "***")
    t.add_row("IP-Adresse", f"{AP_IP}/{AP_PREFIX}")
    t.add_row("DHCP-Bereich", f"{DHCP_START} – {DHCP_END}")
    t.add_row("DHCP-Laufzeit", DHCP_LEASE)
    t.add_row("WLAN-Kanal", str(AP_CHANNEL))
    t.add_row("Konfiguration laut", _CONFIG_SOURCE)
    console.print(t)


def _show_planned_changes(state: dict, iface: str) -> None:
    rows: list[tuple[str, str]] = []
    if not shutil.which("hostapd"):
        rows.append(("[blue]📦[/]", "hostapd installieren (apt)"))
    if not shutil.which("dnsmasq"):
        rows.append(("[blue]📦[/]", "dnsmasq installieren (apt)"))
    if state["nm_active"] and not state["nm_unmanaged"]:
        rows.append(("[yellow]✏ [/]", f"NetworkManager: {iface} als unverwaltet eintragen"))
    action = "erstellen" if not state["hostapd_conf"] else "aktualisieren"
    rows.append(("[green]➕[/]" if not state["hostapd_conf"] else "[yellow]✏ [/]", f"{HOSTAPD_CONF} {action}"))
    action = "erstellen" if not state["dnsmasq_conf"] else "aktualisieren"
    rows.append(("[green]➕[/]" if not state["dnsmasq_conf"] else "[yellow]✏ [/]", f"{DNSMASQ_CONF} {action}"))
    rows.append(("[green]➕[/]", f"{WLAN_IP_SERVICE} erstellen (statische IP beim Boot)"))
    if not state["hostapd_active"]:
        rows.append(("[cyan]▶ [/]", "hostapd aktivieren + starten"))
    if not state["dnsmasq_active"]:
        rows.append(("[cyan]▶ [/]", "dnsmasq aktivieren + starten"))

    t = Table(box=box.ROUNDED, border_style="yellow", title="Geplante Änderungen")
    t.add_column("", width=3)
    t.add_column("Aktion")
    for icon, desc in rows:
        t.add_row(icon, desc)
    console.print(t)


def _show_final_state(iface: str) -> None:
    console.print()
    console.print(Rule("[bold]Ergebnis[/]", style="green"))
    state = _check_state(iface)

    t = Table(box=box.ROUNDED, border_style="green")
    t.add_column("Komponente", style="bold")
    t.add_column("Status")
    t.add_column("Details", style="dim")

    def s(ok: bool, ok_text: str = "aktiv", nok_text: str = "inaktiv") -> str:
        return f"[green]● {ok_text}[/]" if ok else f"[red]○ {nok_text}[/]"

    t.add_row("hostapd", s(state["hostapd_active"]), str(HOSTAPD_CONF))
    t.add_row("dnsmasq", s(state["dnsmasq_active"]), str(DNSMASQ_CONF))
    mode = state["iface_mode"]
    t.add_row(f"{iface} Modus", s(mode == "AP", "AP", mode), "")
    ip = state["iface_ip"]
    t.add_row(f"{iface} IP", s(AP_IP in ip, ip, ip), "")
    t.add_row("SSID", s(state["hostapd_active"], SSID, "–"), "")
    console.print(t)

    if _is_fully_configured(state):
        console.print(Panel(
            f"[green]✓ Hotspot erfolgreich eingerichtet[/]\n\n"
            f"  SSID:  [bold]{SSID}[/]\n"
            f"  IP:    [bold]{AP_IP}[/]\n"
            f"  DHCP:  {DHCP_START} – {DHCP_END}\n\n"
            "[dim]ESP32-Boards können sich jetzt mit dem WLAN verbinden.[/dim]",
            title="[green]Setup abgeschlossen[/]",
            border_style="green",
        ))
    else:
        console.print(Panel(
            "[yellow]⚠ Hotspot möglicherweise noch nicht vollständig aktiv.[/]\n"
            "Logs prüfen:\n"
            "  [dim]journalctl -u hostapd -u dnsmasq --no-pager -n 30[/dim]",
            border_style="yellow",
        ))


# ─── Konfigurationsschritte ───────────────────────────────────────────────────

def _write_hostapd_conf(iface: str) -> None:
    HOSTAPD_CONF.parent.mkdir(parents=True, exist_ok=True)
    if WIFI_PASSWORD:
        wpa_block = (
            f"wpa=2\n"
            f"wpa_passphrase={WIFI_PASSWORD}\n"
            f"wpa_key_mgmt=WPA-PSK\n"
            f"rsn_pairwise=CCMP\n"
        )
    else:
        wpa_block = ""
    HOSTAPD_CONF.write_text(
        f"interface={iface}\n"
        f"driver=nl80211\n"
        f"ssid={SSID}\n"
        f"hw_mode=g\n"
        f"channel={AP_CHANNEL}\n"
        f"ieee80211n=1\n"
        f"wmm_enabled=0\n"
        f"macaddr_acl=0\n"
        f"auth_algs=1\n"
        f"ignore_broadcast_ssid=0\n"
        + wpa_block
    )


def _write_dnsmasq_conf(iface: str) -> None:
    DNSMASQ_CONF.parent.mkdir(parents=True, exist_ok=True)
    DNSMASQ_CONF.write_text(
        f"interface={iface}\n"
        f"except-interface=lo\n"  # verhindert resolvconf-Fehler "Link lo is loopback device"
        f"bind-interfaces\n"
        f"port=0\n"  # DNS deaktivieren — CaptiveDNS (Docker) übernimmt Port 53
        f"dhcp-range={DHCP_START},{DHCP_END},{DHCP_LEASE}\n"
        f"dhcp-option=option:router,{AP_IP}\n"
        f"dhcp-option=option:dns-server,{AP_IP}\n"
    )


def _write_wlan_ip_service(iface: str) -> None:
    WLAN_IP_SERVICE.write_text(
        "[Unit]\n"
        f"Description=Clawmachine – statische IP für {iface}\n"
        "After=network-pre.target\n"
        "Before=hostapd.service dnsmasq.service\n"
        "Wants=network-pre.target\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart=/sbin/ip addr flush dev {iface}\n"
        f"ExecStart=/sbin/ip addr add {AP_IP}/{AP_PREFIX} dev {iface}\n"
        f"ExecStart=/sbin/ip link set {iface} up\n"
        "RemainAfterExit=yes\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def _write_docker_dropin() -> None:
    DOCKER_DROPIN.parent.mkdir(parents=True, exist_ok=True)
    DOCKER_DROPIN.write_text(
        "[Unit]\n"
        "Wants=clawmachine-wlan-ip.service\n"
        "After=clawmachine-wlan-ip.service hostapd.service clawmachine-hotspot-boot.service\n"
    )


def _write_hotspot_boot_service() -> None:
    # sys.executable ist das Python der Projekt-venv (manage laeuft per uv bzw. sudo-Re-Exec)
    HOTSPOT_BOOT_SERVICE.write_text(
        "[Unit]\n"
        "Description=Clawmachine – Hotspot beim Boot pruefen/einrichten\n"
        # Nach hostapd/dnsmasq, damit der Zustandscheck des Skripts nicht in deren
        # Startphase faellt und den Hotspot bei jedem Boot unnoetig neu aufbaut.
        "After=network-pre.target clawmachine-wlan-ip.service hostapd.service dnsmasq.service\n"
        "Wants=network-pre.target\n"
        "Before=docker.service\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"WorkingDirectory={_REPO_ROOT}\n"
        f"ExecStart={sys.executable} -m clawmachine_manage setup hotspot -y\n"
        "RemainAfterExit=yes\n"
        "TimeoutStartSec=300\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def _ensure_boot_integration() -> None:
    """Boot-Dienst + Docker-Drop-in nachziehen, auch wenn der Hotspot schon laeuft."""
    console.print("  [dim]▸[/] Boot-Integration pruefen (Hotspot-Boot-Dienst, Docker-Reihenfolge)")
    _write_hotspot_boot_service()
    _write_docker_dropin()
    _run_required(["systemctl", "daemon-reload"], "systemd daemon-reload")
    _run_required(["systemctl", "enable", "clawmachine-hotspot-boot.service"], "Aktiviere Hotspot-Boot-Dienst")


def _patch_hostapd_default() -> None:
    default_path = Path("/etc/default/hostapd")
    if not default_path.exists():
        return
    content = default_path.read_text()
    patched = re.sub(r"#?DAEMON_CONF=.*", f'DAEMON_CONF="{HOSTAPD_CONF}"', content)
    if "DAEMON_CONF" not in patched:
        patched += f'\nDAEMON_CONF="{HOSTAPD_CONF}"\n'
    default_path.write_text(patched)


def _configure_nm_unmanaged(iface: str) -> None:
    NM_UNMANAGED_CONF.parent.mkdir(parents=True, exist_ok=True)
    NM_UNMANAGED_CONF.write_text(
        "[keyfile]\n"
        f"unmanaged-devices=interface-name:{iface}\n"
    )


def _apply(iface: str, state: dict) -> None:
    console.print()
    console.print(Rule("[bold]Konfiguration wird angewendet[/]", style="cyan"))
    console.print()

    # Sicherheitscheck: niemals lo oder Nicht-WLAN-Interfaces anfassen
    if not _is_wireless(iface):
        console.print(f"[red]✗ Sicherheitsabbruch: {iface!r} ist kein WLAN-Interface (z.B. lo).[/]")
        sys.exit(1)

    # Pakete installieren
    packages = []
    if not shutil.which("hostapd"):
        packages.append("hostapd")
    if not shutil.which("dnsmasq"):
        packages.append("dnsmasq")
    if packages:
        _run_required(["apt-get", "install", "-y"] + packages, f"Installiere {', '.join(packages)}")

    # Services stoppen (Fehler ignorieren falls noch nicht installiert)
    _run(["systemctl", "stop", "hostapd"])
    _run(["systemctl", "stop", "dnsmasq"])

    # NetworkManager: Interface als unverwaltet markieren
    if state["nm_active"]:
        console.print("    [dim]▸[/] NetworkManager: Interface als unverwaltet eintragen")
        _configure_nm_unmanaged(iface)
        console.print("    [green]✓[/]")
        _run_required(["systemctl", "restart", "NetworkManager"], "NetworkManager neu starten")
        time.sleep(2)

    # Statische IP sofort setzen
    _run(["ip", "addr", "flush", "dev", iface])
    _run_required(["ip", "addr", "add", f"{AP_IP}/{AP_PREFIX}", "dev", iface], f"Setze IP {AP_IP}/{AP_PREFIX} auf {iface}")
    _run_required(["ip", "link", "set", iface, "up"], f"Interface {iface} hochfahren")

    # Konfigurationsdateien schreiben
    console.print(f"    [dim]▸[/] Schreibe {HOSTAPD_CONF}")
    _write_hostapd_conf(iface)
    console.print("    [green]✓[/]")

    console.print(f"    [dim]▸[/] Schreibe {DNSMASQ_CONF}")
    _write_dnsmasq_conf(iface)
    console.print("    [green]✓[/]")

    console.print(f"    [dim]▸[/] Schreibe {WLAN_IP_SERVICE}")
    _write_wlan_ip_service(iface)
    console.print("    [green]✓[/]")

    console.print(f"    [dim]▸[/] Schreibe {HOTSPOT_BOOT_SERVICE}")
    _write_hotspot_boot_service()
    console.print("    [green]✓[/]")

    console.print(f"    [dim]▸[/] Schreibe {DOCKER_DROPIN}")
    _write_docker_dropin()
    console.print("    [green]✓[/]")

    console.print(f"    [dim]▸[/] Passe /etc/default/hostapd an")
    _patch_hostapd_default()
    console.print("    [green]✓[/]")

    # Services aktivieren und starten
    _run(["systemctl", "unmask", "hostapd"])
    _run_required(["systemctl", "daemon-reload"], "systemd daemon-reload")
    _run_required(
        ["systemctl", "enable", "--now", "clawmachine-wlan-ip.service"],
        "Aktiviere clawmachine-wlan-ip (statische IP)",
    )
    _run_required(["systemctl", "enable", "--now", "hostapd"], "Aktiviere + starte hostapd")
    _run_required(["systemctl", "enable", "--now", "dnsmasq"], "Aktiviere + starte dnsmasq")
    # Docker beim Boot starten (Container haben restart: always/unless-stopped, u.a. captive-dns)
    _run(["systemctl", "enable", "docker"])
    # Nur enable (ohne --now): der Boot-Dienst ruft dieses Skript selbst auf
    _run_required(["systemctl", "enable", "clawmachine-hotspot-boot.service"], "Aktiviere Hotspot-Boot-Dienst")


# ─── Hauptprogramm ────────────────────────────────────────────────────────────

def run_hotspot_setup(assume_yes: bool) -> int:
    """Hotspot einrichten (idempotent). Muss als root laufen (siehe common.require_root)."""
    _show_header()

    # 1. Interface-Erkennung
    console.print()
    console.print(Rule("[bold]1 · Interface-Erkennung[/]", style="blue"))
    interfaces = _get_wireless_interfaces()

    if not interfaces:
        console.print("[red]✗ Keine WLAN-Interfaces gefunden. Prüfe Hardware/Treiber.[/]")
        sys.exit(1)

    default_iface = "wlan0" if "wlan0" in interfaces else interfaces[0]
    _show_interface_table(interfaces, default_iface)

    if len(interfaces) > 1 and assume_yes:
        iface = default_iface
        console.print(f"  → [cyan]{iface}[/] wird verwendet [dim](-y: Standard)[/]")
    elif len(interfaces) > 1:
        iface = Prompt.ask("  Interface auswählen", choices=interfaces, default=default_iface)
    else:
        iface = default_iface
        console.print(f"  → [cyan]{iface}[/] wird verwendet (einziges Interface)")

    # 2. Aktueller Zustand
    console.print()
    console.print(Rule("[bold]2 · Aktueller Zustand[/]", style="blue"))
    state = _check_state(iface)
    _show_current_state(state, iface)

    if _is_fully_configured(state):
        console.print()
        if assume_yes:
            console.print("  Hotspot ist bereits aktiv, keine Neukonfiguration [dim](-y: Standard)[/]")
            _ensure_boot_integration()
            _show_final_state(iface)
            return 0
        if not Confirm.ask("  Hotspot ist bereits aktiv. Neu konfigurieren?", default=False):
            _ensure_boot_integration()
            _show_final_state(iface)
            return 0

    # 3. Geplante Konfiguration
    console.print()
    console.print(Rule("[bold]3 · Geplante Konfiguration[/]", style="blue"))
    _show_planned_config(iface)
    console.print()
    _show_planned_changes(state, iface)

    # 4. Bestätigung
    console.print()
    if assume_yes:
        console.print("  Konfiguration anwenden? [dim](-y: ja)[/]")
    elif not Confirm.ask("  Konfiguration anwenden?", default=True):
        console.print("[yellow]Abgebrochen.[/]")
        sys.exit(0)

    # 5. Anwenden
    _apply(iface, state)

    # 6. Ergebnis
    _show_final_state(iface)
    return 0


# ─── Deinstallation ───────────────────────────────────────────────────────────

def _unit_file_exists(unit_name: str) -> bool:
    return bool(_run(["systemctl", "list-unit-files", unit_name, "--no-legend"]).stdout.strip())


def _find_configured_interface() -> str:
    """Interface-Namen aus den Konfigurationsdateien lesen, bevor sie gelöscht werden."""
    if HOSTAPD_CONF.exists():
        match = re.search(r"^interface=(\S+)", HOSTAPD_CONF.read_text(), re.M)
        if match:
            return match.group(1)
    if NM_UNMANAGED_CONF.exists():
        match = re.search(r"^unmanaged-devices=interface-name:(\S+)", NM_UNMANAGED_CONF.read_text(), re.M)
        if match:
            return match.group(1)
    return ""


def run_hotspot_uninstall() -> int:
    """Macht run_hotspot_setup rückgängig: entfernt Access Point (hostapd), DHCP (dnsmasq),
    statische IP und Boot-Dienst und gibt das WLAN-Interface wieder an NetworkManager zurück.
    Idempotent. Pakete werden nicht deinstalliert. Muss als root laufen."""
    wireless_interface = _find_configured_interface()

    # Boot-Dienst zuerst, sonst baut er den Hotspot beim nächsten Start wieder auf
    console.print(Rule("[bold]Hotspot-Dienste stoppen und deaktivieren[/]", style="blue"))
    for service_name in ("clawmachine-hotspot-boot.service", "hostapd.service",
                         "dnsmasq.service", "clawmachine-wlan-ip.service"):
        if _unit_file_exists(service_name):
            _run(["systemctl", "disable", "--now", service_name])
            console.print(f"    {service_name} deaktiviert")

    console.print(Rule("[bold]Konfigurationsdateien entfernen[/]", style="blue"))
    for config_path in (NM_UNMANAGED_CONF, HOTSPOT_BOOT_SERVICE, WLAN_IP_SERVICE,
                        DOCKER_DROPIN, DNSMASQ_CONF, HOSTAPD_CONF):
        if config_path.exists():
            config_path.unlink()
            console.print(f"    {config_path} entfernt")
    try:
        DOCKER_DROPIN.parent.rmdir()
    except OSError:
        pass  # nicht leer oder nicht vorhanden

    hostapd_default_path = Path("/etc/default/hostapd")
    configured_line = f'DAEMON_CONF="{HOSTAPD_CONF}"'
    if hostapd_default_path.exists():
        content = hostapd_default_path.read_text()
        if re.search(rf"^{re.escape(configured_line)}", content, re.M):
            hostapd_default_path.write_text(
                re.sub(rf"^{re.escape(configured_line)}", '#DAEMON_CONF=""', content, flags=re.M)
            )
            console.print(f"    DAEMON_CONF in {hostapd_default_path} zurückgesetzt")

    _run(["systemctl", "daemon-reload"])

    if wireless_interface and _run(["ip", "link", "show", wireless_interface]).returncode == 0:
        console.print(Rule(f"[bold]Statische IP von {wireless_interface} entfernen[/]", style="blue"))
        _run(["ip", "addr", "flush", "dev", wireless_interface])

    if _unit_file_exists("NetworkManager.service"):
        console.print(Rule("[bold]NetworkManager neu starten[/]", style="blue"))
        _run(["systemctl", "restart", "NetworkManager"])
        if wireless_interface:
            time.sleep(2)
            _run(["nmcli", "device", "set", wireless_interface, "managed", "yes"])
        subprocess.run(["nmcli", "device", "status"])

    console.print(Panel(
        "[green]✓ Fertig.[/] Das WLAN kann jetzt wieder normal verbunden werden (ggf. neu starten).\n"
        "[dim]Docker-Container (z.B. captive-dns) laufen ggf. weiter – bei Bedarf: uv run manage stop[/dim]",
        border_style="green",
    ))
    return 0
