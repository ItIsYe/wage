// Fehlerreset: Nullung auch bei verrutschtem Nullpunkt (Fehler NEGATIVE), nicht mit Glas auf der Waage.
#include <unity.h>
#include "reset_logic.h"

void setUp() {}
void tearDown() {}

void test_negative_drift_in_error_state_resets() {
  // Fehler NEGATIVE: leere Waage zeigt -30 g -> genau hier muss der Reset nullen (vorher Endlos-Warten)
  TEST_ASSERT_EQUAL(ResetDecision::Run, resetDecision(State::ERROR_RECOVER, true, -30.0f, 10.0f, false));
  TEST_ASSERT_EQUAL(ResetDecision::Run, resetDecision(State::ERROR_RECOVER, true, -250.0f, 10.0f, false));
}

void test_glass_on_scale_waits() {
  TEST_ASSERT_EQUAL(ResetDecision::WaitEmpty, resetDecision(State::WAIT_EMPTY_AFTER_RESULT, true, 180.0f, 10.0f, false));
  TEST_ASSERT_EQUAL(ResetDecision::WaitEmpty, resetDecision(State::IDLE_WAIT_GLASS, true, 12.0f, 10.0f, false));
  TEST_ASSERT_EQUAL(ResetDecision::Run, resetDecision(State::IDLE_WAIT_GLASS, true, 4.0f, 10.0f, false));
}

void test_force_resets_positive_drift() {
  TEST_ASSERT_EQUAL(ResetDecision::Run, resetDecision(State::IDLE_WAIT_GLASS, true, 25.0f, 10.0f, true));
}

void test_unsafe_state_and_unstable() {
  TEST_ASSERT_EQUAL(ResetDecision::WaitSafeState, resetDecision(State::TIMING, true, 0.0f, 10.0f, true));
  TEST_ASSERT_EQUAL(ResetDecision::WaitSafeState, resetDecision(State::BOOT_TARE, true, 0.0f, 10.0f, false));
  TEST_ASSERT_EQUAL(ResetDecision::WaitStable, resetDecision(State::ERROR_RECOVER, false, -30.0f, 10.0f, false));
  TEST_ASSERT_EQUAL(ResetDecision::Run, resetDecision(State::STANDBY, false, -2.0f, 10.0f, false));
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_negative_drift_in_error_state_resets);
  RUN_TEST(test_glass_on_scale_waits);
  RUN_TEST(test_force_resets_positive_drift);
  RUN_TEST(test_unsafe_state_and_unstable);
  return UNITY_END();
}
