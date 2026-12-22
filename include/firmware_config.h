#pragma once

#ifndef CLAW_CLIENT_WIFI_SSID
#define CLAW_CLIENT_WIFI_SSID "clawmachine_server"
#endif

#ifndef CLAW_CLIENT_WIFI_PASSWORD
#define CLAW_CLIENT_WIFI_PASSWORD "claw_secret"
#endif

#ifndef CLAW_SERVER_TCP_PORT
#define CLAW_SERVER_TCP_PORT 3333
#endif

#ifndef CLAW_CONNECTION_RETRY_INTERVAL_MS
#define CLAW_CONNECTION_RETRY_INTERVAL_MS 2000
#endif

#ifndef CLAW_MQTT_BROKER_HOST
#define CLAW_MQTT_BROKER_HOST "192.168.0.103"
#endif

#ifndef CLAW_MQTT_BROKER_PORT
#define CLAW_MQTT_BROKER_PORT 1883
#endif

#ifndef CLAW_MQTT_USER_USERNAME
#define CLAW_MQTT_USER_USERNAME "clawmachine"
#endif

#ifndef CLAW_MQTT_USER_PASSWORD
#define CLAW_MQTT_USER_PASSWORD "claw_secret"
#endif

// Feste IP der ESP32-CAM (claw_camera) im Hotspot-Netz, damit die Spielerseite das
// Kamerabild direkt von ihr laden kann. "" = per DHCP. Kommt aus [camera]
// esp32_static_ip bzw. [hotspot] ip/prefix (uv run manage generate firmware-config).
#ifndef CLAW_CAMERA_STATIC_IP
#define CLAW_CAMERA_STATIC_IP "192.168.0.50"
#endif

#ifndef CLAW_HOTSPOT_GATEWAY_IP
#define CLAW_HOTSPOT_GATEWAY_IP "192.168.0.103"
#endif

#ifndef CLAW_HOTSPOT_PREFIX_LENGTH
#define CLAW_HOTSPOT_PREFIX_LENGTH 24
#endif

#ifndef CLAW_DEVICE_ADDED_TOPIC
#define CLAW_DEVICE_ADDED_TOPIC "clawmachine/device/added"
#endif

#ifndef SWITCH_JOYCON_RIGHT_CLIENT_ID
#define SWITCH_JOYCON_RIGHT_CLIENT_ID "Joy-Con (R)"
#endif

#ifndef SWITCH_JOYCON_RIGHT_MAC
#define SWITCH_JOYCON_RIGHT_MAC "E0:F6:B5:53:BA:93"
#endif

#ifndef SWITCH_JOYCON_LEFT_CLIENT_ID
#define SWITCH_JOYCON_LEFT_CLIENT_ID "Joy-Con (L)"
#endif

#ifndef SWITCH_JOYCON_LEFT_MAC
#define SWITCH_JOYCON_LEFT_MAC "E0:F6:B5:4F:A8:B4"
#endif

#ifndef PRO_CONTROLER_CLIENT_ID
#define PRO_CONTROLER_CLIENT_ID "Pro Controller"
#endif

#ifndef PRO_CONTROLER_MAC
#define PRO_CONTROLER_MAC "E0:F6:B5:66:96:7E"
#endif

#ifndef SWITCH_JOYCON_RIGHT_CLIENT_ID
#define SWITCH_JOYCON_RIGHT_CLIENT_ID "Joy-Con (R)"
#endif

#ifndef SWITCH_JOYCON_RIGHT_MAC
#define SWITCH_JOYCON_RIGHT_MAC "E0:F6:B5:53:BA:93"
#endif

#ifndef SWITCH_JOYCON_LEFT_CLIENT_ID
#define SWITCH_JOYCON_LEFT_CLIENT_ID "Joy-Con (L)"
#endif

#ifndef SWITCH_JOYCON_LEFT_MAC
#define SWITCH_JOYCON_LEFT_MAC "E0:F6:B5:4F:A8:B4"
#endif

#ifndef PRO_CONTROLER_CLIENT_ID
#define PRO_CONTROLER_CLIENT_ID "Pro Controller"
#endif

#ifndef PRO_CONTROLER_MAC
#define PRO_CONTROLER_MAC "E0:F6:B5:66:96:7E"
#endif

// Hardware panel button GPIO pins — an tatsächliche Verdrahtung anpassen
#ifndef CLAW_PANEL_PIN_UP
#define CLAW_PANEL_PIN_UP      16
#endif
#ifndef CLAW_PANEL_PIN_DOWN
#define CLAW_PANEL_PIN_DOWN    17
#endif
#ifndef CLAW_PANEL_PIN_LEFT
#define CLAW_PANEL_PIN_LEFT    3
#endif
#ifndef CLAW_PANEL_PIN_RIGHT
#define CLAW_PANEL_PIN_RIGHT   21
#endif
#ifndef CLAW_PANEL_PIN_FRONT
#define CLAW_PANEL_PIN_FRONT   1
#endif
#ifndef CLAW_PANEL_PIN_BACK
#define CLAW_PANEL_PIN_BACK    22
#endif

#ifndef CLAW_ENDSTOP_X_1
#define CLAW_ENDSTOP_X_1 17
#endif
#ifndef CLAW_ENDSTOP_X_2
#define CLAW_ENDSTOP_X_2 21
#endif
#ifndef CLAW_ENDSTOP_Y_1
#define CLAW_ENDSTOP_Y_1 22
#endif
#ifndef CLAW_ENDSTOP_Y_2
#define CLAW_ENDSTOP_Y_2 3
#endif
#ifndef CLAW_ENDSTOP_Z_1
#define CLAW_ENDSTOP_Z_1 1
#endif


// Greifen/Loslassen kommt vom Potentiometer an SVP, nicht von Tastern.
// Muss ein ADC1-Pin sein (32, 33, 34, 35, 36, 39) — ADC2-Pins liefern
// bei aktivem WiFi keine gültigen Messwerte.
#ifndef CLAW_PANEL_PIN_POTENTIOMETER
#define CLAW_PANEL_PIN_POTENTIOMETER 36
#endif
// Rohwert ist 12 Bit (0–4095), 2048 ist die Mittelstellung.
#ifndef CLAW_PANEL_POTENTIOMETER_THRESHOLD
#define CLAW_PANEL_POTENTIOMETER_THRESHOLD 2048
#endif

// Motor-Shield-Verdrahtung — an tatsächliche Verdrahtung anpassen
#ifndef CLAW_MOTOR_SHIELD_A_I2C_ADDRESS
#define CLAW_MOTOR_SHIELD_A_I2C_ADDRESS 0x60
#endif
#ifndef CLAW_MOTOR_SHIELD_B_I2C_ADDRESS
#define CLAW_MOTOR_SHIELD_B_I2C_ADDRESS 0x62
#endif
#ifndef CLAW_MOTOR_MAX_REVOLUTIONS_PER_MINUTE
#define CLAW_MOTOR_MAX_REVOLUTIONS_PER_MINUTE 120
#endif
// Beschleunigung in Prozentpunkten Geschwindigkeit pro Sekunde — 200 heisst
// z.B. von Stillstand auf volle Geschwindigkeit in 0.5s. An tatsächliche
// Mechanik/Gewicht der Klaue anpassen.
#ifndef CLAW_MOTOR_ACCELERATION_PERCENT_PER_SECOND
#define CLAW_MOTOR_ACCELERATION_PERCENT_PER_SECOND 500
#endif
#ifndef CLAW_CLAW_SERVO_PIN
#define CLAW_CLAW_SERVO_PIN 17
#endif
