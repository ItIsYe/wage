#include "wifi_switch.h"

#include <string.h>

namespace wifisw {
namespace {
State st = State::None;
char newSsid[33] = "";
char newPass[65] = "";
uint32_t sinceMs = 0;     // Vormerkung bzw. Beginn des Versuchs
uint32_t okSinceMs = 0;   // seit wann mit neuen Daten verbunden und der Pi antwortet (0 = nicht)
bool okActive = false;

bool printableAscii(const char* s) {
  for (; *s; ++s) {
    if (*s < 32 || *s > 126) return false;
  }
  return true;
}
}  // namespace

bool valid(const char* ssid, const char* pass) {
  if (!ssid || !pass) return false;
  const size_t sl = strlen(ssid), pl = strlen(pass);
  if (sl < 1 || sl > 32) return false;
  if (pl != 0 && (pl < 8 || pl > 63 || !printableAscii(pass))) return false;
  return true;
}

void reset() {
  st = State::None;
  newSsid[0] = '\0';
  memset(newPass, 0, sizeof(newPass));
  sinceMs = okSinceMs = 0;
  okActive = false;
}

bool setPending(const char* ssid, const char* pass, uint32_t now) {
  if (!valid(ssid, pass)) return false;
  reset();
  strncpy(newSsid, ssid, sizeof(newSsid) - 1);
  strncpy(newPass, pass, sizeof(newPass) - 1);
  st = State::Pending;
  sinceMs = now;
  return true;
}

bool cancel() {
  const bool wasTrying = (st == State::Trying);
  reset();
  return wasTrying;
}

State state() { return st; }
const char* ssid() { return newSsid; }
const char* pass() { return newPass; }
bool canCommit() { return st == State::Trying; }

Action update(uint32_t now, bool staConnected, uint32_t lastPiOkMs) {
  switch (st) {
    case State::None:
      return Action::None;
    case State::Pending:
      if (!staConnected) {
        // Der Pi hat seinen AP umgestellt (oder die Verbindung ist weg): mit den neuen Daten versuchen
        st = State::Trying;
        sinceMs = now;
        okActive = false;
        return Action::UseNew;
      }
      if (now - sinceMs >= PENDING_EXPIRE_MS) {
        reset();
        return Action::Expire;
      }
      return Action::None;
    case State::Trying: {
      // Nur Antworten nach Beginn des Versuchs zaehlen (sie kamen ueber den neuen AP)
      const bool piOk = staConnected && lastPiOkMs != 0 && (int32_t)(lastPiOkMs - sinceMs) >= 0
                        && (now - lastPiOkMs) < PI_OK_WINDOW_MS;
      if (piOk) {
        if (!okActive) { okActive = true; okSinceMs = now; }
        if (now - okSinceMs >= AUTO_COMMIT_MS) return Action::Commit;
        return Action::None;
      }
      okActive = false;
      if (now - sinceMs >= TRY_TIMEOUT_MS) {
        reset();
        return Action::Rollback;
      }
      return Action::None;
    }
  }
  return Action::None;
}

}  // namespace wifisw
