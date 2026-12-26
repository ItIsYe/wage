// Native Tests fuer den Umzug in ein geaendertes Waage-WLAN (Vormerkung, Freigabe, Rueckfall).
#include <unity.h>
#include "wifi_switch.h"

using namespace wifisw;

void setUp() { reset(); }
void tearDown() {}

void test_validation() {
  TEST_ASSERT_TRUE(valid("wage-net", "geheim#1234"));
  TEST_ASSERT_TRUE(valid("offen", ""));
  TEST_ASSERT_FALSE(valid("", "geheim1234"));
  TEST_ASSERT_FALSE(valid("wage-net", "kurz"));
  TEST_ASSERT_FALSE(valid("123456789012345678901234567890123", "geheim1234"));
  TEST_ASSERT_FALSE(valid("wage-net", "mit\tTab12"));
  TEST_ASSERT_FALSE(setPending("wage-net", "kurz", 0));
  TEST_ASSERT_EQUAL(State::None, state());
}

void test_pending_expires_when_pi_does_not_switch() {
  TEST_ASSERT_TRUE(setPending("neu", "geheim1234", 1000));
  TEST_ASSERT_EQUAL(Action::None, update(1000 + PENDING_EXPIRE_MS - 1, true, 0));
  TEST_ASSERT_EQUAL(Action::Expire, update(1000 + PENDING_EXPIRE_MS, true, 0));
  TEST_ASSERT_EQUAL(State::None, state());
}

void test_connection_loss_switches_to_new_credentials() {
  setPending("neu", "geheim1234", 1000);
  TEST_ASSERT_EQUAL(Action::UseNew, update(5000, false, 900));
  TEST_ASSERT_EQUAL(State::Trying, state());
  TEST_ASSERT_TRUE(canCommit());
}

void test_rollback_after_timeout_without_pi() {
  setPending("neu", "geheim1234", 0);
  update(10000, false, 0);                                   // Trying ab 10 s
  TEST_ASSERT_EQUAL(Action::None, update(10000 + TRY_TIMEOUT_MS - 1, false, 0));
  TEST_ASSERT_EQUAL(Action::Rollback, update(10000 + TRY_TIMEOUT_MS, false, 0));
  TEST_ASSERT_EQUAL(State::None, state());
}

void test_old_heartbeat_does_not_count() {
  setPending("neu", "geheim1234", 0);
  update(10000, false, 9000);                                // letzte Antwort noch ueber den alten AP
  TEST_ASSERT_EQUAL(Action::Rollback, update(10000 + TRY_TIMEOUT_MS, true, 9000));
}

void test_auto_commit_when_stable_and_pi_answers() {
  setPending("neu", "geheim1234", 0);
  update(10000, false, 0);
  uint32_t t = 20000;
  TEST_ASSERT_EQUAL(Action::None, update(t, true, t));       // verbunden, Pi antwortet
  for (uint32_t s = 30000; s < 20000 + AUTO_COMMIT_MS; s += 30000) {
    TEST_ASSERT_EQUAL(Action::None, update(s, true, s));
  }
  TEST_ASSERT_EQUAL(Action::Commit, update(20000 + AUTO_COMMIT_MS, true, 20000 + AUTO_COMMIT_MS));
}

void test_connected_but_pi_silent_rolls_back() {
  setPending("neu", "geheim1234", 0);
  update(10000, false, 0);
  // mit dem neuen AP verbunden, aber der Pi antwortet nicht (Antwortfenster abgelaufen)
  TEST_ASSERT_EQUAL(Action::None, update(20000, true, 15000));
  TEST_ASSERT_EQUAL(Action::Rollback, update(10000 + TRY_TIMEOUT_MS, true, 15000));
}

void test_cancel_reports_trying() {
  setPending("neu", "geheim1234", 0);
  TEST_ASSERT_FALSE(cancel());
  setPending("neu", "geheim1234", 0);
  update(100, false, 0);
  TEST_ASSERT_TRUE(cancel());
  TEST_ASSERT_EQUAL(State::None, state());
  TEST_ASSERT_EQUAL_STRING("", ssid());
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_validation);
  RUN_TEST(test_pending_expires_when_pi_does_not_switch);
  RUN_TEST(test_connection_loss_switches_to_new_credentials);
  RUN_TEST(test_rollback_after_timeout_without_pi);
  RUN_TEST(test_old_heartbeat_does_not_count);
  RUN_TEST(test_auto_commit_when_stable_and_pi_answers);
  RUN_TEST(test_connected_but_pi_silent_rolls_back);
  RUN_TEST(test_cancel_reports_trying);
  return UNITY_END();
}
