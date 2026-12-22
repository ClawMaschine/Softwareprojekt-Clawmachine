import http.client
import socket
import threading
import time
from urllib.parse import urlsplit

try:
    from python_server.configuration_loader import CameraConfiguration, MqttConfiguration
except ModuleNotFoundError:
    from configuration_loader import CameraConfiguration, MqttConfiguration


class LatestJpegFrameSource:
    """Gemeinsame Grundlage aller Kameraquellen.

    Ein Hintergrund-Thread der Unterklasse liefert fortlaufend Bilder über
    _store_jpeg_frame(). Gehalten wird nur das jeweils neueste Bild als fertiges
    JPEG. HTTP-Requests bekommen es sofort, ohne auf die Kamera warten zu müssen,
    und beliebig viele Clients können gleichzeitig zusehen.
    """

    def __init__(self):
        self.latest_jpeg_frame: bytes | None = None
        self.latest_frame_number = 0
        self.frame_condition = threading.Condition()

    def open(self):
        raise NotImplementedError

    def is_open(self) -> bool:
        raise NotImplementedError

    def close(self):
        raise NotImplementedError

    def _store_jpeg_frame(self, jpeg_bytes: bytes):
        with self.frame_condition:
            self.latest_jpeg_frame = jpeg_bytes
            self.latest_frame_number += 1
            self.frame_condition.notify_all()

    def read_jpeg_frame(self) -> bytes | None:
        """Neuestes JPEG sofort zurückgeben, ohne zu warten."""
        with self.frame_condition:
            return self.latest_jpeg_frame

    def read_numbered_jpeg_frame(self) -> tuple[int, bytes | None]:
        """Wie read_jpeg_frame(), dazu die laufende Nummer des Bilds (z.B. als Cache-Schlüssel)."""
        with self.frame_condition:
            return self.latest_frame_number, self.latest_jpeg_frame

    def wait_for_next_jpeg_frame(self, last_frame_number: int,
                                 timeout_seconds: float = 2.0) -> tuple[int, bytes | None]:
        """Blockiert, bis ein Frame vorliegt, der neuer als last_frame_number ist (für den MJPEG-Stream)."""
        with self.frame_condition:
            self.frame_condition.wait_for(
                lambda: self.latest_frame_number != last_frame_number,
                timeout=timeout_seconds,
            )
            return self.latest_frame_number, self.latest_jpeg_frame


