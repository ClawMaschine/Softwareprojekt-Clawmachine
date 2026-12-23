#!/bin/sh
# Wählt den Modus von captive-dns beim Containerstart:
#   /etc/clawmachine/captive-dns-internet.conf vorhanden (vom Host eingehängt, geschrieben
#   von scripts/setup/hotspot_internet.py enable) → Internet-Modus, Upstream-DNS daraus.
#   sonst → Captive-Modus wie bisher (alles auf die Hotspot-IP).
INTERNET_UPSTREAM_CONFIG=/etc/clawmachine/captive-dns-internet.conf

if [ -f "$INTERNET_UPSTREAM_CONFIG" ]; then
    echo "captive-dns: Internet-Modus (Upstream aus $INTERNET_UPSTREAM_CONFIG)"
    exec dnsmasq --no-daemon --log-queries \
        --conf-file=/etc/dnsmasq-internet.conf \
        --conf-file="$INTERNET_UPSTREAM_CONFIG"
fi

echo "captive-dns: Captive-Modus (alle Domains → Hotspot-IP)"
exec dnsmasq --no-daemon --log-queries --conf-file=/etc/dnsmasq.conf
