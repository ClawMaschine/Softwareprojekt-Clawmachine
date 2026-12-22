"""Liest alle MQTT-Nachrichten unter clawmachine/# mit und merkt sich die letzten pro Board.

Das Board ist der zweite Topic-Teil: clawmachine/<board>/... (z.B. claw_motor_controller,
aber auch player_input oder web_interface). Der Monitor abonniert nur und publiziert
nie etwas — der Python-Server registriert ihn deshalb auch nicht als Gerät.
"""

import threading
import time
import uuid
from collections import deque
from configparser import ConfigParser
from dataclasses import dataclass

import paho.mqtt.client as mqtt

from clawmachine_manage.common import CONFIG_INI_PATH, CONFIG_LOCAL_INI_PATH

TOPIC_PREFIX = "clawmachine"
SUBSCRIBED_TOPIC = f"{TOPIC_PREFIX}/#"
MAXIMUM_MESSAGES_PER_BOARD = 1000
MAXIMUM_RETURNED_MESSAGES = 2000
MAXIMUM_PAYLOAD_CHARACTERS = 4000


@dataclass(frozen=True)
class MonitoredMessage:
    sequence_number: int
    received_at: float
    topic: str
    payload: str
    is_retained: bool

    def to_dict(self) -> dict:
        return {
            "sequence": self.sequence_number,
            "receivedAt": self.received_at,
            "topic": self.topic,
            "payload": self.payload,
            "isRetained": self.is_retained,
        }


def board_name_from_topic(topic: str) -> str:
    parts = topic.split("/")
    return parts[1] if len(parts) > 1 and parts[1] else "(ohne Board)"


def decode_payload(payload: bytes) -> str:
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        text = f"<{len(payload)} Bytes binär> {payload[:64].hex()}"
    if len(text) > MAXIMUM_PAYLOAD_CHARACTERS:
        text = text[:MAXIMUM_PAYLOAD_CHARACTERS] + f" … ({len(text)} Zeichen)"
    return text


class MqttMonitor:
    def __init__(self):
        self.lock = threading.Lock()
        self.messages_by_board: dict[str, deque[MonitoredMessage]] = {}
        self.total_count_by_board: dict[str, int] = {}
        self.next_sequence_number = 1
        self.is_connected = False
        self.broker_address = ""
        self.client: mqtt.Client | None = None

    # ─── Verbindung ──────────────────────────────────────────────────────────

    def start(self) -> None:
        config_parser = ConfigParser()
        config_parser.read([CONFIG_INI_PATH, CONFIG_LOCAL_INI_PATH])
        broker_host = config_parser.get("mqtt", "broker")
        broker_port = config_parser.getint("mqtt", "port", fallback=1883)
        username = config_parser.get("mqtt", "username", fallback=None)
        password = config_parser.get("mqtt", "password", fallback=None)
        self.broker_address = f"{broker_host}:{broker_port}"

        # Zufälliger Suffix: läuft die Web-UI zusätzlich lokal, würden sich zwei
        # Clients mit gleicher ID gegenseitig vom Broker werfen.
        client = mqtt.Client(client_id=f"admin_web_ui_{uuid.uuid4().hex[:8]}")  # paho-mqtt 1.x
        if username:
            client.username_pw_set(username, password)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.reconnect_delay_set(min_delay=1, max_delay=10)
        # connect_async + loop_start: verbindet (und verbindet neu) im Hintergrund,
        # auch wenn der Broker beim Start der Web-UI noch nicht läuft.
        client.connect_async(broker_host, broker_port)
        client.loop_start()
        self.client = client

    def stop(self) -> None:
        if self.client is not None:
            self.client.disconnect()
            self.client.loop_stop()

    def _on_connect(self, client, _userdata, _flags, return_code):
        self.is_connected = return_code == 0
        if self.is_connected:
            client.subscribe(SUBSCRIBED_TOPIC)

    def _on_disconnect(self, _client, _userdata, _return_code):
        self.is_connected = False

    def _on_message(self, _client, _userdata, message):
        board_name = board_name_from_topic(message.topic)
        with self.lock:
            monitored_message = MonitoredMessage(
                sequence_number=self.next_sequence_number,
                received_at=time.time(),
                topic=message.topic,
                payload=decode_payload(message.payload),
                is_retained=bool(message.retain),
            )
            self.next_sequence_number += 1
            board_messages = self.messages_by_board.setdefault(
                board_name, deque(maxlen=MAXIMUM_MESSAGES_PER_BOARD)
            )
            board_messages.append(monitored_message)
            self.total_count_by_board[board_name] = self.total_count_by_board.get(board_name, 0) + 1

    # ─── Abfragen für die Web-UI ─────────────────────────────────────────────

    def boards_snapshot(self) -> dict:
        with self.lock:
            boards = [
                {
                    "name": board_name,
                    "messageCount": self.total_count_by_board[board_name],
                    "lastMessageAt": board_messages[-1].received_at,
                    "lastTopic": board_messages[-1].topic,
                }
                for board_name, board_messages in sorted(self.messages_by_board.items())
            ]
        return {"isConnected": self.is_connected, "broker": self.broker_address, "boards": boards}

    def messages_snapshot(self, board_name: str | None, after_sequence_number: int) -> dict:
        """Nachrichten mit Sequenznummer > after_sequence_number, alt nach neu.
        board_name None = alle Boards."""
        with self.lock:
            if board_name is None:
                candidate_messages = [m for messages in self.messages_by_board.values() for m in messages]
                candidate_messages.sort(key=lambda message: message.sequence_number)
            else:
                candidate_messages = list(self.messages_by_board.get(board_name, ()))
            latest_sequence_number = self.next_sequence_number - 1
        new_messages = [m.to_dict() for m in candidate_messages if m.sequence_number > after_sequence_number]
        return {
            "messages": new_messages[-MAXIMUM_RETURNED_MESSAGES:],
            "latestSequence": latest_sequence_number,
        }


mqtt_monitor = MqttMonitor()
