FROM alpine:3.19
RUN apk add --no-cache dnsmasq

# Captive-Modus (Standard) und Internet-Modus, entrypoint.sh wählt beim Start
COPY dnsmasq.conf /etc/dnsmasq.conf
COPY dnsmasq-internet.conf /etc/dnsmasq-internet.conf
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# Nur DNS, kein HTTP — kein Konflikt mit dem Frontend auf Port 80
EXPOSE 53/udp
EXPOSE 53/tcp

ENTRYPOINT ["/entrypoint.sh"]