class UsbCamera(LatestJpegFrameSource):
    """USB-Webcam via OpenCV/V4L2 (/dev/video<device_index>).

    Warum ein eigener Lese-Thread statt pro Request lesen: V4L2 puffert mehrere
    Frames. Holt niemand regelmäßig ab, liefert read() den ältesten gepufferten
    Frame. Das Bild wäre dann Sekunden alt, und jeder Request müsste zusätzlich
    auf die Kamera und das JPEG-Encoding warten.
    """

    def __init__(self, device_index: int, jpeg_quality: int,
                 frame_width: int, frame_height: int, frame_rate: float):
        super().__init__()
        self.device_index = device_index
        self.jpeg_quality = jpeg_quality
        self.frame_width = frame_width
        self.frame_height = frame_height
        self.frame_rate = frame_rate

        self.video_capture = None
        self.should_keep_capturing = False
        self.capture_thread: threading.Thread | None = None

    def open(self):
        # Erst hier importieren: mit source = esp32 wird OpenCV gar nicht gebraucht.
        import cv2

        self.video_capture = cv2.VideoCapture(self.device_index, cv2.CAP_V4L2)
        if not self.video_capture.isOpened():
            self.video_capture = None
            raise RuntimeError(
                f"Kamera an /dev/video{self.device_index} konnte nicht geöffnet werden "
                "(angeschlossen? richtiger device_index in config.ini?)"
            )

        # MJPG: die Kamera komprimiert selbst, über USB geht viel weniger Datenmenge
        # als bei Rohbildern (YUYV), dadurch sind höhere Bildraten möglich.
        self.video_capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        self.video_capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.frame_width)
        self.video_capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self.frame_height)
        self.video_capture.set(cv2.CAP_PROP_FPS, self.frame_rate)
        # Treiberpuffer klein halten (nicht jedes Backend unterstützt das). Nicht 1: mit
        # nur einem Puffer kann die Kamera nicht aufnehmen, während der Lese-Thread ihn
        # gerade ausliest, und verliert Bilder (gemessen 21 statt 30 fps). Mehr Latenz
        # bringen 2 nicht, der Lese-Thread holt ohnehin ständig das neueste Bild ab.
        self.video_capture.set(cv2.CAP_PROP_BUFFERSIZE, 2)

        actual_width = int(self.video_capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        actual_height = int(self.video_capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        print(f"[CAMERA] /dev/video{self.device_index} geöffnet mit {actual_width}x{actual_height}")

        self.should_keep_capturing = True
        self.capture_thread = threading.Thread(target=self._capture_loop, daemon=True)
        self.capture_thread.start()

    def is_open(self) -> bool:
        return self.video_capture is not None

    def _capture_loop(self):
        import cv2

        encode_parameters = [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality]
        while self.should_keep_capturing:
            # read() blockiert, bis die Kamera das nächste Bild liefert, und gibt
            # damit von selbst den Takt vor.
            is_frame_read, frame = self.video_capture.read()
            if not is_frame_read:
                time.sleep(0.1)
                continue

            is_frame_encoded, jpeg_buffer = cv2.imencode(".jpg", frame, encode_parameters)
            if not is_frame_encoded:
                continue

            self._store_jpeg_frame(jpeg_buffer.tobytes())

    def close(self):
        self.should_keep_capturing = False
        if self.capture_thread is not None:
            self.capture_thread.join(timeout=2)
            self.capture_thread = None
        if self.video_capture is not None:
            self.video_capture.release()
            self.video_capture = None


class Esp32StreamCamera(LatestJpegFrameSource):
    """MJPEG-Stream einer ESP32-CAM (Firmware src_claw_camera/), unverändert weitergereicht.

    Der Server hält genau eine HTTP-Verbindung zur ESP und schneidet die JPEGs
    anhand der Content-Length jedes Multipart-Teils heraus. Die Bilder werden
    weder dekodiert noch neu kodiert: das spart Zeit und CPU auf dem Pi.

    Bewusst nicht cv2.VideoCapture("http://..."): das FFmpeg-Backend puffert
    mehrere Bilder und kodiert neu, das kostet spürbar Latenz.

    Die Stream-URL steht entweder fest in config.ini oder kommt per MQTT von der
    ESP selbst (clawmachine/<device_name>/stream_url). Fällt die Verbindung weg
    (ESP neu gestartet, WLAN weg), wird automatisch neu verbunden.
    """

    RECONNECT_DELAY_SECONDS = 1.0
    # Liefert die ESP so lange kein Byte, gilt die Verbindung als tot.
    SOCKET_TIMEOUT_SECONDS = 5.0
    # Schutz gegen kaputte Header: kein ESP-JPEG ist auch nur annähernd so groß.
    MAX_FRAME_SIZE_BYTES = 2 * 1024 * 1024

    def __init__(self, configured_stream_url: str, device_name: str,
                 mqtt_configuration: MqttConfiguration):
        super().__init__()
        self.device_name = device_name
        self.mqtt_configuration = mqtt_configuration
        self.stream_url: str | None = configured_stream_url or None
        self.should_discover_stream_url = not configured_stream_url
        self.stream_url_lock = threading.Lock()

        self.should_keep_streaming = False
        self.stream_thread: threading.Thread | None = None
        self.mqtt_client = None
        self.active_connection: http.client.HTTPConnection | None = None

    def open(self):
        if self.should_discover_stream_url:
            self._start_stream_url_discovery()
        else:
            print(f"[CAMERA] ESP32-CAM-Stream laut config.ini: {self.stream_url}")

        self.should_keep_streaming = True
        self.stream_thread = threading.Thread(target=self._stream_loop, daemon=True)
        self.stream_thread.start()

    def is_open(self) -> bool:
        # Auch während die ESP (noch) nicht erreichbar ist: der Thread verbindet
        # von selbst, sobald sie da ist, und /camera/stream wartet so lange.
        return self.should_keep_streaming

    def _start_stream_url_discovery(self):
        from paho.mqtt import client as mqtt_client

        stream_url_topic = f"clawmachine/{self.device_name}/stream_url"

        def on_connect(client, _userdata, _flags, result_code):
            if result_code == 0:
                client.subscribe(stream_url_topic)

        def on_message(_client, _userdata, message):
            reported_stream_url = message.payload.decode(errors="replace").strip()
            with self.stream_url_lock:
                if reported_stream_url == self.stream_url:
                    return
                self.stream_url = reported_stream_url
            print(f"[CAMERA] ESP32-CAM meldet Stream-URL: {reported_stream_url}")
            # Laufende Verbindung zur alten Adresse abbrechen, der Stream-Thread
            # verbindet dann sofort neu.
            self._abort_active_connection()

        # Eigene MQTT-Verbindung (eigene Client-ID), damit die Kamera unabhängig
        # vom Thread der ClawMachine bleibt. connect_async + loop_start versucht
        # es von selbst weiter, falls der Broker noch nicht läuft.
        self.mqtt_client = mqtt_client.Client(f"{self.mqtt_configuration.client_id}_camera")
        if self.mqtt_configuration.username is not None:
            self.mqtt_client.username_pw_set(
                self.mqtt_configuration.username, self.mqtt_configuration.password
            )
        self.mqtt_client.on_connect = on_connect
        self.mqtt_client.on_message = on_message
        self.mqtt_client.connect_async(self.mqtt_configuration.broker, self.mqtt_configuration.port)
        self.mqtt_client.loop_start()
        print(f"[CAMERA] Warte auf Stream-URL der ESP32-CAM auf {stream_url_topic}")

    def _current_stream_url(self) -> str | None:
        with self.stream_url_lock:
            return self.stream_url

    def _abort_active_connection(self):
        # Nur den Socket herunterfahren, nicht connection.close(): close() aus einem
        # anderen Thread entzieht dem lesenden Stream-Thread den Puffer, und der
        # stürzt dann mit AttributeError ab. Nach shutdown() liest er einfach EOF
        # und verbindet regulär neu (bzw. beendet sich bei close()).
        connection = self.active_connection
        if connection is not None and connection.sock is not None:
            try:
                connection.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _stream_loop(self):
        while self.should_keep_streaming:
            stream_url = self._current_stream_url()
            if stream_url is None:
                time.sleep(self.RECONNECT_DELAY_SECONDS)
                continue

            try:
                self._receive_frames_from(stream_url)
            except (OSError, http.client.HTTPException, ValueError) as error:
                if self.should_keep_streaming:
                    print(f"[CAMERA] Verbindung zur ESP32-CAM ({stream_url}) unterbrochen: {error}")
            finally:
                self.active_connection = None

            if self.should_keep_streaming:
                time.sleep(self.RECONNECT_DELAY_SECONDS)

    def _receive_frames_from(self, stream_url: str):
        url_parts = urlsplit(stream_url)
        connection = http.client.HTTPConnection(
            url_parts.hostname, url_parts.port or 80, timeout=self.SOCKET_TIMEOUT_SECONDS
        )
        self.active_connection = connection
        try:
            connection.request("GET", url_parts.path or "/")
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError(f"HTTP {response.status} {response.reason}")
            print(f"[CAMERA] Verbunden mit ESP32-CAM: {stream_url}")

            while self.should_keep_streaming:
                frame_length = self._read_part_header(response)
                jpeg_bytes = self._read_exactly(response, frame_length)
                self._store_jpeg_frame(jpeg_bytes)
        finally:
            connection.close()

    def _read_part_header(self, response: http.client.HTTPResponse) -> int:
        """Liest bis zum Ende des Headers eines Multipart-Teils und liefert dessen Content-Length.

        Boundary-Zeilen und Leerzeilen davor werden übersprungen, der Name der
        Boundary spielt keine Rolle.
        """
        frame_length = None
        has_seen_header_line = False
        while True:
            line = response.readline(1024)
            if not line:
                raise ConnectionError("Stream wurde von der ESP32-CAM beendet")
            stripped_line = line.strip()

            if not stripped_line:
                if has_seen_header_line:
                    break
                continue
            has_seen_header_line = True

            name, separator, value = stripped_line.partition(b":")
            if separator and name.strip().lower() == b"content-length":
                frame_length = int(value.strip())

        if frame_length is None:
            raise ValueError("Multipart-Teil ohne Content-Length")
        if not 0 < frame_length <= self.MAX_FRAME_SIZE_BYTES:
            raise ValueError(f"Unplausible Bildgröße: {frame_length} Byte")
        return frame_length

    @staticmethod
    def _read_exactly(response: http.client.HTTPResponse, byte_count: int) -> bytes:
        received_chunks = []
        remaining_byte_count = byte_count
        while remaining_byte_count > 0:
            chunk = response.read(remaining_byte_count)
            if not chunk:
                raise ConnectionError("Stream mitten im Bild abgebrochen")
            received_chunks.append(chunk)
            remaining_byte_count -= len(chunk)
        return b"".join(received_chunks)

    def close(self):
        self.should_keep_streaming = False
        self._abort_active_connection()
        if self.stream_thread is not None:
            self.stream_thread.join(timeout=2)
            self.stream_thread = None
        if self.mqtt_client is not None:
            self.mqtt_client.loop_stop()
            self.mqtt_client.disconnect()
            self.mqtt_client = None


def create_camera(camera_configuration: CameraConfiguration,
                  mqtt_configuration: MqttConfiguration) -> LatestJpegFrameSource:
    """Kameraquelle passend zu [camera] source in config.ini."""
    if camera_configuration.source == "esp32":
        return Esp32StreamCamera(
            configured_stream_url=camera_configuration.esp32_stream_url,
            device_name=camera_configuration.esp32_device_name,
            mqtt_configuration=mqtt_configuration,
        )
    return UsbCamera(
        device_index=camera_configuration.device_index,
        jpeg_quality=camera_configuration.jpeg_quality,
        frame_width=camera_configuration.frame_width,
        frame_height=camera_configuration.frame_height,
        frame_rate=camera_configuration.frame_rate,
    )
