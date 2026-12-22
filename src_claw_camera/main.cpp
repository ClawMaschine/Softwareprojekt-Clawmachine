// Kamera-Board (ESP32-CAM, AI-Thinker-Pinout).
//
// Zwei Wege zum Bild:
// - Einzelbilder unter http://<ip>/capture (Port 80). Die Spielerseite (second_page)
//   holt sie direkt hier ab, ohne den Python-Server ([camera] player_page_source).
//   Anfragen werden nacheinander bedient (ca. 50 ms pro Bild), mehrere Zuschauer
//   teilen sich also insgesamt rund 20 Bilder pro Sekunde.
// - MJPEG-Stream unter http://<ip>:81/stream, immer nur für EINEN Zuschauer: der
//   Stream belegt den Task seines Servers, solange er läuft.
//
// Die IP ist fest (CLAW_CAMERA_STATIC_IP aus [camera] esp32_static_ip), damit die
// Spielerseite die Kamera ohne Umweg findet. "" = DHCP.
//
// Auf niedrige Latenz ausgelegt:
// - Die Kamera kodiert JPEG in Hardware, auf dem ESP wird nichts umgerechnet.
// - Zwei Bildpuffer + CAMERA_GRAB_LATEST: es wird immer das neueste fertige Bild
//   verschickt, nie ein veraltetes aus einer Warteschlange.
// - WiFi-Energiesparmodus aus: mit Power-Save kommen sonst 100-300 ms dazu.
// - TCP_NODELAY auf jedem Stream-Socket: ohne das kann der kleine Rest eines
//   Frames auf das ACK des vorherigen Pakets warten (Nagle + Delayed ACK).
//
// Über MQTT meldet das Board seine Stream-URL auf clawmachine/<client-id>/stream_url,
// damit der Server die (per DHCP vergebene) IP nicht fest konfiguriert braucht.
//
// Testmodus (CLAW_CAMERA_IS_ACCESS_POINT_MODE=1, Environment claw_camera_access_point):
// Das Board öffnet ein eigenes WLAN statt sich mit dem Hotspot zu verbinden, ohne
// MQTT und OTA. Handy mit dem WLAN verbinden und http://192.168.4.1/ öffnen
// (Testseite auf Port 80, Stream auf Port 81).

#include <Arduino.h>
#include <WiFi.h>
#include <esp_camera.h>
#include <esp_http_server.h>
#include <esp_wifi.h>
#include <lwip/sockets.h>

#include "claw_mqtt_connection.h"
#include "claw_ota_updater.h"
#include "firmware_config.h"

// ─── Einstellungen (per build_flags in platformio.ini überschreibbar) ────────

// FRAMESIZE_QVGA (320x240), FRAMESIZE_VGA (640x480), FRAMESIZE_SVGA (800x600) ...
// Alles über VGA bremst den WLAN-Durchsatz und damit die Bildrate deutlich.
#ifndef CLAW_CAMERA_FRAME_SIZE
#define CLAW_CAMERA_FRAME_SIZE FRAMESIZE_VGA
#endif

// 0-63, KLEINERE Zahl = bessere Qualität = größere JPEGs. 12-20 ist ein guter Bereich.
#ifndef CLAW_CAMERA_JPEG_QUALITY
#define CLAW_CAMERA_JPEG_QUALITY 15
#endif

#ifndef CLAW_CAMERA_IS_ACCESS_POINT_MODE
#define CLAW_CAMERA_IS_ACCESS_POINT_MODE 0
#endif
#ifndef CLAW_CAMERA_ACCESS_POINT_SSID
#define CLAW_CAMERA_ACCESS_POINT_SSID "claw_camera_test"
#endif
// WPA2 verlangt mindestens 8 Zeichen.
#ifndef CLAW_CAMERA_ACCESS_POINT_PASSWORD
#define CLAW_CAMERA_ACCESS_POINT_PASSWORD "clawcamera"
#endif

// Port des MJPEG-Streams (/stream), den der Python-Server abholt.
#ifndef CLAW_CAMERA_HTTP_PORT
#define CLAW_CAMERA_HTTP_PORT 81
#endif
// Port der Testseite (/) und des Einzelbilds (/capture).
#ifndef CLAW_CAMERA_PAGE_HTTP_PORT
#define CLAW_CAMERA_PAGE_HTTP_PORT 80
#endif

