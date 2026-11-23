import threading
import time

import cv2


class Camera:
    """Kapselt eine USB-Webcam via OpenCV/V4L2 (/dev/video<device_index>).

    Ein Hintergrund-Thread liest die Kamera dauerhaft aus und hält nur das
    jeweils neueste Bild als fertiges JPEG bereit. HTTP-Requests bekommen
    dieses JPEG sofort, ohne auf die Kamera warten zu müssen.

    Warum nicht direkt pro Request lesen: V4L2 puffert mehrere Frames. Holt
    niemand regelmäßig ab, liefert read() den ältesten gepufferten Frame. Das
    Bild wäre dann Sekunden alt, und jeder Request müsste zusätzlich auf die
    Kamera und das JPEG-Encoding warten.
    """

    def __init__(self, device_index: int, jpeg_quality: int,
                 frame_width: int, frame_height: int, frame_rate: float):
        self.device_index = device_index
        self.jpeg_quality = jpeg_quality
        self.frame_width = frame_width
        self.frame_height = frame_height
        self.frame_rate = frame_rate

        self.video_capture = None
        self.latest_jpeg_frame: bytes | None = None
        self.latest_frame_number = 0
        self.frame_condition = threading.Condition()
        self.should_keep_capturing = False
        self.capture_thread: threading.Thread | None = None

    def open(self):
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
        # Treiberpuffer so klein wie möglich halten (nicht jedes Backend unterstützt das)
        self.video_capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        actual_width = int(self.video_capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        actual_height = int(self.video_capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        print(f"[CAMERA] /dev/video{self.device_index} geöffnet mit {actual_width}x{actual_height}")

        self.should_keep_capturing = True
        self.capture_thread = threading.Thread(target=self._capture_loop, daemon=True)
        self.capture_thread.start()

    def is_open(self) -> bool:
        return self.video_capture is not None

    def _capture_loop(self):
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

            with self.frame_condition:
                self.latest_jpeg_frame = jpeg_buffer.tobytes()
                self.latest_frame_number += 1
                self.frame_condition.notify_all()

    def read_jpeg_frame(self) -> bytes | None:
        """Neuestes JPEG sofort zurückgeben, ohne zu warten."""
        with self.frame_condition:
            return self.latest_jpeg_frame

    def wait_for_next_jpeg_frame(self, last_frame_number: int,
                                 timeout_seconds: float = 2.0) -> tuple[int, bytes | None]:
        """Blockiert, bis ein Frame vorliegt, der neuer als last_frame_number ist (für den MJPEG-Stream)."""
        with self.frame_condition:
            self.frame_condition.wait_for(
                lambda: self.latest_frame_number != last_frame_number,
                timeout=timeout_seconds,
            )
            return self.latest_frame_number, self.latest_jpeg_frame

    def close(self):
        self.should_keep_capturing = False
        if self.capture_thread is not None:
            self.capture_thread.join(timeout=2)
            self.capture_thread = None
        if self.video_capture is not None:
            self.video_capture.release()
            self.video_capture = None
