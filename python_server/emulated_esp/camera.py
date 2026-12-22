"""Ersatz für die ESP32-CAM (src_claw_camera/): die Webcam eines Rechners als Kamera der Maschine.

Läuft normalerweise als Docker-Container auf dem eigenen Rechner (`uv run manage
camera-emulator start`, siehe docker/camera_emulator/). Bietet nach außen genau das,
was die ESP32-CAM bietet:

- http://<esp32_static_ip>/capture     Einzelbild (Port 80), dazu / als Testseite
- http://<esp32_static_ip>:81/stream   MJPEG-Stream (Port 81), anders als die ESP
                                       für beliebig viele Zuschauer gleichzeitig
- /capture und /stream nehmen optional ?width=<Pixel>&quality=<10-95>: kleinere
  bzw. stärker komprimierte Bilder (die ESP32-CAM ignoriert das)
- MQTT unter clawmachine/<esp32_device_name>/: status (online/offline, retained),
  metadata/uptime alle 5 s und stream_url alle 10 s — wie die Firmware

Die Spielerseite verweist fest auf [camera] esp32_static_ip. Damit sie den Rechner
dort findet, legt der Netzwerk-Wächter diese IP zusätzlich auf das WLAN-Interface,
aber NUR solange es mit dem WLAN der Maschine ([wifi] ssid) verbunden ist. Außerhalb
(Heimnetz, Uni) passiert nichts, die Webcam bleibt dann auch aus. Beim Beenden wird
die Adresse wieder entfernt.

Braucht Root bzw. CAP_NET_ADMIN (Adresse setzen) und Zugriff auf /dev/video*.
Die echte ESP32-CAM vorher abziehen: antwortet unter der IP schon ein Gerät, wird
die Adresse nicht gesetzt.
"""

import ipaddress
import json
import os
import signal
import socket
import subprocess
import threading
import time
from collections import OrderedDict
from configparser import ConfigParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from urllib.parse import parse_qs, urlsplit

import paho.mqtt.client as mqtt

from python_server.camera import UsbCamera

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Wie in src_claw_camera/main.cpp
SNAPSHOT_HTTP_PORT = 80
STREAM_HTTP_PORT = 81
STREAM_BOUNDARY = "clawcameraframe"
UPTIME_PUBLISH_INTERVAL_SECONDS = 5
STREAM_URL_PUBLISH_INTERVAL_SECONDS = 10

NETWORK_CHECK_INTERVAL_SECONDS = 3
# Erlaubt bind() auf eine Adresse, die (noch) nicht auf einem Interface liegt.
# So lauschen die HTTP-Server ab dem Start, auch bevor der Rechner im WLAN ist.
IP_FREEBIND = getattr(socket, "IP_FREEBIND", 15)

started_at = time.monotonic()


def log(message: str) -> None:
    print(f"[CAMERA_EMULATOR] {message}", flush=True)


# ─── Konfiguration ────────────────────────────────────────────────────────────

class CameraEmulatorConfiguration:
    def __init__(self):
        config_parser = ConfigParser()
        config_parser.read([PROJECT_ROOT / "config.ini", PROJECT_ROOT / "config.local.ini"])

        self.wifi_ssid = config_parser.get("wifi", "ssid").strip()
        # Der Broker ist der Server selbst, also der Hotspot. Bewusst nicht [mqtt]
        # broker: config.local.ini setzt den auf Entwicklungsrechnern oft auf localhost.
        self.broker_host = config_parser.get("hotspot", "ip").strip()
        self.broker_port = config_parser.getint("mqtt", "port", fallback=1883)
        self.mqtt_username = config_parser.get("mqtt", "username", fallback="") or None
        self.mqtt_password = config_parser.get("mqtt", "password", fallback="") or None
        hotspot_prefix_length = config_parser.getint("hotspot", "prefix", fallback=24)
        self.hotspot_network = ipaddress.IPv4Network(
            f"{self.broker_host}/{hotspot_prefix_length}", strict=False
        )

        self.camera_ip = config_parser.get("camera", "esp32_static_ip", fallback="").strip()
        if not self.camera_ip:
            raise SystemExit("[camera] esp32_static_ip ist leer — unter welcher IP soll die Kamera erreichbar sein?")
        self.device_name = config_parser.get("camera", "esp32_device_name", fallback="claw_camera").strip()

        # Webcam-Einstellungen wie für [camera] source = usb, nur die Bildrate eigens:
        # frame_rate ist für die Webcam am Server gedacht.
        self.video_device_index = int(os.environ.get(
            "CAMERA_EMULATOR_DEVICE_INDEX", config_parser.getint("camera", "device_index", fallback=0)
        ))
        self.jpeg_quality = config_parser.getint("camera", "jpeg_quality", fallback=70)
        self.frame_width = config_parser.getint("camera", "frame_width", fallback=640)
        self.frame_height = config_parser.getint("camera", "frame_height", fallback=480)
        self.frame_rate = config_parser.getfloat("camera", "emulator_frame_rate", fallback=30.0)
        exposure_text = config_parser.get("camera", "emulator_exposure_milliseconds", fallback="").strip()
        self.exposure_milliseconds = float(exposure_text) if exposure_text else None

    @property
    def stream_url(self) -> str:
        return f"http://{self.camera_ip}:{STREAM_HTTP_PORT}/stream"

    def topic(self, *parts: str) -> str:
        return "/".join(["clawmachine", self.device_name, *parts])