// Gleichzeitig offene Verbindungen: jeder Zuschauer der Spielerseite hält eine
// Keep-Alive-Verbindung auf Port 80. lwIP hat insgesamt nur 16 Sockets (MQTT,
// OTA und die Server selbst brauchen auch welche), daher Stream-Server klein.
// Mehr Zuschauer gehen trotzdem: lru_purge schließt dann die älteste Verbindung,
// deren Browser sich beim nächsten Bild einfach neu verbindet.
#ifndef CLAW_CAMERA_PAGE_MAXIMUM_OPEN_SOCKETS
#define CLAW_CAMERA_PAGE_MAXIMUM_OPEN_SOCKETS 8
#endif
#ifndef CLAW_CAMERA_STREAM_MAXIMUM_OPEN_SOCKETS
#define CLAW_CAMERA_STREAM_MAXIMUM_OPEN_SOCKETS 2
#endif

// Takt der Kamera (XCLK). 20 MHz = Standard; weniger Takt = weniger Bilder pro Sekunde
// vom Sensor, kann aber Störungen des eigenen WLANs verringern (zur Laufzeit per
// /diagnose änderbar, siehe handleDiagnosisRequest()).
#ifndef CLAW_CAMERA_XCLK_FREQUENCY_HZ
#define CLAW_CAMERA_XCLK_FREQUENCY_HZ 20000000
#endif

// Bild drehen, je nachdem wie die Kamera in der Maschine montiert ist.
#ifndef CLAW_CAMERA_IS_VERTICALLY_FLIPPED
#define CLAW_CAMERA_IS_VERTICALLY_FLIPPED 0
#endif
#ifndef CLAW_CAMERA_IS_HORIZONTALLY_MIRRORED
#define CLAW_CAMERA_IS_HORIZONTALLY_MIRRORED 0
#endif

// ─── Pinbelegung AI-Thinker ESP32-CAM ────────────────────────────────────────

static constexpr int cameraPowerDownPin = 32;
static constexpr int cameraResetPin = -1;
static constexpr int cameraExternalClockPin = 0;
static constexpr int cameraSccbDataPin = 26;
static constexpr int cameraSccbClockPin = 27;
static constexpr int cameraDataPinY9 = 35;
static constexpr int cameraDataPinY8 = 34;
static constexpr int cameraDataPinY7 = 39;
static constexpr int cameraDataPinY6 = 36;
static constexpr int cameraDataPinY5 = 21;
static constexpr int cameraDataPinY4 = 19;
static constexpr int cameraDataPinY3 = 18;
static constexpr int cameraDataPinY2 = 5;
static constexpr int cameraVerticalSyncPin = 25;
static constexpr int cameraHorizontalReferencePin = 23;
static constexpr int cameraPixelClockPin = 22;

// ─── MQTT ────────────────────────────────────────────────────────────────────

static constexpr unsigned long STREAM_URL_PUBLISH_INTERVAL_MILLISECONDS = 10000;

ClawMqttConnection cameraConnection(
    CLAW_CLIENT_WIFI_SSID,
    CLAW_CLIENT_WIFI_PASSWORD,
    CLAW_MQTT_BROKER_HOST,
    CLAW_MQTT_BROKER_PORT,
    CLAW_CAMERA_CLIENT_ID,
    CLAW_MQTT_USER_USERNAME,
    CLAW_MQTT_USER_PASSWORD,
    CLAW_CONNECTION_RETRY_INTERVAL_MS);

ClawOtaUpdater otaUpdater(
    cameraConnection,
    CLAW_CAMERA_CLIENT_ID,
    CLAW_MQTT_BROKER_HOST);

const String streamUrlTopic = String("clawmachine/") + CLAW_CAMERA_CLIENT_ID + "/stream_url";

httpd_handle_t streamServer = nullptr;
httpd_handle_t pageServer = nullptr;
bool isCameraReady = false;
bool hasDisabledWifiSleep = false;
unsigned long lastStreamUrlPublishMilliseconds = 0;
bool wasMqttConnected = false;

// ─── Kamera ──────────────────────────────────────────────────────────────────

int currentXclkFrequencyHz = CLAW_CAMERA_XCLK_FREQUENCY_HZ;

