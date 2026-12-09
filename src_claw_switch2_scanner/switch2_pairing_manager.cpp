#include "switch2_pairing_manager.h"

#include <Arduino.h>
#include <Preferences.h>
#include <nvs.h>
#include <stdlib.h>
#include <string.h>

// Fuer die gespeicherte Kopplung wird der NimBLE-Host direkt angesprochen:
// die Arduino-Huelle bietet kein Einspielen eines fremd ausgehandelten LTK.
#include "nimble/nimble/host/include/host/ble_gap.h"
#include "nimble/nimble/host/include/host/ble_store.h"

#include "switch2_command_channel.h"
#include "switch2_protocol.h"

// --- Gespeicherte Kopplungen ------------------------------------------------
//
// Der LTK muss einen Neustart ueberleben, sonst waere das Pairing nach jedem
// Reset wertlos. Abgelegt wird er unter der Adresse des Controllers, damit
// beide Joy-Cons nebeneinander passen.

static Preferences pairingStorage;

static constexpr const char *PAIRING_STORAGE_NAMESPACE = "switch2";

// Die Arduino-Preferences-API kann Schluessel nicht aufzaehlen. Frueher wurde
// deshalb eine eigene Adressliste unter "_paired" mitgefuehrt - und genau die
// lief auseinander: fehlte die Liste, waehrend ein LTK noch im Namensraum
// stand, meldete 'k' "keine gespeicherte Kopplung", der Scan dagegen "wir
// haben seinen Schluessel", und 'x' hat den verwaisten Schluessel nie
// angefasst, weil es nur die gelisteten Adressen loeschte. Der Schluessel
// blieb damit fuer immer liegen.
//
// Die darunterliegende NVS-Schnittstelle kann aufzaehlen. Damit ist die Liste
// ueberfluessig: gespeichert ist genau das, was im Namensraum steht, und beide
// Ansichten koennen nicht mehr voneinander abweichen.
static constexpr size_t MAXIMUM_STORED_PAIRINGS = 4;

// Ein nur lesender Preferences-Zugriff auf einen Namensraum, den es noch nicht
// gibt, scheitert mit "nvs_open failed: NOT_FOUND" - und die Arduino-Huelle
// protokolliert das selbst als Fehler. Da jeder Scan eines fremd gekoppelten
// Controllers nachsieht, ob wir ihn kennen, stand diese Zeile sonst dauernd im
// Log und sah nach einem Defekt aus. Einmal schreibend oeffnen legt den
// Namensraum an, danach ist Ruhe.
void beginPairingStorage()
{
  pairingStorage.begin(PAIRING_STORAGE_NAMESPACE, false);
  pairingStorage.end();
}

// NVS-Schluessel duerfen hoechstens 15 Zeichen lang sein. Die Adresse als
// Hexkette ohne Trenner braucht genau 12.
static void buildStorageKeyFromBytes(const uint8_t *addressBytes,
                                     char          *keyBuffer,
                                     size_t         keyBufferLength)
{
  snprintf(keyBuffer, keyBufferLength, "%02x%02x%02x%02x%02x%02x",
           addressBytes[5], addressBytes[4], addressBytes[3],
           addressBytes[2], addressBytes[1], addressBytes[0]);
}

static void buildStorageKey(const NimBLEAddress &address, char *keyBuffer, size_t keyBufferLength)
{
  buildStorageKeyFromBytes(address.getVal(), keyBuffer, keyBufferLength);
}

// Umkehrung von buildStorageKeyFromBytes: aus der Hexkette eines
// NVS-Schluessels die rohe Adresse zurueckgewinnen. Schluessel, die nicht
// diesem Muster folgen, gehoeren nicht uns und werden uebersprungen.
static bool parseAddressFromStorageKey(const char *storageKey, uint8_t *addressBytes)
{
  if (strlen(storageKey) != BLUETOOTH_ADDRESS_LENGTH * 2)
  {
    return false;
  }

  for (size_t i = 0; i < BLUETOOTH_ADDRESS_LENGTH; i++)
  {
    const char byteText[3] = {storageKey[i * 2], storageKey[i * 2 + 1], '\0'};
    char      *parseEnd    = nullptr;
    const unsigned long value = strtoul(byteText, &parseEnd, 16);
    if (parseEnd != byteText + 2)
    {
      return false;
    }
    // buildStorageKeyFromBytes schreibt die Adresse von hinten nach vorn.
    addressBytes[BLUETOOTH_ADDRESS_LENGTH - 1 - i] = static_cast<uint8_t>(value);
  }
  return true;
}