# ─── Netzwerk: zusätzliche IP nur im WLAN der Maschine ────────────────────────

def run_quietly(command: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, text=True)


def read_interface_addresses() -> dict[str, list[str]]:
    """{interface: [IPv4-Adressen]} laut `ip -j -4 addr`."""
    result = run_quietly(["ip", "-j", "-4", "addr"])
    if result.returncode != 0:
        return {}
    return {
        interface["ifname"]: [address["local"] for address in interface.get("addr_info", [])]
        for interface in json.loads(result.stdout or "[]")
    }


def connected_wifi_ssid(interface_name: str) -> str | None:
    result = run_quietly(["iw", "dev", interface_name, "link"])
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.startswith("SSID:"):
            return line.removeprefix("SSID:").strip()
    return None


def is_address_answering(ip_address: str) -> bool:
    """Antwortet unter der IP schon jemand auf Port 80, z.B. die echte ESP32-CAM?"""
    try:
        with socket.create_connection((ip_address, SNAPSHOT_HTTP_PORT), timeout=1):
            return True
    except OSError:
        return False


class NetworkWatcher:
    """Setzt bzw. entfernt die Kamera-IP, je nachdem ob der Rechner im WLAN der Maschine ist."""

    def __init__(self, configuration: CameraEmulatorConfiguration):
        self.configuration = configuration
        self.alias_interface: str | None = None  # Interface, auf dem WIR die IP gesetzt haben
        self.has_warned_about_conflict = False

    def find_claw_wifi_interface(self) -> str | None:
        for interface_name, addresses in read_interface_addresses().items():
            own_addresses = [address for address in addresses if address != self.configuration.camera_ip]
            is_in_hotspot_network = any(
                ipaddress.IPv4Address(address) in self.configuration.hotspot_network for address in own_addresses
            )
            if is_in_hotspot_network and connected_wifi_ssid(interface_name) == self.configuration.wifi_ssid:
                return interface_name
        return None

    def is_alias_present(self, interface_name: str) -> bool:
        return self.configuration.camera_ip in read_interface_addresses().get(interface_name, [])

    def add_alias(self, interface_name: str) -> bool:
        if not self.is_alias_present(interface_name):
            if is_address_answering(self.configuration.camera_ip):
                if not self.has_warned_about_conflict:
                    log(f"{self.configuration.camera_ip} ist schon belegt (echte ESP32-CAM noch angeschlossen?) "
                        "— warte, bis die Adresse frei ist")
                    self.has_warned_about_conflict = True
                return False
            # /32: keine zusätzliche Route, der Rechner antwortet nur zusätzlich auf diese IP.
            result = run_quietly(["ip", "addr", "add", f"{self.configuration.camera_ip}/32", "dev", interface_name])
            if result.returncode != 0:
                log(f"IP konnte nicht gesetzt werden: {result.stderr.strip()} (Root bzw. NET_ADMIN nötig)")
                return False
            log(f"Im WLAN '{self.configuration.wifi_ssid}': {self.configuration.camera_ip} auf {interface_name} gesetzt")
            # Gratuitous ARP: Server und Handys merken sich sonst noch minutenlang die
            # MAC-Adresse der abgezogenen ESP32-CAM für diese IP.
            run_quietly(["arping", "-c", "2", "-U", "-I", interface_name, self.configuration.camera_ip])
        self.alias_interface = interface_name
        self.has_warned_about_conflict = False
        return True

    def remove_alias(self) -> None:
        if self.alias_interface is None:
            return
        run_quietly(["ip", "addr", "del", f"{self.configuration.camera_ip}/32", "dev", self.alias_interface])
        log(f"{self.configuration.camera_ip} von {self.alias_interface} entfernt")
        self.alias_interface = None

    def update(self) -> bool:
        """True, solange die Kamera unter ihrer IP erreichbar sein soll."""
        interface_name = self.find_claw_wifi_interface()
        if interface_name is None:
            if self.alias_interface is not None:
                log(f"WLAN '{self.configuration.wifi_ssid}' verlassen")
                self.remove_alias()
            return False
        if self.alias_interface not in (None, interface_name):
            self.remove_alias()
        # Auch erneut prüfen, wenn schon gesetzt: NetworkManager entfernt fremde
        # Adressen beim Neuverbinden.
        return self.add_alias(interface_name)


