"""Internetzugang für Geräte im Hotspot ein-/ausschalten (`uv run manage internet …`).

Hat der Server-Rechner selbst Internet (z.B. per LAN-Kabel), wird der Verkehr aus dem
Hotspot dorthin weitergeleitet (NAT) und captive-dns umgestellt:

  aus (Standard)  captive-dns beantwortet JEDE Domain mit der Hotspot-IP → jedes Gerät
                  landet auf der second_page, es gibt kein Internet.
  an              captive-dns fragt echte DNS-Server; nur die Verbindungstests der
                  Nintendo Switch bleiben auf der Hotspot-IP, damit die Switch weiter die
                  Anmeldeseite (second_page) zeigt. Alle anderen Geräte haben Internet.

Der Zustand "an" ist die Datei INTERNET_DNS_CONFIG. captive-dns hängt /etc/clawmachine ein
und wählt beim Start anhand dieser Datei seinen Modus (docker/captive-dns/entrypoint.sh).
Die NAT-Regeln gehen bei einem Neustart verloren; der Boot-Dienst BOOT_SERVICE_NAME setzt
sie mit `manage internet apply` neu.

Alle Befehle brauchen root (cli.py ruft vorher require_root()).
"""

import ipaddress
import re
import shlex
import shutil
import sys
from configparser import ConfigParser
from pathlib import Path

from clawmachine_manage.common import (
    CONFIG_INI_PATH,
    CONFIG_LOCAL_INI_PATH,
    compose_command,
    console,
    run_command,
)

HOST_CONFIG_DIRECTORY = Path("/etc/clawmachine")
# Existiert diese Datei, startet captive-dns im Internet-Modus und nimmt die
# server=-Zeilen daraus als Upstream-DNS.
INTERNET_DNS_CONFIG = HOST_CONFIG_DIRECTORY / "captive-dns-internet.conf"
SYSCTL_CONFIG = Path("/etc/sysctl.d/90-clawmachine-hotspot-internet.conf")
BOOT_SERVICE_NAME = "clawmachine-hotspot-internet.service"
BOOT_SERVICE_PATH = Path("/etc/systemd/system") / BOOT_SERVICE_NAME

CAPTIVE_DNS_SERVICE = "captive-dns"
# Markiert alle eigenen iptables-Regeln, damit "disable" genau diese wieder findet.
RULE_COMMENT = "clawmachine-hotspot-internet"
FALLBACK_DNS_SERVERS = ["1.1.1.1", "9.9.9.9"]
REQUIRED_PROGRAMS = ("ip", "iptables", "sysctl")


class HotspotInternetError(Exception):
    """Abbruch mit verständlicher Meldung (z.B. kein Internet am Server)."""


# ─── Konfiguration und Erkennung ──────────────────────────────────────────────

def load_hotspot_network() -> ipaddress.IPv4Interface:
    config = ConfigParser()
    config.read([CONFIG_INI_PATH, CONFIG_LOCAL_INI_PATH])
    hotspot_ip = config.get("hotspot", "ip", fallback="192.168.0.103").strip()
    hotspot_prefix = config.getint("hotspot", "prefix", fallback=24)
    return ipaddress.IPv4Interface(f"{hotspot_ip}/{hotspot_prefix}")


def run_required(command: list[str]) -> str:
    result = run_command(command)
    if result.returncode != 0:
        raise HotspotInternetError(f"{' '.join(command)} fehlgeschlagen: {result.stderr.strip()}")
    return result.stdout


def find_missing_programs() -> list[str]:
    return [name for name in REQUIRED_PROGRAMS if not shutil.which(name)]


def find_hotspot_interface(hotspot_network: ipaddress.IPv4Interface) -> str:
    """Das Interface, auf dem die Hotspot-IP liegt (wird gelesen, nicht geraten)."""
    for line in run_required(["ip", "-o", "-4", "addr", "show"]).splitlines():
        # Format: "3: wlo1    inet 192.168.0.103/24 brd ... scope global wlo1"
        match = re.match(r"\d+:\s+(\S+)\s+inet\s+(\S+)", line)
        if match and ipaddress.IPv4Interface(match.group(2)).ip == hotspot_network.ip:
            return match.group(1)
    raise HotspotInternetError(
        f"Kein Interface mit der Hotspot-IP {hotspot_network.ip} gefunden – läuft der Hotspot?"
    )


def find_internet_interface(hotspot_interface: str) -> str:
    """Interface der Standardroute – darüber hat der Rechner selbst Internet."""
    for line in run_required(["ip", "-4", "route", "show", "default"]).splitlines():
        match = re.search(r"\bdev\s+(\S+)", line)
        if match and match.group(1) != hotspot_interface:
            return match.group(1)
    raise HotspotInternetError(
        "Keine Standardroute über ein anderes Interface als den Hotspot – "
        "der Rechner hat selbst kein Internet (z.B. LAN-Kabel einstecken)."
    )


def is_ipv4_address(text: str) -> bool:
    try:
        ipaddress.IPv4Address(text)
        return True
    except ValueError:
        return False


