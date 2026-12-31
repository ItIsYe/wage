#include "fw_safety.h"

namespace fwsafe {

Action decide(const Inputs& in) {
  if (!in.piTargetConfigured) {
    // Ohne Pi-Ziel gibt es nichts zu pruefen (und kein Update vom Pi): eine Zeit lang stabil laufen genuegt
    return (in.uptimeMs >= NO_TARGET_UPTIME_MS && in.canWriteFlash) ? Action::MarkValid : Action::None;
  }
  if (in.piAnswered) {
    return (in.uptimeMs >= MIN_UPTIME_MS && in.canWriteFlash) ? Action::MarkValid : Action::None;
  }
  // Pi antwortet nicht: nach der Frist zurueck, aber nie mitten in einer Messung
  if (in.uptimeMs >= ROLLBACK_AFTER_MS && in.canRestart) return Action::Rollback;
  return Action::None;
}

}  // namespace fwsafe

#ifdef ARDUINO
#include <Arduino.h>
#include <Preferences.h>
#include <Update.h>
#include <esp_ota_ops.h>

// Arduino-Core (esp32-hal-misc.c): liefert diese Funktion true, bestaetigt initArduino() eine neue Firmware
// nicht mehr blind beim ersten Start - das uebernimmt fwsafe::service().
extern "C" bool verifyRollbackLater() { return true; }

