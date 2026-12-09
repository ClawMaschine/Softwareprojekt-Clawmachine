#pragma once

#include <NimBLEDevice.h>

#include "switch2_pairing.h"
#include "switch2_session.h"

// ============================================================================
// Pairing am Geraet durchfuehren und dauerhaft behalten.
//
// Das Protokoll selbst steckt in switch2_pairing.* - dieses Modul taktet es
// nur: Anfrage senden, Antwort abholen, naechsten Schritt anstossen. Alles im
// Arduino-Task, weil AES und NVS im BLE-Callback nichts zu suchen haben.
//
// Dazu kommt die Persistenz: der LTK muss einen Neustart ueberleben, sonst
// waere das Pairing nach jedem Reset wertlos.
//
// Dies ist das einzige Modul, das den NimBLE-Host direkt anspricht
// (ble_gap.h, ble_store.h). Die Arduino-Huelle bietet kein Einspielen eines
// fremd ausgehandelten LTK, und Nintendo handelt den Schluessel ueber die
// eigene Befehlsschnittstelle aus statt ueber SMP.
// ============================================================================

// Gehoert in setup(), vor jedem anderen Aufruf dieses Moduls. Legt den
// NVS-Namensraum an, falls er noch fehlt - sonst protokolliert jeder lesende
// Zugriff darauf einen NOT_FOUND-Fehler, der wie ein Defekt aussieht.
void beginPairingStorage();

// Beim Verbinden aufrufen. Liegt zu dieser Adresse ein gespeicherter LTK vor,
// wird er in den Schluesselspeicher des Hosts gelegt und die Verschluesselung
// angestossen. Ohne gespeicherte Kopplung passiert nichts - ein
// Verschluesselungsversuch auf gut Glueck wuerde die Trennung ausloesen.
//
// true = es lag eine Kopplung vor und die Verschluesselung wurde angestossen.
// Der Aufrufer muss dann warten, bis sie steht, bevor er den GATT-Baum
// abfragt: ein wiederverbundener Controller erwartet die Verschluesselung.
bool applyStoredPairing(NimBLEClient *client, const NimBLEAddress &address);

// Liegt zu dieser Adresse eine Kopplung im Speicher? Fuer die Ausgabe beim
// Scannen - ein Controller, der auf einen fremden Host zeigt, obwohl wir ihn
// gespeichert haben, wurde anderswo neu gekoppelt.
bool hasStoredPairing(const NimBLEAddress &address);

// Serielles Kommando 'k': auflisten, was gespeichert ist. Bei einem Reconnect,
// der nicht klappt, ist das die erste Frage.
void printStoredPairings();

// Dasselbe als Daten statt als Text, fuer den Zustandsbericht an die Website.
// Schreibt je Kopplung eine Adresse als "aa:bb:cc:dd:ee:ff" und liefert die
// Anzahl. Jeder Puffer muss mindestens PAIRING_ADDRESS_TEXT_LENGTH fassen.
static constexpr size_t PAIRING_ADDRESS_TEXT_LENGTH = 18;
size_t listStoredPairings(char addressTexts[][PAIRING_ADDRESS_TEXT_LENGTH],
                          size_t maximumCount);

// Loescht die Kopplung zu einer Adresse in Textform ("aa:bb:cc:dd:ee:ff").
// Die Website kennt die Controller nur so. false = Text unbrauchbar.
bool forgetStoredPairingByText(const char *addressText);

// Serielles Kommando 'x': alles vergessen - hier und, soweit erreichbar, auch
// im Controller selbst.
void clearStoredPairings();

// Loescht die Kopplung zu genau EINER Adresse, bei uns und im
// Schluesselspeicher von NimBLE. Gebraucht, sobald ein gespeicherter LTK
// nachweislich veraltet ist: ein Controller im Pairing-Modus hat jeden Host
// vergessen, und eine gescheiterte Verschluesselung beweist es ebenfalls.
// Bleibt der Schluessel dann liegen, laeuft jeder weitere Versuch in dieselbe
// Verschluesselung und derselbe Kreis beginnt von vorn.
void forgetStoredPairing(const NimBLEAddress &address);

// Startet den Handshake fuer alle verbundenen Controller mit Befehlskanal
// (serielles Kommando 'p').
void startPairingForConnectedControllers();

// Startet den Handshake fuer genau eine Sitzung. true = gestartet; false =
// die Sitzung hat keinen Befehlskanal, darueber laeuft der Handshake aber.
bool startPairingForSession(ControllerSession *session);

// Koppelt der Scanner von selbst, sobald ein Controller ohne gespeicherten
// Schluessel verbunden ist? Standard an.
//
// Zu treffen war der richtige Moment fuer 'p' sonst nur per Konsole, und wer
// ihn verpasste, stand nach dem naechsten Trennen wieder am Anfang. Das ist
// der Grund, warum das jetzt von selbst laeuft.
//
// Abschaltbar bleibt es, weil ein Joy-Con genau einen Host hat: nach dem
// Pairing verbindet er sich nicht mehr mit der Switch, bis er dort neu
// synchronisiert wird. Wer einen Controller bewusst bei der Konsole lassen
// will, schaltet es aus.
void setAutomaticPairingEnabled(bool isEnabled);
bool isAutomaticPairingEnabled();

// Gehoert in den loop(). Holt eingetroffene Befehlsantworten ab, treibt den
// Handshake weiter und prueft auf Zeitueberschreitung.
void advancePairingSessions();
