#pragma once

#include <stdint.h>

// Sicherheitsnetz fuer Firmware-Updates (OTA-Rollback).
//
// Nach einem Update startet die neue Firmware "auf Probe" (ESP_OTA_IMG_PENDING_VERIFY). Sie gilt erst als gut,
// wenn sie eine Minute stabil laeuft UND der Pi per HTTP geantwortet hat - dann kann sie auch das naechste
// Update vom Pi holen. Startet die Waage vorher neu (Absturz, Boot-Schleife, Stromausfall), nimmt der
// Bootloader automatisch wieder die vorherige Firmware. Antwortet der Pi 10 Minuten lang nicht, schaltet die
// Waage im Leerlauf selbst zurueck.
//
// Der Arduino-Core hat das eingebaut, bestaetigte aber bisher jede neue Firmware sofort beim ersten Start
// (verifyRollbackLater() = false). Dieses Modul uebernimmt die Bestaetigung.
namespace fwsafe {

enum class Action : uint8_t { None, MarkValid, Rollback };

static constexpr uint32_t MIN_UPTIME_MS = 60000;         // so lange muss die neue Firmware mindestens laufen
static constexpr uint32_t NO_TARGET_UPTIME_MS = 120000;  // ohne Pi-Ziel: nur nach Laufzeit bestaetigen
static constexpr uint32_t ROLLBACK_AFTER_MS = 600000;    // ohne Pi-Antwort: nach 10 min zurueck

struct Inputs {
  uint32_t uptimeMs;
  bool piAnswered;          // der Pi hat seit dem Start mindestens einmal per HTTP geantwortet
  bool piTargetConfigured;  // Pi-Schnittstelle an und Ziel eingetragen
  bool canWriteFlash;       // kein Messablauf, der durch ~50 ms Flash-Schreiben gestoert wuerde
  bool canRestart;          // Waage im Leerlauf (kein Glas, keine Messung)
};

// Reine Entscheidung, nur fuer eine Firmware auf Probe (auf dem Host getestet).
Action decide(const Inputs& in);

// --- Geraete-Teil (nur auf dem ESP32) ---

// In setup(): Zustand der laufenden Firmware lesen, Version fuer den Speicherbereich merken.
void begin(const char* firmwareVersion);
// In jedem loop()-Durchlauf. Bestaetigt selbst (MarkValid); bei Rollback zeigt der Aufrufer einen Hinweis
// und ruft dann rollbackNow().
Action service(uint32_t nowMs, bool piAnswered, bool piTargetConfigured, bool canWriteFlash, bool canRestart);
// Firmware jetzt als gut markieren (vor einem weiteren Update oder einem gewollten Neustart).
void confirmNow(const char* reason);
// Zurueck zur vorherigen Firmware und Neustart. Kehrt nicht zurueck.
void rollbackNow();
// Ein Update beginnt: der Speicherbereich, in den es geschrieben wird, hat danach eine unbekannte Version.
void noteOtaStarting();

bool onProbation();
// "probe", "bestaetigt", "ungeprueft" (ohne Probezeit gestartet, z.B. per USB geflasht) oder "notstart"
const char* stateText();
// "ja" (Bootloader kann automatisch zurueck), "nein" oder "unbekannt"
const char* autoRollbackText();
uint32_t probeSecondsLeft(uint32_t nowMs);
// Version der Firmware im anderen Speicherbereich ("" = unbekannt)
const char* otherVersion();
// Die Firmware im anderen Speicherbereich hat ihre Probezeit nicht bestanden
bool otherFailed();
// Im anderen Speicherbereich liegt eine startfaehige Firmware, die nicht durchgefallen ist (Knopf am Pi)
bool canSwitch();
// Knopf: beim naechsten Start die andere Firmware nehmen (prueft das Image vollstaendig). Neustart macht
// der Aufrufer. false: keine gueltige Firmware im anderen Speicherbereich.
bool switchToOther();

}  // namespace fwsafe