// Alle tatsaechlich gespeicherten Kopplungen einsammeln. buffer muss
// MAXIMUM_STORED_PAIRINGS Adressen aufnehmen koennen.
static size_t collectStoredPairingAddresses(uint8_t *buffer)
{
  size_t addressCount = 0;

  nvs_iterator_t iterator = nullptr;
  esp_err_t      result =
      nvs_entry_find("nvs", PAIRING_STORAGE_NAMESPACE, NVS_TYPE_BLOB, &iterator);

  while (result == ESP_OK && addressCount < MAXIMUM_STORED_PAIRINGS)
  {
    nvs_entry_info_t entryInfo;
    nvs_entry_info(iterator, &entryInfo);

    if (parseAddressFromStorageKey(entryInfo.key,
                                   &buffer[addressCount * BLUETOOTH_ADDRESS_LENGTH]))
    {
      addressCount++;
    }

    result = nvs_entry_next(&iterator);
  }

  nvs_release_iterator(iterator);
  return addressCount;
}

static void storeLongTermKey(const NimBLEAddress &address, const uint8_t *longTermKey)
{
  char storageKey[16];
  buildStorageKey(address, storageKey, sizeof(storageKey));

  pairingStorage.begin(PAIRING_STORAGE_NAMESPACE, false);
  const size_t written = pairingStorage.putBytes(storageKey, longTermKey, PAIRING_KEY_LENGTH);
  pairingStorage.end();

  Serial.printf("[PAIR]  LTK unter '%s' gespeichert (%u Byte).\n",
                storageKey, static_cast<unsigned>(written));
}

static bool loadLongTermKey(const NimBLEAddress &address, uint8_t *longTermKey)
{
  char storageKey[16];
  buildStorageKey(address, storageKey, sizeof(storageKey));

  pairingStorage.begin(PAIRING_STORAGE_NAMESPACE, true);
  // Erst fragen, ob der Schluessel ueberhaupt existiert. getBytes() auf einen
  // fehlenden Schluessel protokolliert die Arduino-Huelle selbst als Fehler
  // ("nvs_get_blob len fail ... NOT_FOUND"), und weil bei jedem Scan eines
  // fremd gekoppelten Controllers nachgesehen wird, stand diese Zeile sonst
  // dauernd im Log und sah nach einem Defekt aus. isKey() ist still.
  const bool   hasKey = pairingStorage.isKey(storageKey);
  const size_t read   = hasKey ? pairingStorage.getBytes(storageKey, longTermKey, PAIRING_KEY_LENGTH) : 0;
  pairingStorage.end();

  return read == PAIRING_KEY_LENGTH;
}

// --- Kopplungen abfragen, anzeigen, loeschen --------------------------------

bool hasStoredPairing(const NimBLEAddress &address)
{
  uint8_t longTermKey[PAIRING_KEY_LENGTH];
  return loadLongTermKey(address, longTermKey);
}

size_t listStoredPairings(char addressTexts[][PAIRING_ADDRESS_TEXT_LENGTH],
                          size_t maximumCount)
{
  uint8_t      addressList[MAXIMUM_STORED_PAIRINGS * BLUETOOTH_ADDRESS_LENGTH] = {0};
  const size_t addressCount = collectStoredPairingAddresses(addressList);

  size_t written = 0;
  for (size_t i = 0; i < addressCount && written < maximumCount; i++)
  {
    const uint8_t *addressBytes = &addressList[i * BLUETOOTH_ADDRESS_LENGTH];
    snprintf(addressTexts[written], PAIRING_ADDRESS_TEXT_LENGTH,
             "%02x:%02x:%02x:%02x:%02x:%02x",
             addressBytes[5], addressBytes[4], addressBytes[3],
             addressBytes[2], addressBytes[1], addressBytes[0]);
    written++;
  }
  return written;
}

// Gegenstueck zur Textausgabe oben. NimBLEAddress nimmt genau dieses Format
// entgegen, der Umweg ueber eigenes Parsen waere eine zweite Fehlerquelle.
bool forgetStoredPairingByText(const char *addressText)
{
  if (addressText == nullptr || strlen(addressText) != PAIRING_ADDRESS_TEXT_LENGTH - 1)
  {
    return false;
  }

  const NimBLEAddress address(std::string(addressText), BLE_ADDR_PUBLIC);
  forgetStoredPairing(address);
  return true;
}