bool initializeCamera()
{
  camera_config_t cameraConfiguration = {};
  cameraConfiguration.pin_pwdn = cameraPowerDownPin;
  cameraConfiguration.pin_reset = cameraResetPin;
  cameraConfiguration.pin_xclk = cameraExternalClockPin;
  cameraConfiguration.pin_sccb_sda = cameraSccbDataPin;
  cameraConfiguration.pin_sccb_scl = cameraSccbClockPin;
  cameraConfiguration.pin_d7 = cameraDataPinY9;
  cameraConfiguration.pin_d6 = cameraDataPinY8;
  cameraConfiguration.pin_d5 = cameraDataPinY7;
  cameraConfiguration.pin_d4 = cameraDataPinY6;
  cameraConfiguration.pin_d3 = cameraDataPinY5;
  cameraConfiguration.pin_d2 = cameraDataPinY4;
  cameraConfiguration.pin_d1 = cameraDataPinY3;
  cameraConfiguration.pin_d0 = cameraDataPinY2;
  cameraConfiguration.pin_vsync = cameraVerticalSyncPin;
  cameraConfiguration.pin_href = cameraHorizontalReferencePin;
  cameraConfiguration.pin_pclk = cameraPixelClockPin;
  cameraConfiguration.xclk_freq_hz = currentXclkFrequencyHz;
  cameraConfiguration.ledc_timer = LEDC_TIMER_0;
  cameraConfiguration.ledc_channel = LEDC_CHANNEL_0;
  cameraConfiguration.pixel_format = PIXFORMAT_JPEG;
  cameraConfiguration.frame_size = CLAW_CAMERA_FRAME_SIZE;
  cameraConfiguration.jpeg_quality = CLAW_CAMERA_JPEG_QUALITY;

  if (psramFound()) {
    // Zwei Puffer: einer wird verschickt, in den anderen schreibt die Kamera schon
    // das nächste Bild. GRAB_LATEST verwirft ältere Bilder statt sie aufzustauen.
    cameraConfiguration.fb_count = 2;
    cameraConfiguration.fb_location = CAMERA_FB_IN_PSRAM;
    cameraConfiguration.grab_mode = CAMERA_GRAB_LATEST;
  } else {
    Serial.println("[CAMERA] Kein PSRAM gefunden — nur ein Puffer, Auflösung auf QVGA begrenzt");
    cameraConfiguration.fb_count = 1;
    cameraConfiguration.fb_location = CAMERA_FB_IN_DRAM;
    cameraConfiguration.grab_mode = CAMERA_GRAB_WHEN_EMPTY;
    cameraConfiguration.frame_size = FRAMESIZE_QVGA;
  }

  const esp_err_t initializationResult = esp_camera_init(&cameraConfiguration);
  if (initializationResult != ESP_OK) {
    Serial.printf("[CAMERA] esp_camera_init fehlgeschlagen: 0x%x\n", initializationResult);
    return false;
  }

  sensor_t *cameraSensor = esp_camera_sensor_get();
  cameraSensor->set_vflip(cameraSensor, CLAW_CAMERA_IS_VERTICALLY_FLIPPED);
  cameraSensor->set_hmirror(cameraSensor, CLAW_CAMERA_IS_HORIZONTALLY_MIRRORED);
  return true;
}

// ─── HTTP-Stream ─────────────────────────────────────────────────────────────

static constexpr const char *STREAM_BOUNDARY = "clawcameraframe";
static constexpr unsigned long STREAM_STATISTICS_INTERVAL_MILLISECONDS = 3000;

// Wird für jede neue TCP-Verbindung aufgerufen.
esp_err_t disableNagleOnNewSocket(httpd_handle_t, int socketDescriptor)
{
  const int isNoDelayEnabled = 1;
  setsockopt(socketDescriptor, IPPROTO_TCP, TCP_NODELAY, &isNoDelayEnabled, sizeof(isNoDelayEnabled));
  return ESP_OK;
}

