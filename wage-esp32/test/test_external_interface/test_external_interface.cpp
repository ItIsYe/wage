// Native Tests fuer die Lauf-Queue (4xx-Regeln, Offline-Erkennung, Flash-Persistenz) und den Heartbeat.
#include <unity.h>
#include <deque>
#include "external_interface_module.h"
#include "config.h"
#include "nb_http.h"
#include "HTTPClient.h"
#include "Preferences.h"

// Ersatz fuer den nicht-blockierenden Heartbeat-Client. Pro Heartbeat wird ein Ergebnis aus der Liste
// genommen (leer = 201): >0 HTTP-Status, -1 Verbindungsfehler, -2 start() scheitert sofort.
// pendingSteps: so viele step()-Aufrufe bleibt die Anfrage offen, bevor das Ergebnis kommt.
struct FakeHeartbeat : nbhttp::Transport {
  std::deque<int> codes;
  int pendingSteps = 0;
  int starts = 0;
  std::string lastBody, lastPath;
  bool running = false;
  int current = 0, left = 0, st = 0;
  bool start(const char*, uint16_t, const char* path, const char*, const char* body, uint32_t, uint32_t) override {
    starts++; lastBody = body; lastPath = path;
    current = codes.empty() ? 201 : codes.front();
    if (!codes.empty()) codes.pop_front();
    if (current == -2) return false;
    running = true; left = pendingSteps; return true;
  }
  nbhttp::Poll step(uint32_t) override {
    if (!running) return nbhttp::Poll::Idle;
    if (left-- > 0) return nbhttp::Poll::Pending;
    running = false;
    if (current < 0) return nbhttp::Poll::Failed;
    st = current; return nbhttp::Poll::Done;
  }
  void cancel() override { running = false; }
  bool busy() const override { return running; }
  int status() const override { return st; }
};
static FakeHeartbeat hb;

static RuntimeConfig cfg() {
  RuntimeConfig c{};
  c.externalEnabled = true;
  strcpy(c.externalHost, "192.168.50.1"); c.externalPort = 8000; strcpy(c.externalApiPath, "/api/v1/runs");
  strcpy(c.deviceId, "waage-01");
  return c;
}
static RunDataSnapshot run(uint32_t n) {
  RunDataSnapshot r{}; r.runNumber = n; r.bootId = 7; r.durationMs = 1000 + n; r.ageKnown = true; r.finishedAtMs = 0;
  r.referenceWeightG = 400.5f + n; r.minWeightG = 20.25f; r.startDropThresholdG = 30.0f; r.stopRiseThresholdG = 5.5f;
  strcpy(r.deviceId, "waage-01"); formatRunEventId(r.eventId, sizeof r.eventId, r.deviceId, r.bootId, n); return r;
}
static void tick(int times, bool safe = true) {
  for (int i = 0; i < times; ++i) { stubMillis() += EXTERNAL_RETRY_INTERVAL_MS + 1; externalInterfaceService(stubMillis(), safe); }
}
static void fresh() {
  nvsStore().clear(); nvsFreeEntries() = 500; nvsWrites() = 0;
  httpStub() = HttpStubState(); hb = FakeHeartbeat();
  externalInterfaceSetHeartbeatTransport(&hb);
  stubMillis() = 100000; externalInterfaceInit(cfg(), "test", 7);
}
static void reboot(uint32_t bootId) { externalInterfaceInit(cfg(), "test", bootId); }  // RAM weg, NVS bleibt

void setUp() {}
void tearDown() {}

void test_success_empties_queue() {
  fresh(); externalInterfaceEnqueueRun(run(1)); externalInterfaceEnqueueRun(run(2));
  tick(2);
  TEST_ASSERT_EQUAL_UINT32(0, externalInterfaceQueueDepth());
}

// Regression: ein 422 hat frueher die Queue dauerhaft blockiert.
void test_422_is_dropped_and_does_not_block() {
  fresh(); httpStub().codes = {422, 201};
  externalInterfaceEnqueueRun(run(1)); externalInterfaceEnqueueRun(run(2));
  tick(2);
  TEST_ASSERT_EQUAL_UINT32(0, externalInterfaceQueueDepth());
}