namespace fwsafe {
namespace {
bool g_pending = false;            // laeuft auf Probe
bool g_confirmedThisBoot = false;
bool g_rollbackStarted = false;
int g_bootState = -1;              // esp_ota_img_states_t beim Start, -1 = kein Eintrag (z.B. per USB geflasht)
char g_otherVersion[32] = "";

String versionKey(const esp_partition_t* p) { return String("fw_") + p->label; }

void markValid(const char* reason) {
  if (!g_pending) return;
  // esp_ota_mark_app_valid_cancel_rollback() markiert den aktiven otadata-Eintrag. Zeigt der schon auf eine
  // andere Firmware (Update geschrieben, Umschalten), waere das die falsche: dann nichts tun.
  if (esp_ota_get_boot_partition() != esp_ota_get_running_partition()) {
    Serial.println("[FW] Bestaetigen uebersprungen: Boot-Partition zeigt schon auf eine andere Firmware");
    return;
  }
  const esp_err_t err = esp_ota_mark_app_valid_cancel_rollback();
  if (err == ESP_OK) {
    g_pending = false;
    g_confirmedThisBoot = true;
    Serial.printf("[FW] Firmware bestaetigt (%s)\n", reason);
  } else {
    Serial.printf("[FW] Bestaetigen fehlgeschlagen (Fehler %d)\n", (int)err);
  }
}
}  // namespace

void begin(const char* firmwareVersion) {
  const esp_partition_t* running = esp_ota_get_running_partition();
  esp_ota_img_states_t st;
  if (running != nullptr && esp_ota_get_state_partition(running, &st) == ESP_OK) {
    g_bootState = (int)st;
    g_pending = (st == ESP_OTA_IMG_PENDING_VERIFY);
  }
  // Version je Speicherbereich merken (fuer den Knopf "Vorherige Firmware starten")
  const esp_partition_t* other = esp_ota_get_next_update_partition(nullptr);
  Preferences sys;
  if (sys.begin("sys", false)) {
    if (running != nullptr) {
      const String key = versionKey(running);
      if (sys.getString(key.c_str(), "") != firmwareVersion) sys.putString(key.c_str(), firmwareVersion);
    }
    if (other != nullptr) {
      const String v = sys.getString(versionKey(other).c_str(), "");
      strncpy(g_otherVersion, v.c_str(), sizeof(g_otherVersion) - 1);
      g_otherVersion[sizeof(g_otherVersion) - 1] = '\0';
    }
    sys.end();
  }
  Serial.printf("[FW] Partition %s, Zustand %d%s\n", running ? running->label : "?", g_bootState,
                g_pending ? " - neue Firmware laeuft auf Probe" : "");
}

Action service(uint32_t nowMs, bool piAnswered, bool piTargetConfigured, bool canWriteFlash, bool canRestart) {
  if (!g_pending || g_rollbackStarted) return Action::None;
  const Action a = decide(Inputs{nowMs, piAnswered, piTargetConfigured, canWriteFlash, canRestart});
  if (a == Action::MarkValid) markValid(piTargetConfigured ? "laeuft stabil, Pi antwortet" : "laeuft stabil, ohne Pi-Ziel");
  if (a == Action::Rollback) g_rollbackStarted = true;
  return a;
}

void confirmNow(const char* reason) { markValid(reason); }

void rollbackNow() {
  Serial.println("[FW] Pi antwortet nicht - zurueck zur vorherigen Firmware");
  delay(100);
  if (esp_ota_check_rollback_is_possible()) {
    esp_ota_mark_app_invalid_rollback_and_reboot();  // startet bei Erfolg neu
  }
  // Ohne gueltigen otadata-Eintrag fuer die vorherige Firmware reicht ein Neustart: der Bootloader verwirft
  // eine nicht bestaetigte Firmware bei jedem Start selbst und sucht eine startfaehige.
  ESP.restart();
}

void noteOtaStarting() {
  // Es muss immer eine bestaetigte Firmware geben, auf die der Bootloader zurueckfallen kann
  confirmNow("weiteres Update startet");
  const esp_partition_t* next = esp_ota_get_next_update_partition(nullptr);
  if (next == nullptr) return;
  Preferences sys;
  if (sys.begin("sys", false)) {
    const String key = versionKey(next);
    if (sys.isKey(key.c_str())) sys.remove(key.c_str());
    sys.end();
  }
  g_otherVersion[0] = '\0';
}

bool onProbation() { return g_pending; }

const char* stateText() {
  if (g_pending) return "probe";
  if (g_confirmedThisBoot || g_bootState == ESP_OTA_IMG_VALID) return "bestaetigt";
  if (g_bootState == ESP_OTA_IMG_ABORTED || g_bootState == ESP_OTA_IMG_INVALID) return "notstart";
  return "ungeprueft";
}

const char* autoRollbackText() {
  // PENDING_VERIFY setzt nur ein Bootloader mit Rollback; VALID entsteht nur aus PENDING_VERIFY.
  if (g_pending || g_confirmedThisBoot || g_bootState == ESP_OTA_IMG_VALID) return "ja";
  // NEW nach einem Update: der Bootloader hat den Zustand nicht uebernommen -> kann nicht zurueck
  if (g_bootState == ESP_OTA_IMG_NEW) return "nein";
  return "unbekannt";
}

uint32_t probeSecondsLeft(uint32_t nowMs) {
  if (!g_pending || nowMs >= ROLLBACK_AFTER_MS) return 0;
  return (ROLLBACK_AFTER_MS - nowMs) / 1000;
}

const char* otherVersion() { return g_otherVersion; }

bool otherFailed() {
  const esp_partition_t* other = esp_ota_get_next_update_partition(nullptr);
  esp_ota_img_states_t st;
  return other != nullptr && esp_ota_get_state_partition(other, &st) == ESP_OK &&
         (st == ESP_OTA_IMG_ABORTED || st == ESP_OTA_IMG_INVALID);
}

// Eine Firmware, die ihre Probezeit nicht bestanden hat, wird nicht angeboten (neu installieren geht immer)
bool canSwitch() { return Update.canRollBack() && !otherFailed(); }

bool switchToOther() {
  if (!canSwitch()) return false;
  // Erst die laufende bestaetigen: faellt die andere durch, bleibt diese als Rueckfall
  confirmNow("Wechsel zur anderen Firmware");
  return Update.rollBack();  // prueft das Image vollstaendig und setzt die Boot-Partition
}

}  // namespace fwsafe
#endif  // ARDUINO