esp_err_t handleStreamRequest(httpd_req_t *request)
{
  if (!isCameraReady) {
    httpd_resp_set_status(request, "503 Service Unavailable");
    return httpd_resp_sendstr(request, "Kamera nicht initialisiert, siehe serieller Monitor");
  }

  char contentType[64];
  snprintf(contentType, sizeof(contentType), "multipart/x-mixed-replace;boundary=%s", STREAM_BOUNDARY);
  httpd_resp_set_type(request, contentType);
  httpd_resp_set_hdr(request, "Cache-Control", "no-store");
  httpd_resp_set_hdr(request, "Access-Control-Allow-Origin", "*");

  Serial.println("[CAMERA] Stream-Client verbunden");
  char partHeader[96];
  char boundaryLine[32];
  const int boundaryLineLength = snprintf(boundaryLine, sizeof(boundaryLine), "\r\n--%s\r\n", STREAM_BOUNDARY);
  uint8_t consecutiveMissingFrameCount = 0;

  // Messwerte für den seriellen Monitor, alle STREAM_STATISTICS_INTERVAL_MILLISECONDS
  unsigned long statisticsStartMilliseconds = millis();
  uint32_t statisticsFrameCount = 0;
  uint32_t statisticsByteCount = 0;
  uint32_t statisticsSendMilliseconds = 0;

  // Erste Boundary vor dem ersten Bild (das führende CRLF ist für Clients ohne Belang).
  if (httpd_resp_send_chunk(request, boundaryLine, boundaryLineLength) != ESP_OK) {
    return ESP_FAIL;
  }

  // Läuft im Task des Stream-Servers und blockiert ihn, solange der Client
  // zusieht. Deshalb liegen Testseite und Einzelbild auf einem eigenen Server.
  while (true) {
    camera_fb_t *frameBuffer = esp_camera_fb_get();
    if (frameBuffer == nullptr) {
      Serial.println("[CAMERA] Kein Bild von der Kamera");
      if (++consecutiveMissingFrameCount >= 50) {
        return ESP_FAIL;
      }
      delay(10);
      continue;
    }
    consecutiveMissingFrameCount = 0;

    // Header + JPEG + Boundary. Die Boundary muss direkt NACH dem Bild kommen:
    // Browser zeigen ein Bild erst an, wenn die nächste Boundary eingetroffen ist.
    // Ginge sie erst mit dem nächsten Bild raus, hinge jedes Bild ein Bild hinterher.
    const int partHeaderLength = snprintf(
        partHeader, sizeof(partHeader),
        "Content-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n",
        static_cast<unsigned>(frameBuffer->len));

    const unsigned long sendStartMilliseconds = millis();
    esp_err_t sendResult = httpd_resp_send_chunk(request, partHeader, partHeaderLength);
    if (sendResult == ESP_OK) {
      sendResult = httpd_resp_send_chunk(
          request, reinterpret_cast<const char *>(frameBuffer->buf), frameBuffer->len);
    }
    if (sendResult == ESP_OK) {
      sendResult = httpd_resp_send_chunk(request, boundaryLine, boundaryLineLength);
    }
    statisticsSendMilliseconds += millis() - sendStartMilliseconds;
    statisticsByteCount += frameBuffer->len;
    statisticsFrameCount++;
    esp_camera_fb_return(frameBuffer);

    if (sendResult != ESP_OK) {
      Serial.println("[CAMERA] Stream-Client getrennt");
      return sendResult;
    }

    const unsigned long statisticsElapsedMilliseconds = millis() - statisticsStartMilliseconds;
    if (statisticsElapsedMilliseconds >= STREAM_STATISTICS_INTERVAL_MILLISECONDS) {
      // Signalstärke zum Hotspot: unter etwa -75 dBm bricht der Durchsatz ein (im
      // Testmodus ist das Board selbst der Access Point, dort gibt es keinen Wert).
      const int signalStrengthDbm = WiFi.getMode() == WIFI_STA ? WiFi.RSSI() : 0;
      Serial.printf(
          "[CAMERA] %.1f fps, %u KB/Bild, %u ms Senden/Bild, %.0f KB/s, Signal %d dBm\n",
          statisticsFrameCount * 1000.0f / statisticsElapsedMilliseconds,
          static_cast<unsigned>(statisticsByteCount / statisticsFrameCount / 1024),
          static_cast<unsigned>(statisticsSendMilliseconds / statisticsFrameCount),
          statisticsByteCount / 1.024f / statisticsElapsedMilliseconds,
          signalStrengthDbm);
      statisticsStartMilliseconds = millis();
      statisticsFrameCount = 0;
      statisticsByteCount = 0;
      statisticsSendMilliseconds = 0;
    }
  }
}