// Datenfehler: verwerfen (sonst blockiert der Lauf die Queue fuer immer)
void test_payload_errors_are_dropped() {
  const int codes[] = {400, 413, 415, 422};
  for (int code : codes) {
    fresh(); httpStub().codes = {code};
    externalInterfaceEnqueueRun(run(1));
    tick(1);
    TEST_ASSERT_EQUAL_UINT32_MESSAGE(0, externalInterfaceQueueDepth(), "Datenfehler muss verworfen werden");
  }
}

// Punkt 01: 404/401/403/405 ... kommen von falschen Einstellungen. Lauf bleibt erhalten.
void test_config_errors_keep_run() {
  const int codes[] = {401, 403, 404, 405, 409, 410};
  for (int code : codes) {
    fresh(); httpStub().codes = {code, code};
    externalInterfaceEnqueueRun(run(1));
    tick(2);
    TEST_ASSERT_EQUAL_UINT32_MESSAGE(1, externalInterfaceQueueDepth(), "Lauf darf nicht verloren gehen");
    TEST_ASSERT_TRUE(externalInterfaceHasSendError());
    TEST_ASSERT_TRUE(strstr(externalInterfaceLastStatus(), "Ziel pruefen") != nullptr);
  }
}

// Nach einem Einstellungsfehler seltener versuchen (30 s), dann klappt es mit dem richtigen Ziel.
void test_config_error_backs_off_and_retries() {
  fresh(); httpStub().codes = {404};
  externalInterfaceEnqueueRun(run(1));
  tick(1);
  const int postsAfterFirst = httpStub().posts;
  tick(3);                                                  // 15 s: noch kein neuer Versuch
  TEST_ASSERT_EQUAL_INT(postsAfterFirst, httpStub().posts);
  stubMillis() += EXTERNAL_REJECT_RETRY_MS; externalInterfaceService(stubMillis(), true);
  TEST_ASSERT_EQUAL_INT(postsAfterFirst + 1, httpStub().posts);
  TEST_ASSERT_EQUAL_UINT32(0, externalInterfaceQueueDepth());
}

// Neues Ziel eingetragen: sofort wieder versuchen, nicht erst nach 30 s
void test_new_target_resets_backoff() {
  fresh(); httpStub().codes = {404};
  externalInterfaceEnqueueRun(run(1));
  tick(1);
  RuntimeConfig c = cfg(); strcpy(c.externalApiPath, "/api/v1/runs/");
  externalInterfaceUpdateConfig(c);
  stubMillis() += 1; externalInterfaceService(stubMillis(), true);
  TEST_ASSERT_EQUAL_UINT32(0, externalInterfaceQueueDepth());
}

void test_500_is_retried() {
  fresh(); httpStub().codes = {500, 201};
  externalInterfaceEnqueueRun(run(1));
  tick(1); TEST_ASSERT_EQUAL_UINT32(1, externalInterfaceQueueDepth());
  tick(1); TEST_ASSERT_EQUAL_UINT32(0, externalInterfaceQueueDepth());
}

void test_connection_failures_switch_to_offline_probe() {
  fresh(); httpStub().codes = {-1, -1, -1, -1, -1, -1, -1, -1};
  hb.codes = {-1, -1, -1, -1, -1, -1};
  externalInterfaceEnqueueRun(run(1));
  tick(3);                               // Verbindungsfehler -> offline
  int postsBefore = httpStub().posts;
  tick(2);                               // offline: die Queue wird nicht bei jedem Tick versucht
  TEST_ASSERT_TRUE(httpStub().posts - postsBefore < 2);
  TEST_ASSERT_EQUAL_UINT32(1, externalInterfaceQueueDepth());
}

