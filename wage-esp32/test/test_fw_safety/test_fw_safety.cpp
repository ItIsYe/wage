// Host-Tests fuer die Probezeit nach einem Firmware-Update (Entscheidung bestaetigen / zurueck).
#include <unity.h>
#include "fw_safety.h"

using fwsafe::Action;
using fwsafe::Inputs;

static Inputs in(uint32_t uptimeMs, bool answered, bool target = true, bool canWrite = true, bool canRestart = true) {
  return Inputs{uptimeMs, answered, target, canWrite, canRestart};
}

void setUp() {}
void tearDown() {}

// Pi antwortet sofort: trotzdem erst nach einer Minute bestaetigen (Abstuerze kurz nach dem Start abfangen)
void test_waits_minimum_uptime_even_if_pi_answers() {
  TEST_ASSERT_EQUAL(Action::None, fwsafe::decide(in(5000, true)));
  TEST_ASSERT_EQUAL(Action::None, fwsafe::decide(in(fwsafe::MIN_UPTIME_MS - 1, true)));
  TEST_ASSERT_EQUAL(Action::MarkValid, fwsafe::decide(in(fwsafe::MIN_UPTIME_MS, true)));
}

// Bestaetigen schreibt in den Flash (~50 ms): nicht bei bereitstehendem Glas oder waehrend einer Messung
void test_confirm_waits_for_quiet_state() {
  TEST_ASSERT_EQUAL(Action::None, fwsafe::decide(in(fwsafe::MIN_UPTIME_MS + 1, true, true, false)));
  TEST_ASSERT_EQUAL(Action::MarkValid, fwsafe::decide(in(fwsafe::MIN_UPTIME_MS + 1, true, true, true)));
}

void test_no_answer_waits_then_rolls_back() {
  TEST_ASSERT_EQUAL(Action::None, fwsafe::decide(in(fwsafe::MIN_UPTIME_MS, false)));
  TEST_ASSERT_EQUAL(Action::None, fwsafe::decide(in(fwsafe::ROLLBACK_AFTER_MS - 1, false)));
  TEST_ASSERT_EQUAL(Action::Rollback, fwsafe::decide(in(fwsafe::ROLLBACK_AFTER_MS, false)));
}

// Nie mitten in einer Messung zurueckschalten: warten, bis die Waage wieder im Leerlauf ist
void test_rollback_only_when_idle() {
  TEST_ASSERT_EQUAL(Action::None, fwsafe::decide(in(fwsafe::ROLLBACK_AFTER_MS + 5000, false, true, true, false)));
  TEST_ASSERT_EQUAL(Action::Rollback, fwsafe::decide(in(fwsafe::ROLLBACK_AFTER_MS + 5000, false, true, true, true)));
}

// Antwortet der Pi spaet (z.B. nach seinem eigenen Neustart), wird bestaetigt statt zurueckgeschaltet
void test_late_answer_confirms() {
  TEST_ASSERT_EQUAL(Action::MarkValid, fwsafe::decide(in(fwsafe::ROLLBACK_AFTER_MS + 1, true)));
}

// Ohne Pi-Ziel: nur nach Laufzeit bestaetigen, nie wegen fehlender Antwort zurueckschalten
void test_without_target_confirms_after_uptime() {
  TEST_ASSERT_EQUAL(Action::None, fwsafe::decide(in(fwsafe::NO_TARGET_UPTIME_MS - 1, false, false)));
  TEST_ASSERT_EQUAL(Action::MarkValid, fwsafe::decide(in(fwsafe::NO_TARGET_UPTIME_MS, false, false)));
  TEST_ASSERT_EQUAL(Action::MarkValid, fwsafe::decide(in(fwsafe::ROLLBACK_AFTER_MS + 1, false, false)));
}

void test_constants_are_sane() {
  TEST_ASSERT_TRUE(fwsafe::MIN_UPTIME_MS < fwsafe::ROLLBACK_AFTER_MS);
  TEST_ASSERT_TRUE(fwsafe::NO_TARGET_UPTIME_MS < fwsafe::ROLLBACK_AFTER_MS);
  TEST_ASSERT_EQUAL_UINT32(600000, fwsafe::ROLLBACK_AFTER_MS);
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_waits_minimum_uptime_even_if_pi_answers);
  RUN_TEST(test_confirm_waits_for_quiet_state);
  RUN_TEST(test_no_answer_waits_then_rolls_back);
  RUN_TEST(test_rollback_only_when_idle);
  RUN_TEST(test_late_answer_confirms);
  RUN_TEST(test_without_target_confirms_after_uptime);
  RUN_TEST(test_constants_are_sane);
  return UNITY_END();
}