// Testseite (Port 80): zeigt den Stream von Port 81 im Browser an, z.B. auf dem Handy.
// Ohne JavaScript, damit sie auch in eingeschränkten Browsern läuft: die Stream-URL
// wird hier aus dem Host-Header der Anfrage gebaut.
esp_err_t handleIndexRequest(httpd_req_t *request)
{
  char requestedHost[64] = "";
  if (httpd_req_get_hdr_value_str(request, "Host", requestedHost, sizeof(requestedHost)) != ESP_OK) {
    strncpy(requestedHost, WiFi.getMode() == WIFI_AP ? WiFi.softAPIP().toString().c_str()
                                                     : WiFi.localIP().toString().c_str(),
            sizeof(requestedHost) - 1);
  }
  char *portSeparator = strchr(requestedHost, ':');
  if (portSeparator != nullptr) {
    *portSeparator = '\0';
  }

  char page[1024];
  if (isCameraReady) {
    snprintf(page, sizeof(page),
             "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
             "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
             "<title>Claw Camera</title>"
             "<style>body{margin:0;background:#000;color:#ccc;font-family:sans-serif}"
             "img{width:100%%;height:auto;display:block}p{padding:8px;margin:0}</style>"
             "</head><body><img src=\"http://%s:%d/stream\" alt=\"Kamera-Stream\">"
             "<p>Stream: http://%s:%d/stream &middot; Einzelbild: <a href=\"/capture\">/capture</a></p>"
             "</body></html>",
             requestedHost, CLAW_CAMERA_HTTP_PORT, requestedHost, CLAW_CAMERA_HTTP_PORT);
  } else {
    snprintf(page, sizeof(page),
             "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
             "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
             "<title>Claw Camera</title></head><body>"
             "<h1>Kamera nicht initialisiert</h1>"
             "<p>esp_camera_init ist fehlgeschlagen. Häufige Ursachen: Flachbandkabel der "
             "Kamera nicht richtig eingerastet, zu schwache Stromversorgung (5&nbsp;V statt "
             "3,3&nbsp;V verwenden), anderes Board als AI-Thinker. Details im seriellen Monitor.</p>"
             "</body></html>");
  }
  httpd_resp_set_type(request, "text/html");
  return httpd_resp_send(request, page, HTTPD_RESP_USE_STRLEN);
}

esp_err_t handleCaptureRequest(httpd_req_t *request)
{
  if (!isCameraReady) {
    httpd_resp_set_status(request, "503 Service Unavailable");
    return httpd_resp_sendstr(request, "Kamera nicht initialisiert");
  }
  camera_fb_t *frameBuffer = esp_camera_fb_get();
  if (frameBuffer == nullptr) {
    httpd_resp_send_500(request);
    return ESP_FAIL;
  }
  httpd_resp_set_type(request, "image/jpeg");
  httpd_resp_set_hdr(request, "Cache-Control", "no-store");
  const esp_err_t sendResult = httpd_resp_send(
      request, reinterpret_cast<const char *>(frameBuffer->buf), frameBuffer->len);
  esp_camera_fb_return(frameBuffer);
  return sendResult;
}

// ─── Diagnose: WLAN-Durchsatz und Funkstörungen eingrenzen ───────────────────

// Reiner WLAN/TCP-Durchsatz ohne Kamera: /speedtest?kb=512 schickt so viele KB
// Füllbytes. Ist das schnell, /stream aber langsam, bremst die Kamera den Funk.
esp_err_t handleSpeedTestRequest(httpd_req_t *request)
{
  static char fillBuffer[4096];
  memset(fillBuffer, 'x', sizeof(fillBuffer));

  int kilobyteCount = 512;
  char query[64];
  char value[16];
  if (httpd_req_get_url_query_str(request, query, sizeof(query)) == ESP_OK &&
      httpd_query_key_value(query, "kb", value, sizeof(value)) == ESP_OK) {
    kilobyteCount = constrain(atoi(value), 1, 8192);
  }

  httpd_resp_set_type(request, "application/octet-stream");
  httpd_resp_set_hdr(request, "Cache-Control", "no-store");
  const unsigned long startMilliseconds = millis();
  for (int sentKilobytes = 0; sentKilobytes < kilobyteCount; sentKilobytes += 4) {
    if (httpd_resp_send_chunk(request, fillBuffer, sizeof(fillBuffer)) != ESP_OK) {
      return ESP_FAIL;
    }
  }
  const unsigned long elapsedMilliseconds = max(1UL, millis() - startMilliseconds);
  Serial.printf("[CAMERA] Speedtest: %d KB in %lu ms = %lu KB/s, Signal %d dBm\n",
                kilobyteCount, elapsedMilliseconds, kilobyteCount * 1000UL / elapsedMilliseconds, WiFi.RSSI());
  return httpd_resp_send_chunk(request, nullptr, 0);
}