def read_upstream_dns_servers(internet_interface: str) -> list[str]:
    """DNS-Server des Internet-Interface (systemd-resolved), sonst öffentliche Fallbacks."""
    if shutil.which("resolvectl"):
        output = run_command(["resolvectl", "dns", internet_interface]).stdout
        # Format: "Link 2 (enp3s0): 192.168.23.22 192.168.23.11"
        candidates = output.split(":", 1)[1].split() if ":" in output else []
        servers = [server for server in candidates if is_ipv4_address(server)]
        if servers:
            return servers
    # Ohne systemd-resolved stehen die echten Server direkt in /etc/resolv.conf
    resolv_conf = Path("/etc/resolv.conf")
    if resolv_conf.exists():
        servers = re.findall(r"^nameserver\s+(\S+)", resolv_conf.read_text(), re.MULTILINE)
        servers = [server for server in servers if is_ipv4_address(server) and not server.startswith("127.")]
        if servers:
            return servers
    return FALLBACK_DNS_SERVERS


# ─── NAT / Weiterleitung (iptables) ───────────────────────────────────────────

def forward_chain() -> str:
    """Docker setzt die FORWARD-Policy auf DROP; eigene Regeln gehören dann in DOCKER-USER,
    das Docker vor seinen eigenen Regeln auswertet und nie selbst leert."""
    has_docker_user_chain = run_command(["iptables", "-S", "DOCKER-USER"]).returncode == 0
    return "DOCKER-USER" if has_docker_user_chain else "FORWARD"


def build_rules(hotspot_network: ipaddress.IPv4Interface, hotspot_interface: str,
                internet_interface: str) -> list[tuple[str, str, list[str]]]:
    """(Tabelle, Kette, Regel) – ohne -A/-I/-D, das setzt der Aufrufer davor."""
    comment = ["-m", "comment", "--comment", RULE_COMMENT]
    chain = forward_chain()
    return [
        ("nat", "POSTROUTING",
         ["-s", str(hotspot_network.network), "-o", internet_interface, *comment, "-j", "MASQUERADE"]),
        ("filter", chain,
         ["-i", hotspot_interface, "-o", internet_interface, *comment, "-j", "ACCEPT"]),
        ("filter", chain,
         ["-i", internet_interface, "-o", hotspot_interface,
          "-m", "conntrack", "--ctstate", "RELATED,ESTABLISHED", *comment, "-j", "ACCEPT"]),
    ]


def add_rules(rules: list[tuple[str, str, list[str]]]) -> None:
    for table, chain, rule in rules:
        is_present = run_command(["iptables", "-t", table, "-C", chain, *rule]).returncode == 0
        if not is_present:
            # -I statt -A: vor Dockers eigenen Regeln bzw. vor einem RETURN am Kettenende
            run_required(["iptables", "-t", table, "-I", chain, "1", *rule])


def remove_rules() -> int:
    """Löscht alle Regeln mit RULE_COMMENT, egal für welche Interfaces sie gesetzt wurden."""
    removed_count = 0
    for table in ("nat", "filter"):
        for line in run_required(["iptables", "-t", table, "-S"]).splitlines():
            if RULE_COMMENT in line and line.startswith("-A "):
                # "-A CHAIN …" → "-D CHAIN …"; shlex, weil der Kommentar in Anführungszeichen steht
                run_required(["iptables", "-t", table, "-D", *shlex.split(line)[1:]])
                removed_count += 1
    return removed_count


def list_rules() -> list[str]:
    rules = []
    for table in ("nat", "filter"):
        for line in run_required(["iptables", "-t", table, "-S"]).splitlines():
            if RULE_COMMENT in line:
                rules.append(f"{table}: {line}")
    return rules


def enable_ip_forwarding() -> None:
    SYSCTL_CONFIG.write_text("# Von uv run manage internet enable\nnet.ipv4.ip_forward = 1\n")
    run_required(["sysctl", "-w", "net.ipv4.ip_forward=1"])


def apply_rules() -> tuple[str, str]:
    hotspot_network = load_hotspot_network()
    hotspot_interface = find_hotspot_interface(hotspot_network)
    internet_interface = find_internet_interface(hotspot_interface)
    enable_ip_forwarding()
    # Erst alte Regeln weg: hat sich das Internet-Interface geändert (WLAN statt LAN),
    # sollen keine Regeln für das alte Interface übrig bleiben.
    remove_rules()
    add_rules(build_rules(hotspot_network, hotspot_interface, internet_interface))
    return hotspot_interface, internet_interface


# ─── captive-dns und Boot-Dienst ──────────────────────────────────────────────

def write_internet_dns_config(dns_servers: list[str]) -> None:
    HOST_CONFIG_DIRECTORY.mkdir(parents=True, exist_ok=True)
    lines = ["# Von uv run manage internet enable – Datei löschen = Internet aus"]
    lines += [f"server={server}" for server in dns_servers]
    INTERNET_DNS_CONFIG.write_text("\n".join(lines) + "\n")