void test_queue_survives_reboot() {
  fresh(); externalInterfaceEnqueueRun(run(1)); externalInterfaceEnqueueRun(run(2));
  reboot(8);
  TEST_ASSERT_EQUAL_UINT32(2, externalInterfaceQueueDepth());
  httpStub().codes = {201, 201}; tick(2);
  TEST_ASSERT_EQUAL_UINT32(0, externalInterfaceQueueDepth());
  reboot(9);
  TEST_ASSERT_EQUAL_UINT32(0, externalInterfaceQueueDepth());  // gesendet -> nicht erneut wiederhergestellt
}

// Punkt 04: alle 50 Laeufe ueberstehen einen Neustart, in der richtigen Reihenfolge und unveraendert.
void test_all_50_runs_survive_reboot_in_order() {
  fresh();
  for (uint32_t n = 1; n <= EXTERNAL_QUEUE_MAX; ++n) externalInterfaceEnqueueRun(run(n));
  TEST_ASSERT_EQUAL_UINT32(EXTERNAL_QUEUE_MAX, externalInterfaceQueueInFlash());
  reboot(8);
  TEST_ASSERT_EQUAL_UINT32(EXTERNAL_QUEUE_MAX, externalInterfaceQueueDepth());
  for (uint32_t n = 1; n <= EXTERNAL_QUEUE_MAX; ++n) {
    httpStub().codes = {201}; tick(1);
    const std::string& b = httpStub().lastBody;
    char expect[96];
    snprintf(expect, sizeof expect, "\"event_id\":\"waage-01-7-%u\"", (unsigned)n);
    TEST_ASSERT_TRUE_MESSAGE(b.find(expect) != std::string::npos, expect);
    snprintf(expect, sizeof expect, "\"time_ms\":%u", (unsigned)(1000 + n));
    TEST_ASSERT_TRUE(b.find(expect) != std::string::npos);
    snprintf(expect, sizeof expect, "\"start_weight_g\":%.3f", 400.5f + n);
    TEST_ASSERT_TRUE(b.find(expect) != std::string::npos);
    TEST_ASSERT_TRUE(b.find("\"min_weight_g\":20.250") != std::string::npos);
    TEST_ASSERT_TRUE(b.find("\"stop_rise_threshold_g\":5.500") != std::string::npos);
    TEST_ASSERT_TRUE(b.find("\"device_id\":\"waage-01\"") != std::string::npos);
    TEST_ASSERT_TRUE(b.find("\"age_ms\"") == std::string::npos);
  }
  TEST_ASSERT_EQUAL_UINT32(0, externalInterfaceQueueDepth());
  TEST_ASSERT_FALSE(nvsStore().count("runq/q2") > 0);
}

// Volle Queue: der aelteste Lauf faellt raus, im Flash steht danach genau der RAM-Stand.
void test_full_queue_drops_oldest_also_in_flash() {
  fresh();
  for (uint32_t n = 1; n <= EXTERNAL_QUEUE_MAX + 3; ++n) externalInterfaceEnqueueRun(run(n));
  reboot(8);
  TEST_ASSERT_EQUAL_UINT32(EXTERNAL_QUEUE_MAX, externalInterfaceQueueDepth());
  httpStub().codes = {201}; tick(1);
  TEST_ASSERT_TRUE(httpStub().lastBody.find("\"event_id\":\"waage-01-7-4\"") != std::string::npos);
}

// Abwaertskompatibel: "q" steht im bisherigen Format mit den neuesten 20 (das liest auch eine aeltere Firmware).
void test_newest_20_keep_old_format() {
  fresh();
  for (uint32_t n = 1; n <= 30; ++n) externalInterfaceEnqueueRun(run(n));
  const std::vector<uint8_t>& q = nvsStore()["runq/q"];
  uint32_t hdr[3]; memcpy(hdr, q.data(), sizeof hdr);
  TEST_ASSERT_EQUAL_HEX32(0x57514532, hdr[0]);
  TEST_ASSERT_EQUAL_UINT32(sizeof(RunDataSnapshot), hdr[1]);
  TEST_ASSERT_EQUAL_UINT32(20, hdr[2]);
  RunDataSnapshot first; memcpy(&first, q.data() + sizeof hdr, sizeof first);
  TEST_ASSERT_EQUAL_STRING("waage-01-7-11", first.eventId);
  TEST_ASSERT_EQUAL_UINT32(10 * 60 + 12, nvsStore()["runq/q2"].size());
}