// Zur Laufzeit umschalten, ohne neu zu flashen (gilt bis zum nächsten Neustart):
//   /diagnose                    nur Zustand anzeigen
//   /diagnose?camera=off|on      Kamera ganz abschalten (kein XCLK, kein DMA) bzw. wieder an
//   /diagnose?xclk_mhz=10        Kamera mit anderem Takt neu starten
//   /diagnose?tx_power_dbm=8.5   WLAN-Sendeleistung (2..19.5); weniger = weniger
//                                Stromspitzen, falls die Versorgung beim Senden einbricht
esp_err_t handleDiagnosisRequest(httpd_req_t *request)
{
  char query[96] = "";
  char value[16];
  httpd_req_get_url_query_str(request, query, sizeof(query));

  if (httpd_query_key_value(query, "tx_power_dbm", value, sizeof(value)) == ESP_OK) {
    const float transmitPowerDbm = constrain(atof(value), 2.0f, 19.5f);
    // wifi_power_t zählt in Viertel-dBm
    WiFi.setTxPower(static_cast<wifi_power_t>(lroundf(transmitPowerDbm * 4)));
  }

  bool shouldRestartCamera = false;
  bool shouldCameraRun = isCameraReady;
  if (httpd_query_key_value(query, "xclk_mhz", value, sizeof(value)) == ESP_OK) {
    currentXclkFrequencyHz = constrain(atoi(value), 1, 24) * 1000000;
    shouldRestartCamera = true;
    shouldCameraRun = true;
  }
  if (httpd_query_key_value(query, "camera", value, sizeof(value)) == ESP_OK) {
    shouldCameraRun = strcmp(value, "on") == 0;
    shouldRestartCamera = shouldRestartCamera || shouldCameraRun != isCameraReady;
  }
  if (shouldRestartCamera) {
    if (isCameraReady) {
      isCameraReady = false;
      delay(200);  // laufenden Stream sein aktuelles Bild zurückgeben lassen
      esp_camera_deinit();
    }
    if (shouldCameraRun) {
      isCameraReady = initializeCamera();
    }
  }

  char response[256];
  snprintf(response, sizeof(response),
           "camera=%s xclk_mhz=%d tx_power_dbm=%.2f rssi_dbm=%d free_heap=%u\n",
           isCameraReady ? "on" : "off", currentXclkFrequencyHz / 1000000,
           WiFi.getTxPower() / 4.0f, WiFi.RSSI(), static_cast<unsigned>(ESP.getFreeHeap()));
  Serial.printf("[CAMERA] Diagnose: %s", response);
  httpd_resp_set_type(request, "text/plain");
  return httpd_resp_sendstr(request, response);
}

// Zwei getrennte Server (wie im CameraWebServer-Beispiel von Espressif): jeder
// esp_http_server bearbeitet Anfragen nacheinander in einem einzigen Task. Ein
// laufender Stream würde sonst alle anderen Anfragen bis zum Verbindungsende blockieren.
void startHttpServers()
{
  httpd_config_t pageServerConfiguration = HTTPD_DEFAULT_CONFIG();
  pageServerConfiguration.server_port = CLAW_CAMERA_PAGE_HTTP_PORT;
  pageServerConfiguration.ctrl_port = 32768;
  pageServerConfiguration.lru_purge_enable = true;
  pageServerConfiguration.max_open_sockets = CLAW_CAMERA_PAGE_MAXIMUM_OPEN_SOCKETS;

  if (httpd_start(&pageServer, &pageServerConfiguration) == ESP_OK) {
    const httpd_uri_t indexRoute = {"/", HTTP_GET, handleIndexRequest, nullptr};
    const httpd_uri_t captureRoute = {"/capture", HTTP_GET, handleCaptureRequest, nullptr};
    httpd_register_uri_handler(pageServer, &indexRoute);
    httpd_register_uri_handler(pageServer, &captureRoute);
    const httpd_uri_t speedTestRoute = {"/speedtest", HTTP_GET, handleSpeedTestRequest, nullptr};
    const httpd_uri_t diagnosisRoute = {"/diagnose", HTTP_GET, handleDiagnosisRequest, nullptr};
    httpd_register_uri_handler(pageServer, &speedTestRoute);
    httpd_register_uri_handler(pageServer, &diagnosisRoute);
    Serial.printf("[CAMERA] Testseite auf Port %d\n", CLAW_CAMERA_PAGE_HTTP_PORT);
  } else {
    Serial.println("[CAMERA] HTTP-Server für die Testseite konnte nicht gestartet werden");
  }

  httpd_config_t streamServerConfiguration = HTTPD_DEFAULT_CONFIG();
  streamServerConfiguration.server_port = CLAW_CAMERA_HTTP_PORT;
  streamServerConfiguration.ctrl_port = 32769;
  streamServerConfiguration.open_fn = disableNagleOnNewSocket;
  // Neue Verbindungen verdrängen die älteste, falls der Server nach einem
  // Neustart neu verbindet, bevor die alte Verbindung als tot erkannt wurde.
  streamServerConfiguration.lru_purge_enable = true;
  streamServerConfiguration.max_open_sockets = CLAW_CAMERA_STREAM_MAXIMUM_OPEN_SOCKETS;

  if (httpd_start(&streamServer, &streamServerConfiguration) == ESP_OK) {
    const httpd_uri_t streamRoute = {"/stream", HTTP_GET, handleStreamRequest, nullptr};
    // Wer wie zuerst beschrieben http://<ip>:81/ öffnet, landet auch auf der Testseite
    // (funktioniert nur, solange gerade kein Stream läuft).
    const httpd_uri_t indexRoute = {"/", HTTP_GET, handleIndexRequest, nullptr};
    httpd_register_uri_handler(streamServer, &streamRoute);
    httpd_register_uri_handler(streamServer, &indexRoute);
    Serial.printf("[CAMERA] Stream auf Port %d (/stream)\n", CLAW_CAMERA_HTTP_PORT);
  } else {
    Serial.println("[CAMERA] HTTP-Server für den Stream konnte nicht gestartet werden");
  }
}