void printStoredPairings()
{
  uint8_t      addressList[MAXIMUM_STORED_PAIRINGS * BLUETOOTH_ADDRESS_LENGTH] = {0};
  const size_t addressCount = collectStoredPairingAddresses(addressList);

  if (addressCount == 0)
  {
    Serial.println("[PAIR]  Keine gespeicherte Kopplung. Sync-Taste lang druecken,");
    Serial.println("[PAIR]  verbinden lassen und dann 'p' druecken.");
    return;
  }

  Serial.printf("[PAIR]  %u gespeicherte Kopplung(en):\n", static_cast<unsigned>(addressCount));
  for (size_t i = 0; i < addressCount; i++)
  {
    const uint8_t *addressBytes = &addressList[i * BLUETOOTH_ADDRESS_LENGTH];

    char storageKey[16];
    buildStorageKeyFromBytes(addressBytes, storageKey, sizeof(storageKey));

    uint8_t      longTermKey[PAIRING_KEY_LENGTH];
    pairingStorage.begin(PAIRING_STORAGE_NAMESPACE, true);
    // Auch hier isKey() zuerst, damit eine fehlende oder verkuerzte Ablage als
    // Hinweis erscheint und nicht als Fehlerzeile der Preferences-Huelle.
    const size_t keyLength =
        pairingStorage.isKey(storageKey)
            ? pairingStorage.getBytes(storageKey, longTermKey, PAIRING_KEY_LENGTH)
            : 0;
    pairingStorage.end();

    Serial.printf("[PAIR]    %02x:%02x:%02x:%02x:%02x:%02x  LTK %s\n",
                  addressBytes[5], addressBytes[4], addressBytes[3],
                  addressBytes[2], addressBytes[1], addressBytes[0],
                  keyLength == PAIRING_KEY_LENGTH ? "vorhanden" : "FEHLT");
  }
  Serial.println("[PAIR]  Diese Controller sollten sich auf einen Tastendruck melden.");

  // Der zweite Speicher: applyStoredPairing legt den LTK zusaetzlich in den
  // Schluesselspeicher von NimBLE. Ohne diese Zeile waere der unsichtbar -
  // und eine Abweichung zwischen beiden Zahlen ist genau die Spur, die man
  // bei einem Reconnect sucht, der nicht klappt.
  Serial.printf("[PAIR]  NimBLE haelt %d Bond(s) im eigenen Schluesselspeicher.\n",
                NimBLEDevice::getNumBonds());
}

void forgetStoredPairing(const NimBLEAddress &address)
{
  char storageKey[16];
  buildStorageKey(address, storageKey, sizeof(storageKey));

  pairingStorage.begin(PAIRING_STORAGE_NAMESPACE, false);
  // isKey() zuerst, sonst protokolliert die Preferences-Huelle ein NOT_FOUND
  // als Fehler - und aufgerufen wird das auch, wenn gar nichts gespeichert war.
  const bool didRemove = pairingStorage.isKey(storageKey) && pairingStorage.remove(storageKey);
  pairingStorage.end();

  // Der zweite Speicher: applyStoredPairing legt den LTK zusaetzlich bei
  // NimBLE ab. Bliebe er dort stehen, wuerde NimBLE bei der naechsten
  // Verbindung von selbst mit dem alten Schluessel verschluesseln.
  const bool didDeleteBond = NimBLEDevice::deleteBond(address);

  Serial.printf("[PAIR]  Kopplung zu %s verworfen (Speicher: %s, NimBLE-Bond: %s).\n",
                address.toString().c_str(),
                didRemove ? "geloescht" : "war leer",
                didDeleteBond ? "geloescht" : "war leer");
}