# ─── Webcam ───────────────────────────────────────────────────────────────────

def apply_exposure_settings(video_device_index: int, exposure_milliseconds: float | None) -> None:
    """Webcams belichten bei wenig Licht länger und liefern dann weniger Bilder
    (bei 30 fps sind höchstens 33 ms pro Bild möglich). Erst aufrufen, wenn die Kamera
    schon Bilder liefert: manche Kameras übernehmen die Werte sonst nicht.

    exposure_milliseconds None = Auto-Belichtung, nur ohne dynamische Bildrate. Das
    hilft nicht bei jeder Kamera; eine feste Zeit (z.B. 30) hält die Bildrate sicher,
    das Bild wird bei wenig Licht dafür dunkler. Unbekannte Steuerelemente ignoriert die Kamera.
    """
    controls = ["exposure_dynamic_framerate=0"]
    if exposure_milliseconds is None:
        controls.append("auto_exposure=3")  # Aperture Priority = Auto
    else:
        # exposure_time_absolute zählt in 100 µs
        controls += ["auto_exposure=1", f"exposure_time_absolute={round(exposure_milliseconds * 10)}"]
    run_quietly(["v4l2-ctl", "-d", f"/dev/video{video_device_index}", "-c", ",".join(controls)])


# ─── MQTT: meldet sich wie die ESP32-CAM ──────────────────────────────────────

class CameraMqttConnection:
    def __init__(self, configuration: CameraEmulatorConfiguration):
        self.configuration = configuration
        self.client: mqtt.Client | None = None
        self.last_uptime_publish = 0.0
        self.last_stream_url_publish = 0.0

    def start(self) -> None:
        if self.client is not None:
            return
        status_topic = self.configuration.topic("status")
        client = mqtt.Client(client_id=self.configuration.device_name)  # paho-mqtt 1.x
        if self.configuration.mqtt_username:
            client.username_pw_set(self.configuration.mqtt_username, self.configuration.mqtt_password)
        client.will_set(status_topic, "offline", qos=1, retain=True)

        def on_connect(connected_client, _userdata, _flags, return_code):
            if return_code != 0:
                log(f"Broker {self.configuration.broker_host} lehnt ab (rc={return_code})")
                return
            log(f"MQTT verbunden mit {self.configuration.broker_host} als {self.configuration.device_name}")
            connected_client.publish(status_topic, "online", qos=1, retain=True)
            self.last_stream_url_publish = 0.0  # Stream-URL sofort melden

        client.on_connect = on_connect
        client.reconnect_delay_set(min_delay=1, max_delay=10)
        client.connect_async(self.configuration.broker_host, self.configuration.broker_port)
        client.loop_start()
        self.client = client

    def stop(self) -> None:
        if self.client is None:
            return
        if self.client.is_connected():
            self.client.publish(self.configuration.topic("status"), "offline", qos=1, retain=True).wait_for_publish(2)
        self.client.disconnect()
        self.client.loop_stop()
        self.client = None
        log("MQTT getrennt")

    def publish_periodic_messages(self) -> None:
        if self.client is None or not self.client.is_connected():
            return
        now = time.monotonic()
        if now - self.last_uptime_publish >= UPTIME_PUBLISH_INTERVAL_SECONDS:
            self.last_uptime_publish = now
            uptime_milliseconds = int((now - started_at) * 1000)
            self.client.publish(self.configuration.topic("metadata", "uptime"), str(uptime_milliseconds))
        if now - self.last_stream_url_publish >= STREAM_URL_PUBLISH_INTERVAL_SECONDS:
            self.last_stream_url_publish = now
            self.client.publish(self.configuration.topic("stream_url"), self.configuration.stream_url)


