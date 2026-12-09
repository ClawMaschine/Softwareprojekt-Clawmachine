#!/usr/bin/env bash
# Macht scripts/setup/setup_hotspot.py rueckgaengig:
# entfernt Access Point (hostapd), DHCP (dnsmasq), statische IP und Boot-Dienst
# und gibt das WLAN-Interface wieder an NetworkManager zurueck.
# Idempotent – sicher mehrfach ausfuehrbar. Pakete werden nicht deinstalliert.
set -euo pipefail

hostapd_config_file="/etc/hostapd/hostapd.conf"
dnsmasq_config_file="/etc/dnsmasq.d/clawmachine-hotspot.conf"
network_manager_unmanaged_file="/etc/NetworkManager/conf.d/99-clawmachine-unmanaged.conf"
wlan_ip_service_file="/etc/systemd/system/clawmachine-wlan-ip.service"
hotspot_boot_service_file="/etc/systemd/system/clawmachine-hotspot-boot.service"
docker_dropin_file="/etc/systemd/system/docker.service.d/clawmachine-after-hotspot.conf"
hostapd_default_file="/etc/default/hostapd"

print_info() {
    printf '\n==> %s\n' "$1"
}

if [[ "$EUID" -ne 0 ]]; then
    exec sudo "$0" "$@"
fi

# Interface-Namen ermitteln, bevor die Dateien geloescht werden
wireless_interface=""
if [[ -f "$hostapd_config_file" ]]; then
    wireless_interface="$(sed -n 's/^interface=//p' "$hostapd_config_file" | head -n 1)"
fi
if [[ -z "$wireless_interface" && -f "$network_manager_unmanaged_file" ]]; then
    wireless_interface="$(sed -n 's/^unmanaged-devices=interface-name://p' "$network_manager_unmanaged_file" | head -n 1)"
fi

# Boot-Dienst zuerst, sonst baut er den Hotspot beim naechsten Start wieder auf
print_info "Stoppe und deaktiviere Hotspot-Dienste"
for service_name in clawmachine-hotspot-boot.service hostapd.service dnsmasq.service clawmachine-wlan-ip.service; do
    if systemctl list-unit-files "$service_name" --no-legend 2>/dev/null | grep -q .; then
        systemctl disable --now "$service_name" 2>/dev/null || true
        echo "    $service_name deaktiviert"
    fi
done

print_info "Entferne Konfigurationsdateien"
for config_file in \
    "$network_manager_unmanaged_file" \
    "$hotspot_boot_service_file" \
    "$wlan_ip_service_file" \
    "$docker_dropin_file" \
    "$dnsmasq_config_file" \
    "$hostapd_config_file"; do
    if [[ -e "$config_file" ]]; then
        rm -f "$config_file"
        echo "    $config_file entfernt"
    fi
done
rmdir --ignore-fail-on-non-empty /etc/systemd/system/docker.service.d 2>/dev/null || true

if [[ -f "$hostapd_default_file" ]] && grep -q "^DAEMON_CONF=\"$hostapd_config_file\"" "$hostapd_default_file"; then
    sed -i "s|^DAEMON_CONF=\"$hostapd_config_file\"|#DAEMON_CONF=\"\"|" "$hostapd_default_file"
    echo "    DAEMON_CONF in $hostapd_default_file zurueckgesetzt"
fi

systemctl daemon-reload

if [[ -n "$wireless_interface" ]] && ip link show "$wireless_interface" >/dev/null 2>&1; then
    print_info "Entferne statische IP von $wireless_interface"
    ip addr flush dev "$wireless_interface" || true
fi

if systemctl list-unit-files NetworkManager.service --no-legend 2>/dev/null | grep -q .; then
    print_info "Starte NetworkManager neu"
    systemctl restart NetworkManager
    if [[ -n "$wireless_interface" ]]; then
        sleep 2
        nmcli device set "$wireless_interface" managed yes 2>/dev/null || true
    fi
    nmcli device status || true
fi

print_info "Fertig. Das WLAN kann jetzt wieder normal verbunden werden (ggf. neu starten)."
echo "    Hinweis: Docker-Container (z.B. captive-dns) laufen ggf. weiter –"
echo "    bei Bedarf: python scripts/run/stop_project.py"
