from configparser import ConfigParser
from dataclasses import dataclass
from pathlib import Path

# Beschleunigung der Achsen in %/s, vorerst fest statt aus config.ini oder Webinterface.
HARDCODED_ACCELERATION_PERCENT_PER_SECOND = 500


@dataclass(frozen=True)
class MqttConfiguration:
    broker: str
    port: int
    username: str
    password: str
    client_id: str
    connect_timeout_seconds: float


def load_mqtt_configuration() -> MqttConfiguration:
    config_parser = ConfigParser()
    project_root = Path(__file__).parent.parent
    # config.local.ini überschreibt config.ini — lokal anlegen für abweichende Werte
    config_parser.read([project_root / "config.ini", project_root / "config.local.ini"])

    broker = config_parser.get("mqtt", "broker", fallback="localhost")
    port = config_parser.getint("mqtt", "port", fallback=1883)
    client_id = config_parser.get("mqtt", "client_id", fallback="server")
    connect_timeout_seconds = config_parser.getfloat(
        "mqtt", "connect_timeout_seconds", fallback=5.0
    )
    username = config_parser.get("mqtt", "username", fallback=None)
    password = config_parser.get("mqtt", "password", fallback=None)

    return MqttConfiguration(
        broker=broker,
        port=port,
        username=username,
        password=password,
        client_id=client_id,
        connect_timeout_seconds=connect_timeout_seconds,
    )


@dataclass(frozen=True)
class CameraConfiguration:
    # "usb" oder "esp32", siehe [camera] in config.ini
    source: str
    esp32_stream_url: str
    esp32_device_name: str
    device_index: int
    jpeg_quality: int
    frame_width: int
    frame_height: int
    frame_rate: float
    http_port: int


def load_camera_configuration() -> CameraConfiguration:
    config_parser = ConfigParser()
    project_root = Path(__file__).parent.parent
    config_parser.read([project_root / "config.ini", project_root / "config.local.ini"])

    source = config_parser.get("camera", "source", fallback="usb").strip().lower()
    if source not in ("usb", "esp32"):
        raise ValueError(f"[camera] source muss 'usb' oder 'esp32' sein, nicht '{source}'")
    esp32_stream_url = config_parser.get("camera", "esp32_stream_url", fallback="").strip()
    esp32_device_name = config_parser.get(
        "camera", "esp32_device_name", fallback="claw_camera"
    ).strip()
    device_index = config_parser.getint("camera", "device_index", fallback=0)
    jpeg_quality = config_parser.getint("camera", "jpeg_quality", fallback=70)
    frame_width = config_parser.getint("camera", "frame_width", fallback=640)
    frame_height = config_parser.getint("camera", "frame_height", fallback=480)
    frame_rate = config_parser.getfloat("camera", "frame_rate", fallback=15.0)
    http_port = config_parser.getint("camera", "http_port", fallback=8000)

    return CameraConfiguration(
        source=source,
        esp32_stream_url=esp32_stream_url,
        esp32_device_name=esp32_device_name,
        device_index=device_index,
        jpeg_quality=jpeg_quality,
        frame_width=frame_width,
        frame_height=frame_height,
        frame_rate=frame_rate,
        http_port=http_port,
    )


@dataclass(frozen=True)
class PositioningConfiguration:
    goto_percent: int
    # Verfahrweg je Achse in Schritten, 0 = unbegrenzt
    travel_steps_by_axis: dict


def load_positioning_configuration() -> PositioningConfiguration:
    config_parser = ConfigParser()
    project_root = Path(__file__).parent.parent
    config_parser.read([project_root / "config.ini", project_root / "config.local.ini"])

    goto_percent = config_parser.getint("positioning", "goto_percent", fallback=50)
    return PositioningConfiguration(
        goto_percent=max(1, min(100, goto_percent)),
        travel_steps_by_axis={
            axis: max(0, config_parser.getint("positioning", f"{axis.lower()}_travel_steps", fallback=0))
            for axis in ("X", "Y", "Z")
        },
    )


@dataclass(frozen=True)
class MotorSpeedConfiguration:
    xy_percent: int
    z_percent: int
    xy_acceleration: int
    z_acceleration: int
    claw_degrees_per_second: float
    claw_jog_degrees_per_second: float
    minimum_percent: int
    xy_max_revolutions_per_minute: int
    z_max_revolutions_per_minute: int
    homing_percent: int
    homing_backoff_steps: int


def load_motor_speed_configuration() -> MotorSpeedConfiguration:
    config_parser = ConfigParser()
    project_root = Path(__file__).parent.parent
    config_parser.read([project_root / "config.ini", project_root / "config.local.ini"])

    xy_percent = config_parser.getint("motor_speed", "xy_percent", fallback=100)
    z_percent = config_parser.getint("motor_speed", "z_percent", fallback=100)
    # Vorerst fest (Praesentation): xy_accel / z_accel aus config.ini werden ignoriert.
    xy_acceleration = HARDCODED_ACCELERATION_PERCENT_PER_SECOND
    z_acceleration = HARDCODED_ACCELERATION_PERCENT_PER_SECOND
    claw_degrees_per_second = config_parser.getfloat(
        "motor_speed", "claw_degrees_per_second", fallback=35.0
    )

    claw_jog_degrees_per_second = config_parser.getfloat(
        "motor_speed", "claw_jog_degrees_per_second", fallback=10.0
    )
    minimum_percent = config_parser.getint("motor_speed", "minimum_percent", fallback=15)

    xy_max_revolutions_per_minute = config_parser.getint("motor_speed", "xy_max_rpm", fallback=120)
    z_max_revolutions_per_minute = config_parser.getint("motor_speed", "z_max_rpm", fallback=120)
    homing_percent = config_parser.getint("motor_speed", "homing_percent", fallback=30)
    homing_backoff_steps = config_parser.getint("motor_speed", "homing_backoff_steps", fallback=200)

    return MotorSpeedConfiguration(
        homing_backoff_steps=max(1, homing_backoff_steps),
        xy_max_revolutions_per_minute=max(1, xy_max_revolutions_per_minute),
        z_max_revolutions_per_minute=max(1, z_max_revolutions_per_minute),
        homing_percent=max(1, min(100, homing_percent)),
        minimum_percent=max(0, min(100, minimum_percent)),
        xy_percent=max(0, min(100, xy_percent)),
        z_percent=max(0, min(100, z_percent)),
        xy_acceleration=max(0, xy_acceleration),
        z_acceleration=max(0, z_acceleration),
        claw_degrees_per_second=claw_degrees_per_second,
        claw_jog_degrees_per_second=claw_jog_degrees_per_second,
    )