// Uebernahme nach dem Update: ein von der bisherigen Firmware geschriebener "q"-Eintrag wird gelesen.
void test_restores_queue_written_by_old_firmware() {
  fresh();
  uint32_t hdr[3] = {0x57514532, (uint32_t)sizeof(RunDataSnapshot), 3};
  std::vector<uint8_t> blob(sizeof hdr + 3 * sizeof(RunDataSnapshot));
  memcpy(blob.data(), hdr, sizeof hdr);
  for (uint32_t i = 0; i < 3; ++i) { RunDataSnapshot r = run(100 + i); memcpy(blob.data() + sizeof hdr + i * sizeof r, &r, sizeof r); }
  nvsStore()["runq/q"] = blob;
  reboot(8);
  TEST_ASSERT_EQUAL_UINT32(3, externalInterfaceQueueDepth());
  httpStub().codes = {201}; tick(1);
  TEST_ASSERT_TRUE(httpStub().lastBody.find("\"event_id\":\"waage-01-7-100\"") != std::string::npos);
}

// Stromausfall zwischen "q2" und "q": doppelte Eintraege werden beim Laden aussortiert.
void test_duplicates_between_entries_are_removed() {
  fresh();
  for (uint32_t n = 1; n <= 21; ++n) externalInterfaceEnqueueRun(run(n));   // q2 = [1], q = [2..21]
  // Zustand vor dem Verschieben von Lauf 1: q hatte noch [1..20] -> Lauf 1 steht in beiden Eintraegen
  uint32_t hdr[3] = {0x57514532, (uint32_t)sizeof(RunDataSnapshot), 20};
  std::vector<uint8_t> blob(sizeof hdr + 20 * sizeof(RunDataSnapshot));
  memcpy(blob.data(), hdr, sizeof hdr);
  for (uint32_t i = 0; i < 20; ++i) { RunDataSnapshot r = run(1 + i); memcpy(blob.data() + sizeof hdr + i * sizeof r, &r, sizeof r); }
  nvsStore()["runq/q"] = blob;
  reboot(8);
  TEST_ASSERT_EQUAL_UINT32(20, externalInterfaceQueueDepth());
}

// NVS knapp: die aelteren werden nicht geschrieben (Einstellungen haben Vorrang), die neuesten 20 schon.
void test_low_nvs_keeps_only_newest_20() {
  fresh(); nvsFreeEntries() = 150;
  for (uint32_t n = 1; n <= 30; ++n) externalInterfaceEnqueueRun(run(n));
  TEST_ASSERT_FALSE(nvsStore().count("runq/q2") > 0);
  TEST_ASSERT_EQUAL_UINT32(20, externalInterfaceQueueInFlash());
  TEST_ASSERT_EQUAL_UINT32(30, externalInterfaceQueueDepth());   // im RAM bleiben alle
  nvsFreeEntries() = 500;
  externalInterfaceEnqueueRun(run(31));
  TEST_ASSERT_TRUE(nvsStore().count("runq/q2") > 0);
  TEST_ASSERT_EQUAL_UINT32(31, externalInterfaceQueueInFlash());
}

// Unveraenderte Eintraege werden nicht neu geschrieben (Flash schonen): Senden aus "q2" laesst "q" in Ruhe.
void test_unchanged_blob_is_not_rewritten() {
  fresh();
  for (uint32_t n = 1; n <= 25; ++n) externalInterfaceEnqueueRun(run(n));
  nvsWrites() = 0;
  httpStub().codes = {201}; tick(1);   // Lauf 1 (steht in q2) gesendet
  TEST_ASSERT_EQUAL_INT(1, nvsWrites());
}