// ─── Feste IP ────────────────────────────────────────────────────────────────

// Vor dem ersten WiFi.begin() aufrufen (passiert in maintainConnection()).
// WiFi.config() startet das STA-Interface selbst und schaltet DHCP ab.
void configureStaticIpAddress()
{
  const char *staticIpText = CLAW_CAMERA_STATIC_IP;
  if (staticIpText[0] == '\0') {
    Serial.println("[CAMERA] IP per DHCP");
    return;
  }

  IPAddress staticIp;
  IPAddress gatewayIp;
  if (!staticIp.fromString(staticIpText) || !gatewayIp.fromString(CLAW_HOTSPOT_GATEWAY_IP)) {
    Serial.printf("[CAMERA] Ungültige IP in firmware_config.h (%s / %s) — nutze DHCP\n",
                  staticIpText, CLAW_HOTSPOT_GATEWAY_IP);
    return;
  }
  const uint32_t subnetMaskBits =
      CLAW_HOTSPOT_PREFIX_LENGTH == 0 ? 0 : 0xFFFFFFFFu << (32 - CLAW_HOTSPOT_PREFIX_LENGTH);
  const IPAddress subnetMask(subnetMaskBits >> 24, (subnetMaskBits >> 16) & 0xFF,
                             (subnetMaskBits >> 8) & 0xFF, subnetMaskBits & 0xFF);

  // DNS = Server (captive-dns); die Kamera selbst löst keine Namen auf.
  if (WiFi.config(staticIp, gatewayIp, subnetMask, gatewayIp)) {
    Serial.printf("[CAMERA] Feste IP %s (Gateway %s)\n", staticIpText, CLAW_HOTSPOT_GATEWAY_IP);
  } else {
    Serial.println("[CAMERA] WiFi.config fehlgeschlagen — nutze DHCP");
  }
}

// ─── Stream-URL per MQTT melden ──────────────────────────────────────────────

String buildStreamUrl()
{
  return "http://" + WiFi.localIP().toString() + ":" + String(CLAW_CAMERA_HTTP_PORT) + "/stream";
}

void publishStreamUrlIfDue()
{
  const bool isMqttConnected = cameraConnection.isMqttConnected();
  const bool hasJustConnected = isMqttConnected && !wasMqttConnected;
  wasMqttConnected = isMqttConnected;
  if (!isMqttConnected || !isCameraReady) {
    return;
  }

  // Sofort nach dem (Wieder-)Verbinden und danach regelmäßig, damit ein neu
  // gestarteter Server die URL spätestens nach diesem Intervall kennt.
  const unsigned long now = millis();
  if (!hasJustConnected && now - lastStreamUrlPublishMilliseconds < STREAM_URL_PUBLISH_INTERVAL_MILLISECONDS) {
    return;
  }
  lastStreamUrlPublishMilliseconds = now;
  cameraConnection.publish(streamUrlTopic.c_str(), buildStreamUrl().c_str());
}

void disableWifiSleepOnceConnected()
{
  if (hasDisabledWifiSleep || WiFi.status() != WL_CONNECTED) {
    return;
  }
  WiFi.setSleep(false);
  hasDisabledWifiSleep = true;
  Serial.printf("[CAMERA] WLAN verbunden, Stream: %s\n", buildStreamUrl().c_str());
}