void clearStoredPairings()
{
  // Zuerst den Controllern sagen, dass sie uns vergessen sollen - danach ist
  // der Befehlskanal vielleicht nicht mehr erreichbar.
  for (size_t i = 0; i < MAXIMUM_CONTROLLER_SESSIONS; i++)
  {
    ControllerSession *session = &controllerSessions[i];
    if (session->isInUse && session->commandCharacteristic != nullptr)
    {
      clearControllerPairingInfo(session);
    }
  }

  uint8_t      addressList[MAXIMUM_STORED_PAIRINGS * BLUETOOTH_ADDRESS_LENGTH] = {0};
  const size_t addressCount = collectStoredPairingAddresses(addressList);

  // Den ganzen Namensraum leeren statt einzelne Schluessel: nur so verschwindet
  // auch, was die Aufzaehlung nicht als Adresse erkennt. 'x' soll heissen, dass
  // danach wirklich nichts mehr liegt.
  pairingStorage.begin(PAIRING_STORAGE_NAMESPACE, false);
  pairingStorage.clear();
  pairingStorage.end();

  Serial.printf("[PAIR]  %u Kopplung(en) aus unserem Speicher geloescht.\n",
                static_cast<unsigned>(addressCount));

  // Die wichtigste Stelle: applyStoredPairing schreibt den LTK ueber
  // ble_store_write_peer_sec/our_sec in den Schluesselspeicher von NimBLE.
  // Bleibt er dort stehen, versucht NimBLE bei einer spaeteren Verbindung mit
  // einem veralteten Schluessel zu verschluesseln - und der Controller trennt.
  // Unseren Namensraum zu leeren hat ohne das nur halb gewirkt.
  const int bondCount = NimBLEDevice::getNumBonds();
  if (NimBLEDevice::deleteAllBonds())
  {
    Serial.printf("[PAIR]  %d NimBLE-Bond(s) geloescht.\n", bondCount);
  }
  else
  {
    Serial.println("[PAIR]  ACHTUNG: NimBLE-Bonds konnten nicht geloescht werden.");
  }

  Serial.println("[PAIR]  Zum Wiederverbinden ist jetzt wieder der lange Sync-Druck");
  Serial.println("[PAIR]  und 'p' noetig.");
}

// --- Gespeicherte Kopplung nutzen -------------------------------------------
//
// ACHTUNG, das ist der einzige Teil dieser Firmware, der noch nicht am Geraet
// bestaetigt ist. Belegt ist nur: die Reconnect-Verbindung IST verschluesselt.
// In btle_joycon2_reconnect_encrypted.pcapng sind von 33 ATT-Zugriffen nur 16
// und von 709 Notifications nur 9 lesbar - der Rest liegt unter der
// Link-Layer-Verschluesselung.
//
// Nintendo handelt den Schluessel ueber die eigene Befehlsschnittstelle aus,
// nicht ueber SMP. NimBLE kennt diesen Weg nicht, also legen wir das Ergebnis
// von Hand in seinen Schluesselspeicher und stossen die Verschluesselung an.
//
// Nicht gepruefte Annahme: EDIV und Rand sind Null und das Verfahren zaehlt als
// Secure Connections. Das ist die uebliche Kodierung fuer einen Schluessel
// ohne Legacy-Aushandlung. Passt sie nicht, lehnt der Controller die
// Verschluesselung ab - sichtbar als sofortige Trennung nach dem Verbinden.
bool applyStoredPairing(NimBLEClient *client, const NimBLEAddress &address)
{
  uint8_t longTermKey[PAIRING_KEY_LENGTH];
  if (!loadLongTermKey(address, longTermKey))
  {
    return false;  // Nie gekoppelt - wie bisher unverschluesselt weiterarbeiten.
  }

  struct ble_store_value_sec securityValue;
  memset(&securityValue, 0, sizeof(securityValue));
  securityValue.peer_addr   = *address.getBase();
  securityValue.key_size    = PAIRING_KEY_LENGTH;
  securityValue.ediv        = 0;
  securityValue.rand_num    = 0;
  memcpy(securityValue.ltk, longTermKey, PAIRING_KEY_LENGTH);
  securityValue.ltk_present = 1;
  securityValue.sc          = 1;
  securityValue.authenticated = 0;

  // Beide Richtungen: der Host braucht den Schluessel als eigenen und als den
  // der Gegenstelle, sonst findet er ihn beim Verbinden nicht wieder.
  const int peerStatus = ble_store_write_peer_sec(&securityValue);
  const int ownStatus  = ble_store_write_our_sec(&securityValue);
  if (peerStatus != 0 || ownStatus != 0)
  {
    Serial.printf("[PAIR]  LTK konnte nicht hinterlegt werden (peer=%d, own=%d).\n",
                  peerStatus, ownStatus);
    return false;
  }

  const int securityStatus = ble_gap_security_initiate(client->getConnHandle());
  Serial.printf("[PAIR]  Gespeicherte Kopplung genutzt, Verschluesselung angestossen (status=%d).\n",
                securityStatus);
  return securityStatus == 0;
}

