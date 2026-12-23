#!/usr/bin/env python3
"""
Clawmachine – Internetzugang für Geräte im Hotspot (ein-/ausschalten).

Hat der Server-Rechner selbst Internet (z.B. per LAN-Kabel), leitet dieses Skript den
Verkehr aus dem Hotspot dorthin weiter (NAT) und stellt captive-dns um:

  aus (Standard)  captive-dns beantwortet JEDE Domain mit der Hotspot-IP → jedes Gerät
                  landet auf der second_page, es gibt kein Internet.
  an              captive-dns fragt echte DNS-Server; nur die Verbindungstests der
                  Nintendo Switch werden weiter auf die Hotspot-IP umgeleitet, damit die
                  Switch die Anmeldeseite (second_page) zeigt. Alle anderen Geräte haben
                  normales Internet.

Aufruf (root):
  sudo python3 scripts/setup/hotspot_internet.py enable
  sudo python3 scripts/setup/hotspot_internet.py disable
  sudo python3 scripts/setup/hotspot_internet.py status
  sudo python3 scripts/setup/hotspot_internet.py apply    # nur NAT-Regeln setzen (Boot-Dienst)

Der Zustand "an" ist die Datei INTERNET_DNS_CONFIG (/etc/clawmachine/…). captive-dns
bekommt /etc/clawmachine eingehängt und wählt beim Start anhand dieser Datei seinen Modus
(docker/captive-dns/entrypoint.sh). Die NAT-Regeln gehen bei einem Neustart verloren und
werden vom Boot-Dienst clawmachine-hotspot-internet.service mit "apply" neu gesetzt.

Nur Standardbibliothek, damit es ohne venv als root läuft.
"""

import argparse
import ipaddress
import os
import re
import shlex
import shutil
import subprocess
import sys
from configparser import ConfigParser
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_PATHS = [REPOSITORY_ROOT / "config.ini", REPOSITORY_ROOT / "config.local.ini"]
DOCKER_COMPOSE_FILE = REPOSITORY_ROOT / "docker" / "docker-compose.yml"

HOST_CONFIG_DIRECTORY = Path("/etc/clawmachine")
# Existiert diese Datei, startet captive-dns im Internet-Modus und nimmt die
# server=-Zeilen daraus als Upstream-DNS (siehe docker/captive-dns/entrypoint.sh).
INTERNET_DNS_CONFIG = HOST_CONFIG_DIRECTORY / "captive-dns-internet.conf"
SYSCTL_CONFIG = Path("/etc/sysctl.d/90-clawmachine-hotspot-internet.conf")
BOOT_SERVICE_NAME = "clawmachine-hotspot-internet.service"
BOOT_SERVICE_PATH = Path("/etc/systemd/system") / BOOT_SERVICE_NAME

CAPTIVE_DNS_SERVICE = "captive-dns"
# Markiert alle eigenen iptables-Regeln, damit "disable" genau diese wieder findet.
RULE_COMMENT = "clawmachine-hotspot-internet"
FALLBACK_DNS_SERVERS = ["1.1.1.1", "9.9.9.9"]


# ─── Konfiguration ────────────────────────────────────────────────────────────

def load_hotspot_network() -> ipaddress.IPv4Interface:
    config = ConfigParser()
    config.read(CONFIG_PATHS)
    hotspot_ip = config.get("hotspot", "ip", fallback="192.168.0.103").strip()
    hotspot_prefix = config.getint("hotspot", "prefix", fallback=24)
    return ipaddress.IPv4Interface(f"{hotspot_ip}/{hotspot_prefix}")


# ─── Hilfsfunktionen ──────────────────────────────────────────────────────────