void test_payload_has_age_and_boot() {
  fresh(); stubMillis() = 5000; externalInterfaceEnqueueRun(run(1)); httpStub().codes = {201}; tick(1);
  TEST_ASSERT_TRUE(httpStub().lastBody.find("\"age_ms\":") != std::string::npos);
  TEST_ASSERT_TRUE(httpStub().lastBody.find("\"boot_id\":7") != std::string::npos);
}

void test_restored_runs_have_no_age() {
  fresh(); externalInterfaceEnqueueRun(run(1));
  reboot(8);
  httpStub().codes = {201}; tick(1);
  TEST_ASSERT_TRUE(httpStub().lastBody.find("\"age_ms\"") == std::string::npos);
}

// Ausschalten der Schnittstelle loescht die Queue nicht mehr; neue Laeufe werden dann nicht gepuffert.
void test_disable_keeps_queue_and_rejects_new_runs() {
  fresh(); httpStub().codes = {-1, -1, -1, -1};
  externalInterfaceEnqueueRun(run(1));
  RuntimeConfig off = cfg(); off.externalEnabled = false;
  externalInterfaceUpdateConfig(off);
  tick(2);
  TEST_ASSERT_EQUAL_UINT32(1, externalInterfaceQueueDepth());
  TEST_ASSERT_FALSE(externalInterfaceEnqueueRun(run(2)));
  TEST_ASSERT_EQUAL_UINT32(1, externalInterfaceQueueDepth());
  httpStub().codes = {201, 201, 201};
  externalInterfaceUpdateConfig(cfg());
  tick(1);
  TEST_ASSERT_EQUAL_UINT32(0, externalInterfaceQueueDepth());
}

// Neuer Geraete-Name wirkt sofort im Heartbeat (vorher erst nach Neustart).
void test_heartbeat_uses_new_device_id() {
  fresh();
  RuntimeConfig c = cfg(); strcpy(c.deviceId, "waage-kueche");
  externalInterfaceUpdateConfig(c);
  tick(1);
  TEST_ASSERT_TRUE(hb.lastBody.find("\"device_id\":\"waage-kueche\"") != std::string::npos);
  TEST_ASSERT_EQUAL_STRING("/api/v1/runs/heartbeat", hb.lastPath.c_str());
}

void test_heartbeat_reports_wifi_switch_and_ok_time() {
  fresh();
  tick(1);
  TEST_ASSERT_TRUE(hb.lastBody.find("\"wifi_switch\":1") != std::string::npos);
  TEST_ASSERT_TRUE(hb.lastBody.find("\"wifi_switch_state\":0") != std::string::npos);
  TEST_ASSERT_EQUAL_UINT32(stubMillis(), externalInterfaceLastHeartbeatOkMs());
  hb.codes = {-1};
  uint32_t ok = externalInterfaceLastHeartbeatOkMs();
  stubMillis() += HEARTBEAT_INTERVAL_MS + 1; externalInterfaceService(stubMillis(), true);
  TEST_ASSERT_EQUAL_UINT32(ok, externalInterfaceLastHeartbeatOkMs());   // Fehler aendert nichts
}

// Punkt 03: Heartbeat laeuft auch bei bereitstehendem Glas, ohne dass ein Aufruf auf die Antwort wartet.
void test_heartbeat_runs_outside_idle_without_waiting() {
  fresh(); hb.pendingSteps = 3;
  stubMillis() += 1; externalInterfaceService(stubMillis(), false, true);   // Bereit-Zustand
  TEST_ASSERT_EQUAL_INT(1, hb.starts);
  TEST_ASSERT_TRUE(hb.busy());                                             // offen, aber zurueckgekehrt
  TEST_ASSERT_EQUAL_UINT32(0, externalInterfaceLastHeartbeatOkMs());
  for (int i = 0; i < 3; ++i) { stubMillis() += 10; externalInterfaceService(stubMillis(), false, false); }  // z.B. Messung
  TEST_ASSERT_FALSE(hb.busy());
  TEST_ASSERT_TRUE(externalInterfaceLastHeartbeatOkMs() != 0);
  TEST_ASSERT_TRUE(externalInterfacePiAnswered());
  TEST_ASSERT_EQUAL_INT(1, hb.starts);                                     // waehrend der Messung kein neuer
}