def recreate_captive_dns() -> bool:
    """Neu bauen und neu erstellen: der Modus wird nur beim Containerstart gewählt."""
    if not shutil.which("docker"):
        console.print("  [yellow]! docker nicht gefunden – captive-dns bitte von Hand neu starten[/]")
        return False
    result = run_command(compose_command("up", "-d", "--build", "--force-recreate", CAPTIVE_DNS_SERVICE))
    if result.returncode != 0:
        console.print(f"  [red]✗ captive-dns neu starten fehlgeschlagen:[/] {result.stderr.strip()}")
        return False
    console.print("  [green]✓[/] captive-dns neu gestartet")
    return True


def install_boot_service() -> None:
    BOOT_SERVICE_PATH.write_text(
        "[Unit]\n"
        "Description=Clawmachine – Internetzugang für den Hotspot (NAT-Regeln)\n"
        # Nach Docker: Docker legt beim Start DOCKER-USER an und setzt FORWARD auf DROP
        "After=docker.service clawmachine-wlan-ip.service network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        # sys.executable ist das Python der Projekt-venv (manage läuft per sudo-Re-Exec)
        f"ExecStart={sys.executable} -m clawmachine_manage internet apply\n"
        "RemainAfterExit=yes\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )
    run_required(["systemctl", "daemon-reload"])
    run_required(["systemctl", "enable", BOOT_SERVICE_NAME])


def remove_boot_service() -> None:
    if BOOT_SERVICE_PATH.exists():
        run_command(["systemctl", "disable", BOOT_SERVICE_NAME])
        BOOT_SERVICE_PATH.unlink()
        run_required(["systemctl", "daemon-reload"])


# ─── Befehle (von cli.py aufgerufen, Rückgabe = Exit-Code) ────────────────────

def _run_safely(action) -> int:
    missing_programs = find_missing_programs()
    if missing_programs:
        console.print(f"[red]✗ Fehlende Programme: {', '.join(missing_programs)}[/]")
        return 1
    try:
        return action()
    except HotspotInternetError as error:
        console.print(f"[red]✗ {error}[/]")
        return 1


def enable() -> int:
    def action() -> int:
        hotspot_interface, internet_interface = apply_rules()
        dns_servers = read_upstream_dns_servers(internet_interface)
        console.print(f"  Hotspot-Interface   [cyan]{hotspot_interface}[/]")
        console.print(f"  Internet-Interface  [cyan]{internet_interface}[/]")
        console.print(f"  Upstream-DNS        [cyan]{', '.join(dns_servers)}[/]")
        console.print("  [green]✓[/] NAT-Regeln gesetzt")
        write_internet_dns_config(dns_servers)
        install_boot_service()
        console.print(f"  [green]✓[/] Boot-Dienst {BOOT_SERVICE_NAME} aktiviert")
        is_captive_dns_ready = recreate_captive_dns()
        console.print("[bold green]Internetzugang im Hotspot ist AN.[/] "
                      "Die Switch wird weiter auf die second_page umgeleitet.")
        return 0 if is_captive_dns_ready else 1
    return _run_safely(action)


def disable() -> int:
    def action() -> int:
        removed_count = remove_rules()
        INTERNET_DNS_CONFIG.unlink(missing_ok=True)
        SYSCTL_CONFIG.unlink(missing_ok=True)
        # ip_forward bleibt an: Docker braucht es selbst für seine Container-Netze.
        remove_boot_service()
        console.print(f"  [green]✓[/] {removed_count} iptables-Regel(n) entfernt, Boot-Dienst entfernt")
        is_captive_dns_ready = recreate_captive_dns()
        console.print("[bold]Internetzugang im Hotspot ist AUS.[/] "
                      "captive-dns leitet wieder alles auf die second_page.")
        return 0 if is_captive_dns_ready else 1
    return _run_safely(action)


def apply() -> int:
    """Nur NAT-Regeln setzen, wenn der Internetzugang an ist (Boot-Dienst)."""
    def action() -> int:
        if not INTERNET_DNS_CONFIG.exists():
            console.print("Internetzugang ist aus – nichts zu tun.")
            return 0
        hotspot_interface, internet_interface = apply_rules()
        console.print(f"NAT-Regeln gesetzt: {hotspot_interface} → {internet_interface}")
        return 0
    return _run_safely(action)


def status() -> int:
    def action() -> int:
        is_enabled = INTERNET_DNS_CONFIG.exists()
        ip_forward = Path("/proc/sys/net/ipv4/ip_forward").read_text().strip()
        console.print(f"  Internetzugang       {'[green]AN[/]' if is_enabled else '[yellow]AUS[/]'}")
        console.print(f"  ip_forward           {ip_forward}")
        console.print("  Boot-Dienst          "
                      + ("installiert" if BOOT_SERVICE_PATH.exists() else "nicht installiert"))
        if is_enabled:
            upstream_servers = re.findall(r"^server=(\S+)", INTERNET_DNS_CONFIG.read_text(), re.MULTILINE)
            console.print(f"  captive-dns-Upstream {', '.join(upstream_servers)}")
        rules = list_rules()
        console.print("  iptables-Regeln      " + ("" if rules else "keine"))
        for rule in rules:
            console.print(f"    {rule}", highlight=False)
        return 0
    return _run_safely(action)