// --- Pairing-Antrieb --------------------------------------------------------
//
// Das Protokoll selbst steckt in switch2_pairing.cpp. Hier wird nur getaktet:
// Anfrage senden, Antwort abholen, naechsten Schritt anstossen. Alles im
// Arduino-Task, weil AES und NVS im BLE-Callback nichts zu suchen haben.

static void sendNextPairingRequest(ControllerSession *session)
{
  uint8_t subcommandId = 0;
  uint8_t data[PAIRING_MAXIMUM_REQUEST_DATA_LENGTH] = {0};
  size_t  dataLength = 0;

  if (!buildPairingRequest(session->pairing, subcommandId, data, dataLength))
  {
    return;
  }

  if (!sendControllerCommand(session, COMMAND_ID_PAIRING, subcommandId, data, dataLength))
  {
    Serial.println("[PAIR]  Anfrage konnte nicht gesendet werden - Abbruch.");
    session->pairing.step = PairingStep::Failed;
  }
}

static bool isAutomaticPairingOn = true;

void setAutomaticPairingEnabled(bool isEnabled)
{
  isAutomaticPairingOn = isEnabled;
  Serial.printf("[PAIR]  Automatisches Koppeln: %s\n", isEnabled ? "an" : "aus");
}

bool isAutomaticPairingEnabled()
{
  return isAutomaticPairingOn;
}

bool startPairingForSession(ControllerSession *session)
{
  if (session == nullptr || !session->isInUse || session->commandCharacteristic == nullptr)
  {
    return false;
  }

  startPairing(session->pairing, NimBLEDevice::getAddress().getVal());
  sendNextPairingRequest(session);
  return true;
}

void startPairingForConnectedControllers()
{
  size_t startedCount = 0;
  for (size_t i = 0; i < MAXIMUM_CONTROLLER_SESSIONS; i++)
  {
    if (startPairingForSession(&controllerSessions[i]))
    {
      startedCount++;
    }
  }

  if (startedCount == 0)
  {
    Serial.println("[PAIR]  Kein verbundener Controller mit Befehlskanal - nichts zu tun.");
  }
  else
  {
    Serial.printf("[PAIR]  Handshake fuer %u Controller gestartet.\n",
                  static_cast<unsigned>(startedCount));
  }
}

void advancePairingSessions()
{
  for (size_t i = 0; i < MAXIMUM_CONTROLLER_SESSIONS; i++)
  {
    ControllerSession *session = &controllerSessions[i];
    if (!session->isInUse)
    {
      continue;
    }

    if (session->hasCommandResponse)
    {
      session->hasCommandResponse = false;

      const uint8_t *response       = session->commandResponse;
      const size_t   responseLength = session->commandResponseLength;

      // Nur Pairing-Antworten treiben den Handshake. Alles andere ist bereits
      // als [CMD-RSP] protokolliert und hier nicht von Belang.
      if (responseLength > COMMAND_HEADER_LENGTH &&
          response[0] == COMMAND_ID_PAIRING &&
          response[1] == COMMAND_DIRECTION_DEVICE_TO_HOST)
      {
        const bool hasNextStep = handlePairingResponse(session->pairing,
                                                       response[3],
                                                       &response[COMMAND_HEADER_LENGTH],
                                                       responseLength - COMMAND_HEADER_LENGTH);
        if (hasNextStep)
        {
          sendNextPairingRequest(session);
        }
        else if (session->pairing.step == PairingStep::Completed)
        {
          storeLongTermKey(session->address, session->pairing.longTermKey);
          Serial.println("[PAIR]  Fertig. Der Controller sollte sich nach einem Neustart");
          Serial.println("[PAIR]  von selbst wieder melden - ohne Sync-Taste.");
        }
      }
    }

    // Uhr hier ablesen und nicht am Schleifenanfang: zwischendurch kann eine
    // Antwort verarbeitet (AES!) und die naechste Anfrage gesendet worden
    // sein. Mit einer aelteren Uhrzeit laege die Anfrage in der Zukunft und
    // der Schritt waere sofort "abgelaufen".
    checkPairingTimeout(session->pairing, millis());
  }
}
