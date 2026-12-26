#pragma once
// Umzug der Waage in ein geaendertes Waage-WLAN (neue SSID/neues Passwort), angestossen vom Pi.
//
// Ablauf (Sicherheiten):
//  1. Der Pi merkt die neuen Daten nur vor (Pending). Die bisherigen bleiben gespeichert und aktiv.
//  2. Der Pi stellt seinen AP um -> die Waage verliert die Verbindung und versucht es mit den
//     vorgemerkten Daten (Trying).
//  3. Freigabe (Commit) durch den Pi, sobald sich die Waage ueber den neuen AP meldet - oder von selbst,
//     wenn sie mit den neuen Daten AUTO_COMMIT_MS lang stabil verbunden ist und der Pi antwortet.
//     Erst dann werden die alten Daten ueberschrieben.
//  4. Klappt das nicht innerhalb TRY_TIMEOUT_MS, faellt die Waage von selbst auf die alten Daten
//     zurueck (Rollback) - auch ohne Nachricht vom Pi. Der Pi stellt seinen AP nach 3 Minuten zurueck.
//  5. Stellt der Pi den AP gar nicht um, verfaellt die Vormerkung nach PENDING_EXPIRE_MS.
// Die Vormerkung liegt nur im RAM: nach einem Neustart gelten die alten Daten (sicherer Zustand).
//
// Reine Logik ohne Arduino-Abhaengigkeit (native Tests: pio test -e native).
#include <stdint.h>

namespace wifisw {

enum class State : uint8_t { None = 0, Pending = 1, Trying = 2 };
enum class Action : uint8_t { None, UseNew, Commit, Rollback, Expire };

constexpr uint8_t FEATURE_VERSION = 1;                       // im Heartbeat: Waage kennt den Umzug
constexpr uint32_t PENDING_EXPIRE_MS = 10UL * 60UL * 1000UL;  // Pi hat den AP nicht umgestellt
constexpr uint32_t TRY_TIMEOUT_MS = 5UL * 60UL * 1000UL;      // laenger als der Pi wartet (3 min)
constexpr uint32_t AUTO_COMMIT_MS = 3UL * 60UL * 1000UL;      // Rueckfallebene, falls die Freigabe fehlt
constexpr uint32_t PI_OK_WINDOW_MS = 75UL * 1000UL;           // so lange gilt eine Heartbeat-Antwort

void reset();
// false bei ungueltigen Daten (SSID 1..32 Zeichen, Passwort leer oder 8..63 druckbare ASCII-Zeichen)
bool setPending(const char* ssid, const char* pass, uint32_t now);
bool valid(const char* ssid, const char* pass);
// Vormerkung verwerfen; true, wenn gerade mit den neuen Daten versucht wurde (dann neu verbinden)
bool cancel();
State state();
const char* ssid();
const char* pass();
// Pro Durchlauf aufrufen. staConnected: WLAN verbunden (mit den gerade benutzten Daten);
// lastPiOkMs: Zeitpunkt der letzten erfolgreichen Heartbeat-Antwort des Pi (0 = nie).
Action update(uint32_t now, bool staConnected, uint32_t lastPiOkMs);
// Freigabe: nur im Zustand Trying. Danach None - der Aufrufer uebernimmt ssid()/pass() vorher.
bool canCommit();

}  // namespace wifisw