void onMqttMessage(char *topic, uint8_t *payload, unsigned int length)
{
  const String message(reinterpret_cast<const char *>(payload), length);
  otaUpdater.handleMessage(topic, message);
}

// Für das OTA-Rollback: neue Firmware gilt nur als gut, wenn die Kamera läuft.
bool isCameraWorking()
{
  return isCameraReady;
}

void stopStreamBeforeUpdate()
{
  if (streamServer != nullptr) {
    httpd_stop(streamServer);
    streamServer = nullptr;
  }
  if (pageServer != nullptr) {
    httpd_stop(pageServer);
    pageServer = nullptr;
  }
}

void setup()
{
  Serial.begin(115200);
  delay(200);
  Serial.println();
  Serial.printf("[CAMERA] Client ID: %s\n", CLAW_CAMERA_CLIENT_ID);
  Serial.printf("[CAMERA] WiFi SSID: %s\n", CLAW_CLIENT_WIFI_SSID);
  Serial.printf("[CAMERA] MQTT Broker: %s:%d\n", CLAW_MQTT_BROKER_HOST, CLAW_MQTT_BROKER_PORT);

  Serial.printf("[CAMERA] PSRAM: %s\n", psramFound() ? "gefunden" : "NICHT gefunden");
  isCameraReady = initializeCamera();
  if (isCameraReady) {
    Serial.println("[CAMERA] Kamera initialisiert");
  } else {
    Serial.println("[CAMERA] Kamera NICHT initialisiert — Testseite zeigt nur den Fehler");
  }

#if CLAW_CAMERA_IS_ACCESS_POINT_MODE
  WiFi.mode(WIFI_AP);
  WiFi.softAP(CLAW_CAMERA_ACCESS_POINT_SSID, CLAW_CAMERA_ACCESS_POINT_PASSWORD);
  WiFi.setSleep(false);
  Serial.printf("[CAMERA] Testmodus: eigenes WLAN '%s', Passwort '%s'\n",
                CLAW_CAMERA_ACCESS_POINT_SSID, CLAW_CAMERA_ACCESS_POINT_PASSWORD);
  Serial.printf("[CAMERA] Im Browser öffnen: http://%s/\n", WiFi.softAPIP().toString().c_str());
#else
  cameraConnection.setMessageCallback(onMqttMessage);
  cameraConnection.begin();
  configureStaticIpAddress();
  WiFi.setSleep(false);
  otaUpdater.setHealthCheck(isCameraWorking);
  otaUpdater.setBeforeUpdateCallback(stopStreamBeforeUpdate);
  otaUpdater.begin();
#endif

  // Die HTTP-Server lauschen schon, bevor WLAN steht, und sind dann sofort
  // erreichbar. Auch ohne Kamera, damit die Testseite den Fehler anzeigen kann.
  startHttpServers();
}

#if CLAW_CAMERA_IS_ACCESS_POINT_MODE
// Signalstärke der verbundenen Geräte (Handy) — unter etwa -75 dBm wird der
// Durchsatz sehr klein. Typische Ursache bei der ESP32-CAM: Board ist auf die
// externe Antenne (IPEX-Buchse) gelötet, aber keine Antenne aufgesteckt.
void printConnectedStationSignalStrength()
{
  wifi_sta_list_t stationList = {};
  if (esp_wifi_ap_get_sta_list(&stationList) != ESP_OK || stationList.num == 0) {
    return;
  }
  for (int stationIndex = 0; stationIndex < stationList.num; stationIndex++) {
    const wifi_sta_info_t &station = stationList.sta[stationIndex];
    Serial.printf("[CAMERA] Gerät %02X:%02X:%02X:%02X:%02X:%02X Signal %d dBm\n",
                  station.mac[0], station.mac[1], station.mac[2],
                  station.mac[3], station.mac[4], station.mac[5], station.rssi);
  }
}
#endif

void loop()
{
#if CLAW_CAMERA_IS_ACCESS_POINT_MODE
  // Im Testmodus läuft alles im Task des HTTP-Servers, hier nur Diagnose.
  printConnectedStationSignalStrength();
  delay(3000);
#else
  cameraConnection.maintainConnection();
  disableWifiSleepOnceConnected();
  publishStreamUrlIfDue();
  otaUpdater.maintain();
  delay(10);
#endif
}
