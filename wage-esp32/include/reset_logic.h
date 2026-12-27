#pragma once
// Fehlerreset / Neu nullen: darf jetzt genullt werden? (reine Logik, native Tests: test_reset_logic)
#include "types.h"

enum class ResetDecision : uint8_t { Run, WaitSafeState, WaitStable, WaitEmpty };

// st: Zustand der Waage, stable: Messwert ruhig, wFilt: gefiltertes Gewicht (mit Vorzeichen),
// force: Benutzer hat bestaetigt, dass die Waage leer ist ("Nullen erzwingen").
inline ResetDecision resetDecision(State st, bool stable, float wFilt, float emptyThresholdG, bool force) {
  const bool safeState = (st == State::IDLE_WAIT_GLASS || st == State::STANDBY ||
                          st == State::WAIT_EMPTY_AFTER_RESULT || st == State::ERROR_RECOVER);
  if (!safeState) return ResetDecision::WaitSafeState;
  if (!stable && st != State::IDLE_WAIT_GLASS && st != State::STANDBY) return ResetDecision::WaitStable;
  // Ein negativer Wert kann kein Glas sein: der Nullpunkt ist verrutscht - genau dafuer ist der Reset da
  // (Fehler NEGATIVE ab -15 g). Nur ein deutlich positives Gewicht (Glas steht noch drauf) haelt die
  // Nullung auf, ausser der Benutzer bestaetigt, dass die Waage leer ist (Nullpunkt nach oben verrutscht).
  if (!force && wFilt >= emptyThresholdG) return ResetDecision::WaitEmpty;
  return ResetDecision::Run;
}