// Waehrend einer Messung (heartbeatAllowed=false, nicht im Leerlauf) startet kein Heartbeat.
void test_no_heartbeat_start_during_timing() {
  fresh();
  stubMillis() += 1; externalInterfaceService(stubMillis(), false, false);
  TEST_ASSERT_EQUAL_INT(0, hb.starts);
}

// Rechnername statt IP: bisheriger Weg, nur im Leerlauf.
void test_hostname_target_uses_blocking_path_only_when_idle() {
  fresh();
  RuntimeConfig c = cfg(); strcpy(c.externalHost, "wage-pi.local");
  externalInterfaceUpdateConfig(c);
  stubMillis() += 1; externalInterfaceService(stubMillis(), false, true);
  TEST_ASSERT_EQUAL_INT(0, hb.starts);
  TEST_ASSERT_EQUAL_INT(0, httpStub().posts);
  stubMillis() += 1; externalInterfaceService(stubMillis(), true, false);
  TEST_ASSERT_EQUAL_INT(0, hb.starts);
  TEST_ASSERT_EQUAL_INT(1, httpStub().posts);
  TEST_ASSERT_TRUE(httpStub().lastBody.find("\"wifi_switch\"") != std::string::npos);
}

void test_heartbeat_failures_count_for_offline() {
  fresh(); hb.codes = {-1, -2, -1};
  for (int i = 0; i < 3; ++i) { stubMillis() += HEARTBEAT_INTERVAL_MS + 1; externalInterfaceService(stubMillis(), true); }
  TEST_ASSERT_TRUE(strstr(externalInterfaceLastStatus(), "offline") != nullptr);
  TEST_ASSERT_FALSE(externalInterfacePiAnswered());
}

// Auch ein Fehlerstatus (z.B. 404 durch falschen Pfad) zaehlt als "Pi hat geantwortet".
void test_any_http_answer_counts_as_answered() {
  fresh(); hb.codes = {404};
  tick(1);
  TEST_ASSERT_TRUE(externalInterfacePiAnswered());
  TEST_ASSERT_EQUAL_UINT32(0, externalInterfaceLastHeartbeatOkMs());
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_success_empties_queue);
  RUN_TEST(test_422_is_dropped_and_does_not_block);
  RUN_TEST(test_payload_errors_are_dropped);
  RUN_TEST(test_config_errors_keep_run);
  RUN_TEST(test_config_error_backs_off_and_retries);
  RUN_TEST(test_new_target_resets_backoff);
  RUN_TEST(test_500_is_retried);
  RUN_TEST(test_connection_failures_switch_to_offline_probe);
  RUN_TEST(test_queue_survives_reboot);
  RUN_TEST(test_all_50_runs_survive_reboot_in_order);
  RUN_TEST(test_full_queue_drops_oldest_also_in_flash);
  RUN_TEST(test_newest_20_keep_old_format);
  RUN_TEST(test_restores_queue_written_by_old_firmware);
  RUN_TEST(test_duplicates_between_entries_are_removed);
  RUN_TEST(test_low_nvs_keeps_only_newest_20);
  RUN_TEST(test_unchanged_blob_is_not_rewritten);
  RUN_TEST(test_payload_has_age_and_boot);
  RUN_TEST(test_restored_runs_have_no_age);
  RUN_TEST(test_disable_keeps_queue_and_rejects_new_runs);
  RUN_TEST(test_heartbeat_uses_new_device_id);
  RUN_TEST(test_heartbeat_reports_wifi_switch_and_ok_time);
  RUN_TEST(test_heartbeat_runs_outside_idle_without_waiting);
  RUN_TEST(test_no_heartbeat_start_during_timing);
  RUN_TEST(test_hostname_target_uses_blocking_path_only_when_idle);
  RUN_TEST(test_heartbeat_failures_count_for_offline);
  RUN_TEST(test_any_http_answer_counts_as_answered);
  externalInterfaceSetHeartbeatTransport(nullptr);
  return UNITY_END();
}