# ─── Verkleinerte Bilder auf Wunsch (?width=&quality=) ────────────────────────

class JpegResizer:
    """Rechnet ein Kamerabild kleiner bzw. mit anderer JPEG-Qualität um.

    Kleinere Bilder brauchen weniger Zeit im WLAN und beim Dekodieren im Browser,
    das bringt z.B. dem langsamen Browser der Switch mehr Bilder pro Sekunde.
    Ergebnisse werden je (Bildnummer, Breite, Qualität) zwischengespeichert: mehrere
    Zuschauer mit denselben Werten kosten nur einmal Rechenzeit.
    """

    MAXIMUM_CACHED_IMAGES = 8

    def __init__(self):
        self.lock = threading.Lock()
        self.cached_images: OrderedDict[tuple, bytes] = OrderedDict()

    @staticmethod
    def read_options(query_string: str) -> tuple[int | None, int | None]:
        parameters = parse_qs(query_string)

        def read_integer(name: str, minimum: int, maximum: int) -> int | None:
            try:
                return max(minimum, min(maximum, int(parameters[name][0])))
            except (KeyError, ValueError, IndexError):
                return None

        return read_integer("width", 80, 1920), read_integer("quality", 10, 95)

    def convert(self, frame_number: int, jpeg_bytes: bytes, width: int | None, quality: int | None) -> bytes:
        if width is None and quality is None:
            return jpeg_bytes
        cache_key = (frame_number, width, quality)
        with self.lock:
            if cache_key in self.cached_images:
                return self.cached_images[cache_key]

        import cv2
        import numpy

        image = cv2.imdecode(numpy.frombuffer(jpeg_bytes, numpy.uint8), cv2.IMREAD_COLOR)
        if image is None:
            return jpeg_bytes
        if width is not None and width < image.shape[1]:
            height = round(image.shape[0] * width / image.shape[1])
            image = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
        is_encoded, encoded_buffer = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality or 80])
        converted_bytes = encoded_buffer.tobytes() if is_encoded else jpeg_bytes

        with self.lock:
            self.cached_images[cache_key] = converted_bytes
            while len(self.cached_images) > self.MAXIMUM_CACHED_IMAGES:
                self.cached_images.popitem(last=False)
        return converted_bytes


# ─── HTTP: /capture, /stream und Testseite wie die Firmware ───────────────────

class CameraHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IP, IP_FREEBIND, 1)
        # HTTPServer.server_bind() würde per Reverse-DNS den Hostnamen suchen (dauert)
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def create_request_handler(camera: UsbCamera, configuration: CameraEmulatorConfiguration,
                           is_camera_active: threading.Event):
    jpeg_resizer = JpegResizer()

    class CameraRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"  # Keep-Alive wie bei der ESP

        def log_message(self, format_string, *arguments):
            pass  # sonst eine Logzeile pro Einzelbild

        def send_common_headers(self, content_type: str):
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")

        def send_text(self, status: int, text: str, content_type: str = "text/plain; charset=utf-8"):
            body = text.encode("utf-8")
            self.send_response(status)
            self.send_common_headers(content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            url_parts = urlsplit(self.path)
            path = url_parts.path
            self.image_width, self.image_quality = JpegResizer.read_options(url_parts.query)
            if path == "/stream" and self.server.server_port == STREAM_HTTP_PORT:
                self.send_stream()
            elif path == "/capture":
                self.send_snapshot()
            elif path == "/":
                self.send_test_page()
            else:
                self.send_text(404, "Nicht gefunden")

        def send_snapshot(self):
            frame_number, jpeg_bytes = camera.read_numbered_jpeg_frame()
            if jpeg_bytes is None or not is_camera_active.is_set():
                self.send_text(503, "Kamera nicht bereit")
                return
            jpeg_bytes = jpeg_resizer.convert(frame_number, jpeg_bytes, self.image_width, self.image_quality)
            self.send_response(200)
            self.send_common_headers("image/jpeg")
            self.send_header("Content-Length", str(len(jpeg_bytes)))
            self.end_headers()
            self.wfile.write(jpeg_bytes)

        def send_stream(self):
            if not is_camera_active.is_set():
                self.send_text(503, "Kamera nicht bereit")
                return
            self.send_response(200)
            self.send_common_headers(f"multipart/x-mixed-replace;boundary={STREAM_BOUNDARY}")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            boundary_line = f"\r\n--{STREAM_BOUNDARY}\r\n".encode()
            log(f"Stream-Client verbunden: {self.client_address[0]}")
            try:
                self.wfile.write(boundary_line)
                last_frame_number = 0
                while is_camera_active.is_set():
                    last_frame_number, jpeg_bytes = camera.wait_for_next_jpeg_frame(last_frame_number)
                    if jpeg_bytes is None:
                        continue
                    jpeg_bytes = jpeg_resizer.convert(
                        last_frame_number, jpeg_bytes, self.image_width, self.image_quality)
                    part_header = f"Content-Type: image/jpeg\r\nContent-Length: {len(jpeg_bytes)}\r\n\r\n"
                    # Boundary direkt nach dem Bild, sonst zeigen Browser es erst mit dem nächsten an
                    self.wfile.write(part_header.encode() + jpeg_bytes + boundary_line)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass
            log(f"Stream-Client getrennt: {self.client_address[0]}")

        def send_test_page(self):
            self.send_text(200, (
                "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
                "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
                "<title>Claw Camera (Emulator)</title>"
                "<style>body{margin:0;background:#000;color:#ccc;font-family:sans-serif}"
                "img{width:100%;height:auto;display:block}p{padding:8px;margin:0}</style></head><body>"
                f"<img src=\"{configuration.stream_url}\" alt=\"Kamera-Stream\">"
                f"<p>Emulator · Stream: {configuration.stream_url} · Einzelbild: <a href=\"/capture\">/capture</a></p>"
                "</body></html>"
            ), "text/html; charset=utf-8")

    return CameraRequestHandler


def start_http_servers(camera: UsbCamera, configuration: CameraEmulatorConfiguration,
                       is_camera_active: threading.Event) -> list[CameraHttpServer]:
    request_handler = create_request_handler(camera, configuration, is_camera_active)
    servers = []
    for port in (SNAPSHOT_HTTP_PORT, STREAM_HTTP_PORT):
        server = CameraHttpServer((configuration.camera_ip, port), request_handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
    log(f"HTTP lauscht auf {configuration.camera_ip}:{SNAPSHOT_HTTP_PORT} (/capture) "
        f"und :{STREAM_HTTP_PORT} (/stream)")
    return servers


# ─── Ablauf ───────────────────────────────────────────────────────────────────

def main() -> None:
    configuration = CameraEmulatorConfiguration()
    log(f"Ersetzt '{configuration.device_name}' unter {configuration.camera_ip}, "
        f"aktiv nur im WLAN '{configuration.wifi_ssid}', Webcam /dev/video{configuration.video_device_index}")

    camera = UsbCamera(
        device_index=configuration.video_device_index,
        jpeg_quality=configuration.jpeg_quality,
        frame_width=configuration.frame_width,
        frame_height=configuration.frame_height,
        frame_rate=configuration.frame_rate,
    )
    is_camera_active = threading.Event()
    network_watcher = NetworkWatcher(configuration)
    mqtt_connection = CameraMqttConnection(configuration)
    http_servers = start_http_servers(camera, configuration, is_camera_active)

    should_keep_running = threading.Event()
    should_keep_running.set()

    def request_stop(signal_number, _frame):
        log(f"Signal {signal.Signals(signal_number).name} — beende")
        should_keep_running.clear()

    # Als PID 1 im Container ignoriert Python SIGTERM sonst, und die IP bliebe gesetzt.
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    def activate():
        try:
            camera.open()
        except RuntimeError as error:
            log(f"Webcam: {error}")
            return
        apply_exposure_settings(configuration.video_device_index, configuration.exposure_milliseconds)
        is_camera_active.set()
        mqtt_connection.start()

    def deactivate():
        is_camera_active.clear()
        mqtt_connection.stop()
        camera.close()

    try:
        last_network_check = 0.0
        while should_keep_running.is_set():
            now = time.monotonic()
            if now - last_network_check >= NETWORK_CHECK_INTERVAL_SECONDS:
                last_network_check = now
                should_be_active = network_watcher.update()
                if should_be_active and not is_camera_active.is_set():
                    activate()
                elif not should_be_active and is_camera_active.is_set():
                    deactivate()
            mqtt_connection.publish_periodic_messages()
            time.sleep(0.5)
    finally:
        deactivate()
        network_watcher.remove_alias()
        for server in http_servers:
            server.shutdown()
        log("Beendet")


if __name__ == "__main__":
    main()