def run_command(command: list[str], is_required: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(command, capture_output=True, text=True)
    if is_required and result.returncode != 0:
        sys.exit(f"Fehler bei: {' '.join(command)}\n{result.stderr.strip()}")
    return result


def require_root() -> None:
    if os.geteuid() != 0:
        sys.exit("Bitte als root ausführen: sudo python3 " + " ".join(sys.argv))


def require_programs(*program_names: str) -> None:
    missing_programs = [name for name in program_names if not shutil.which(name)]
    if missing_programs:
        sys.exit(f"Fehlende Programme: {', '.join(missing_programs)}")


def find_hotspot_interface(hotspot_network: ipaddress.IPv4Interface) -> str:
    """Das Interface, auf dem die Hotspot-IP liegt (wird nicht geraten, sondern gelesen)."""
    output = run_command(["ip", "-o", "-4", "addr", "show"]).stdout
    for line in output.splitlines():
        # Format: "3: wlo1    inet 192.168.0.103/24 brd ... scope global wlo1"
        match = re.match(r"\d+:\s+(\S+)\s+inet\s+(\S+)", line)
        if match and ipaddress.IPv4Interface(match.group(2)).ip == hotspot_network.ip:
            return match.group(1)
    sys.exit(f"Kein Interface mit der Hotspot-IP {hotspot_network.ip} gefunden — läuft der Hotspot?")


def find_internet_interface(hotspot_interface: str) -> str:
    """Interface der Standardroute — darüber hat der Rechner selbst Internet."""
    output = run_command(["ip", "-4", "route", "show", "default"]).stdout
    for line in output.splitlines():
        match = re.search(r"\bdev\s+(\S+)", line)
        if match and match.group(1) != hotspot_interface:
            return match.group(1)
    sys.exit(
        "Keine Standardroute über ein anderes Interface als den Hotspot gefunden — "
        "der Rechner hat selbst kein Internet (z.B. LAN-Kabel einstecken)."
    )


def read_upstream_dns_servers(internet_interface: str) -> list[str]:
    """DNS-Server des Internet-Interface (systemd-resolved), sonst öffentliche Fallbacks."""
    if shutil.which("resolvectl"):
        output = run_command(["resolvectl", "dns", internet_interface], is_required=False).stdout
        # Format: "Link 2 (enp1s0): 192.168.178.1 fd00::1"
        candidates = output.split(":", 1)[1].split() if ":" in output else []
        servers = [server for server in candidates if is_ipv4_address(server)]
        if servers:
            return servers
    # Ohne systemd-resolved stehen die echten Server direkt in /etc/resolv.conf
    resolv_conf = Path("/etc/resolv.conf")
    if resolv_conf.exists():
        servers = re.findall(r"^nameserver\s+(\S+)", resolv_conf.read_text(), re.MULTILINE)
        servers = [s for s in servers if is_ipv4_address(s) and not s.startswith("127.")]
        if servers:
            return servers
    return FALLBACK_DNS_SERVERS


def is_ipv4_address(text: str) -> bool:
    try:
        ipaddress.IPv4Address(text)
        return True
    except ValueError:
        return False


# ─── NAT / Weiterleitung (iptables) ───────────────────────────────────────────

def forward_chain() -> str:
    """Docker setzt die FORWARD-Policy auf DROP; eigene Regeln gehören dann in DOCKER-USER,
    das Docker vor seinen eigenen Regeln auswertet und nie selbst leert."""
    has_docker_user_chain = run_command(["iptables", "-S", "DOCKER-USER"], is_required=False).returncode == 0
    return "DOCKER-USER" if has_docker_user_chain else "FORWARD"


def build_rules(hotspot_network: ipaddress.IPv4Interface, hotspot_interface: str,
                internet_interface: str) -> list[tuple[str, str, list[str]]]:
    """(Tabelle, Kette, Regel) — ohne -A/-I/-D, das setzt der Aufrufer davor."""
    comment = ["-m", "comment", "--comment", RULE_COMMENT]
    chain = forward_chain()
    return [
        ("nat", "POSTROUTING",
         ["-s", str(hotspot_network.network), "-o", internet_interface, "-j", "MASQUERADE", *comment]),
        ("filter", chain,
         ["-i", hotspot_interface, "-o", internet_interface, "-j", "ACCEPT", *comment]),
        ("filter", chain,
         ["-i", internet_interface, "-o", hotspot_interface,
          "-m", "conntrack", "--ctstate", "RELATED,ESTABLISHED", "-j", "ACCEPT", *comment]),
    ]


def add_rules(rules: list[tuple[str, str, list[str]]]) -> None:
    for table, chain, rule in rules:
        is_present = run_command(["iptables", "-t", table, "-C", chain, *rule], is_required=False).returncode == 0
        if not is_present:
            # -I statt -A: vor Dockers eigenen Regeln bzw. vor einem RETURN am Kettenende
            run_command(["iptables", "-t", table, "-I", chain, "1", *rule])


def remove_rules() -> int:
    """Löscht alle Regeln mit RULE_COMMENT, egal für welche Interfaces sie gesetzt wurden."""
    removed_count = 0
    for table in ("nat", "filter"):
        for line in run_command(["iptables", "-t", table, "-S"]).stdout.splitlines():
            if RULE_COMMENT in line and line.startswith("-A "):
                # "-A CHAIN …" → "-D CHAIN …"; shlex, weil der Kommentar in Anführungszeichen steht
                arguments = shlex.split(line)
                run_command(["iptables", "-t", table, "-D", *arguments[1:]])
                removed_count += 1
    return removed_count


def list_rules() -> list[str]:
    lines = []
    for table in ("nat", "filter"):
        for line in run_command(["iptables", "-t", table, "-S"]).stdout.splitlines():
            if RULE_COMMENT in line:
                lines.append(f"{table}: {line}")
    return lines


def enable_ip_forwarding() -> None:
    SYSCTL_CONFIG.write_text("# Von scripts/setup/hotspot_internet.py\nnet.ipv4.ip_forward = 1\n")
    run_command(["sysctl", "-w", "net.ipv4.ip_forward=1"])


# ─── captive-dns ──────────────────────────────────────────────────────────────

def write_internet_dns_config(dns_servers: list[str]) -> None:
    HOST_CONFIG_DIRECTORY.mkdir(parents=True, exist_ok=True)
    lines = ["# Von scripts/setup/hotspot_internet.py — Datei löschen = Internet aus"]
    lines += [f"server={server}" for server in dns_servers]
    INTERNET_DNS_CONFIG.write_text("\n".join(lines) + "\n")


def restart_captive_dns() -> None:
    """Neu bauen und neu erstellen: das Image braucht entrypoint.sh, der Container das
    Volume /etc/clawmachine. Bei unverändertem Stand ist das nur ein Neustart."""
    if not shutil.which("docker"):
        print("  ! docker nicht gefunden — captive-dns bitte von Hand neu starten")
        return
    run_command(["docker", "compose", "-f", str(DOCKER_COMPOSE_FILE),
                 "up", "-d", "--build", "--force-recreate", CAPTIVE_DNS_SERVICE])


# ─── Boot-Dienst ──────────────────────────────────────────────────────────────

def install_boot_service() -> None:
    BOOT_SERVICE_PATH.write_text(
        "[Unit]\n"
        "Description=Clawmachine – Internetzugang für den Hotspot (NAT-Regeln)\n"
        # Nach Docker: Docker legt beim Start DOCKER-USER an und setzt FORWARD auf DROP
        "After=docker.service clawmachine-wlan-ip.service network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={sys.executable} {Path(__file__).resolve()} apply\n"
        "RemainAfterExit=yes\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )
    run_command(["systemctl", "daemon-reload"])
    run_command(["systemctl", "enable", BOOT_SERVICE_NAME])


def remove_boot_service() -> None:
    if BOOT_SERVICE_PATH.exists():
        run_command(["systemctl", "disable", BOOT_SERVICE_NAME], is_required=False)
        BOOT_SERVICE_PATH.unlink()
        run_command(["systemctl", "daemon-reload"])


# ─── Befehle ──────────────────────────────────────────────────────────────────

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


def command_enable() -> None:
    hotspot_interface, internet_interface = apply_rules()
    dns_servers = read_upstream_dns_servers(internet_interface)
    print(f"  Hotspot-Interface  : {hotspot_interface}")
    print(f"  Internet-Interface : {internet_interface}")
    print(f"  Upstream-DNS       : {', '.join(dns_servers)}")
    write_internet_dns_config(dns_servers)
    install_boot_service()
    restart_captive_dns()
    print("Internetzugang im Hotspot ist AN. Die Switch wird weiter auf die second_page umgeleitet.")


def command_disable() -> None:
    removed_count = remove_rules()
    INTERNET_DNS_CONFIG.unlink(missing_ok=True)
    SYSCTL_CONFIG.unlink(missing_ok=True)
    # ip_forward bleibt an: Docker braucht es selbst für seine Container-Netze.
    remove_boot_service()
    restart_captive_dns()
    print(f"  {removed_count} iptables-Regel(n) entfernt")
    print("Internetzugang im Hotspot ist AUS. captive-dns leitet wieder alles auf die second_page.")


def command_apply() -> None:
    if not INTERNET_DNS_CONFIG.exists():
        print("Internetzugang ist aus — nichts zu tun.")
        return
    hotspot_interface, internet_interface = apply_rules()
    print(f"NAT-Regeln gesetzt: {hotspot_interface} → {internet_interface}")


def command_status() -> None:
    is_enabled = INTERNET_DNS_CONFIG.exists()
    print(f"Internetzugang      : {'AN' if is_enabled else 'AUS'}")
    print(f"ip_forward          : {Path('/proc/sys/net/ipv4/ip_forward').read_text().strip()}")
    print(f"Boot-Dienst         : {'installiert' if BOOT_SERVICE_PATH.exists() else 'nicht installiert'}")
    if is_enabled:
        print("captive-dns-Upstream: " + ", ".join(
            re.findall(r"^server=(\S+)", INTERNET_DNS_CONFIG.read_text(), re.MULTILINE)))
    rules = list_rules()
    print("iptables-Regeln     :" + ("" if rules else " keine"))
    for rule in rules:
        print(f"  {rule}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Internetzugang für Geräte im Clawmachine-Hotspot")
    parser.add_argument("command", choices=["enable", "disable", "status", "apply"])
    arguments = parser.parse_args()
    require_root()
    require_programs("ip", "iptables", "sysctl")
    {
        "enable": command_enable,
        "disable": command_disable,
        "status": command_status,
        "apply": command_apply,
    }[arguments.command]()


if __name__ == "__main__":
    main()
