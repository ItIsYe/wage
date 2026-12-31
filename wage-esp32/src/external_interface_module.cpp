#include "external_interface_module.h"

#include <cstdio>
#include <HTTPClient.h>
#include <Preferences.h>
#include <cstring>

#include "config.h"
#include "nb_http.h"
#include "wifi_switch.h"

namespace {
struct ExternalTransportConfig {
  bool enabled;
  char host[64];
  uint16_t port;
  char apiPath[64];
  char apiKey[64];
};

RunDataSnapshot queueBuf[EXTERNAL_QUEUE_MAX];
size_t queueHead = 0;
size_t queueCount = 0;
uint32_t lastSendAttemptMs = 0;
char lastStatus[96] = "idle";
char firmwareVersion[32] = "unknown";
char deviceId[64] = "";
ExternalTransportConfig transportCfg{};
bool lastSendError = false;
uint32_t sendErrorEventCounter = 0;
uint32_t lastHeartbeatMs = 0;
uint32_t lastHeartbeatOkMs = 0;   // letzte erfolgreiche Heartbeat-Antwort (fuer den WLAN-Umzug)
uint32_t currentBootId = 0;
static uint8_t consecutiveFailures = 0;
static bool piOffline = false;
static bool piAnswered = false;   // der Pi hat seit dem Start mindestens einmal per HTTP geantwortet
static constexpr uint8_t OFFLINE_THRESHOLD = 3;       // nach 3 Verbindungsfehlern -> offline
// Ohne Timeout blockiert connect() bis zu 5 s die Hauptschleife (Waage reagiert nicht, LEDs stehen).
static constexpr uint16_t HTTP_CONNECT_TIMEOUT_MS = 1500;
// Wartezeit bis zum naechsten Sendeversuch; nach einer 4xx-Antwort wegen falscher Einstellung laenger
static uint32_t sendRetryIntervalMs = EXTERNAL_RETRY_INTERVAL_MS;

// Heartbeat ohne Warten (siehe nb_http.h). Laeuft auch bei bereitstehendem Glas, ohne den Messstart zu
// verzoegern. Fuer einen Rechnernamen statt einer IP bleibt der bisherige (blockierende) Weg, nur im Leerlauf.
static nbhttp::Client heartbeatClient;
static nbhttp::Transport* heartbeat = &heartbeatClient;
static constexpr uint32_t HEARTBEAT_TIMEOUT_MS = 3000;
// Ein offener Heartbeat wird hoechstens alle 5 ms weitergefuehrt (die Hauptschleife laeuft viel oefter)
static constexpr uint32_t HEARTBEAT_POLL_MS = 5;
static uint32_t lastHeartbeatPollMs = 0;

// Queue im Flash (NVS) sichern, damit Laeufe einen Neustart oder ein OTA-Update ueberleben:
//  "q"  = die neuesten bis zu 20 Laeufe, vollstaendig. Format seit "WQE2" unveraendert, damit auch eine
//         aeltere Firmware diesen Eintrag nach einem Zurueckwechseln weiter liest.
//  "q2" = die aelteren bis zu 30 Laeufe, kompakt (60 statt 136 Byte; die Event-ID wird beim Laden neu gebildet).
// Geschrieben wird erst "q2", dann "q": ein Stromausfall dazwischen erzeugt hoechstens doppelte Eintraege
// (beim Laden aussortiert, der Pi erkennt Doppelte ohnehin an der Event-ID), nie fehlende.
static constexpr size_t QUEUE_PERSIST_MAX = 20;
static_assert(EXTERNAL_QUEUE_MAX >= QUEUE_PERSIST_MAX, "Queue kleiner als der gesicherte Teil");
static constexpr size_t QUEUE_OLDER_MAX = EXTERNAL_QUEUE_MAX - QUEUE_PERSIST_MAX;
static constexpr uint32_t QUEUE_BLOB_MAGIC = 0x57514532;   // "WQE2"
static constexpr uint32_t QUEUE_OLDER_MAGIC = 0x57514331;  // "WQC1"
struct QueueBlobHeader { uint32_t magic; uint32_t runSize; uint32_t count; };
struct CompactRun {
  char deviceId[32];
  uint32_t bootId;
  uint32_t runNumber;
  uint32_t durationMs;
  float referenceWeightG;
  float minWeightG;
  float startDropThresholdG;
  float stopRiseThresholdG;
};
static_assert(sizeof(CompactRun) == 60, "CompactRun ist Teil des Flash-Formats");
static constexpr size_t QUEUE_BLOB_MAX = sizeof(QueueBlobHeader) + QUEUE_PERSIST_MAX * sizeof(RunDataSnapshot);
static constexpr size_t QUEUE_OLDER_BLOB_MAX = sizeof(QueueBlobHeader) + QUEUE_OLDER_MAX * sizeof(CompactRun);
// "q2" wird nur geschrieben, wenn danach noch so viele freie NVS-Eintraege (je 32 Byte) bleiben. Darin
// steckt die Ersatzseite, die der NVS zum Aufraeumen braucht (126 Eintraege), plus Platz fuer Einstellungen
// und WLAN-Daten. Lieber nur die neuesten 20 Laeufe sichern als Einstellungen gefaehrden.
static constexpr size_t NVS_RESERVE_ENTRIES = 192;
// Zuletzt geschriebener Inhalt je Eintrag: Unveraenderte Blobs werden nicht erneut geschrieben (Flash schonen).
struct BlobCache { bool known; bool present; uint32_t hash; };
static BlobCache newestCache{false, false, 0};
static BlobCache olderCache{false, false, 0};
static size_t queueInFlash = 0;   // so viele Laeufe der Queue liegen gerade im Flash

bool hasValidTarget() {
  return transportCfg.enabled && transportCfg.host[0] != '\0' && transportCfg.apiPath[0] != '\0';
}

void setStatus(const char* text) {
  strncpy(lastStatus, text, sizeof(lastStatus) - 1);
  lastStatus[sizeof(lastStatus) - 1] = '\0';
}

// Verbindungsebene: Pi nicht erreichbar (Timeout/Connect-Fehler). Zaehlt fuer den Offline-Modus,
// egal ob der Fehler beim Senden eines Laufs oder beim Heartbeat auftrat.
void noteLinkFailure() {
  if (consecutiveFailures < OFFLINE_THRESHOLD) consecutiveFailures++;
  if (consecutiveFailures >= OFFLINE_THRESHOLD && !piOffline) {
    piOffline = true;
    Serial.println("[NET] Pi offline erkannt, wechsle in Probe-Modus (60s Intervall)");
  }
}

// Der Pi hat geantwortet (egal mit welchem HTTP-Status): erreichbar.
void noteLinkOk() {
  if (piOffline) {
    piOffline = false;
    Serial.println("[NET] Pi wieder erreichbar, normaler Betrieb");
  }
  consecutiveFailures = 0;
}

// Anzeige-Ebene (OLED-Hinweis "Sendefehler").
void setSendError(bool hasError) {
  if (lastSendError != hasError) {
    lastSendError = hasError;
    sendErrorEventCounter++;
  }
}

uint32_t fnv1a(const uint8_t* data, size_t len) {
  uint32_t h = 2166136261u;
  for (size_t i = 0; i < len; ++i) { h ^= data[i]; h *= 16777619u; }
  return h;
}

// Schreibt einen Blob (len 0 = Eintrag entfernen), wenn er sich seit dem letzten Schreiben geaendert hat.
bool writeBlob(Preferences& p, const char* key, const uint8_t* data, size_t len, BlobCache& cache) {
  if (len == 0) {
    if (!(cache.known && !cache.present)) {
      if (p.isKey(key)) p.remove(key);
      cache = BlobCache{true, false, 0};
    }
    return true;
  }
  const uint32_t h = fnv1a(data, len);
  if (cache.known && cache.present && cache.hash == h) return true;
  const bool ok = p.putBytes(key, data, len) == len;
  cache = ok ? BlobCache{true, true, h} : BlobCache{false, false, 0};
  return ok;
}

void persistQueue() {
  Preferences p;
  if (!p.begin("runq", false)) return;
  const size_t newest = queueCount < QUEUE_PERSIST_MAX ? queueCount : QUEUE_PERSIST_MAX;
  const size_t older = queueCount - newest;
  size_t inFlash = 0;

  // 1) aeltere Laeufe, kompakt
  static uint8_t olderBlob[QUEUE_OLDER_BLOB_MAX];
  size_t olderLen = 0;
  if (older > 0) {
    const QueueBlobHeader hdr{QUEUE_OLDER_MAGIC, (uint32_t)sizeof(CompactRun), (uint32_t)older};
    memcpy(olderBlob, &hdr, sizeof(hdr));
    for (size_t i = 0; i < older; ++i) {
      const RunDataSnapshot& r = queueBuf[(queueHead + i) % EXTERNAL_QUEUE_MAX];
      CompactRun c;
      memset(&c, 0, sizeof(c));
      memcpy(c.deviceId, r.deviceId, sizeof(c.deviceId));
      c.deviceId[sizeof(c.deviceId) - 1] = '\0';
      c.bootId = r.bootId;
      c.runNumber = r.runNumber;
      c.durationMs = r.durationMs;
      c.referenceWeightG = r.referenceWeightG;
      c.minWeightG = r.minWeightG;
      c.startDropThresholdG = r.startDropThresholdG;
      c.stopRiseThresholdG = r.stopRiseThresholdG;
      memcpy(olderBlob + sizeof(hdr) + i * sizeof(CompactRun), &c, sizeof(c));
    }
    olderLen = sizeof(hdr) + older * sizeof(CompactRun);
    const bool unchanged = olderCache.known && olderCache.present && olderCache.hash == fnv1a(olderBlob, olderLen);
    // NVS schreibt erst neu und gibt dann den alten Stand frei: so viele Eintraege braucht es kurzzeitig
    const size_t needEntries = (olderLen + 31) / 32 + 4;
    if (!unchanged && p.freeEntries() < needEntries + NVS_RESERVE_ENTRIES) {
      if (!(olderCache.known && !olderCache.present)) Serial.println("[NET] NVS knapp: nur die neuesten 20 Laeufe im Flash");
      olderLen = 0;  // entfernen statt einen veralteten Stand liegen zu lassen
    }
  }
  if (writeBlob(p, "q2", olderBlob, olderLen, olderCache) && olderLen > 0) inFlash += older;

  // 2) neueste Laeufe, vollstaendig (bisheriges Format)
  static uint8_t blob[QUEUE_BLOB_MAX];
  size_t len = 0;
  if (newest > 0) {
    const QueueBlobHeader hdr{QUEUE_BLOB_MAGIC, (uint32_t)sizeof(RunDataSnapshot), (uint32_t)newest};
    memcpy(blob, &hdr, sizeof(hdr));
    for (size_t i = 0; i < newest; ++i) {
      const RunDataSnapshot& r = queueBuf[(queueHead + older + i) % EXTERNAL_QUEUE_MAX];
      memcpy(blob + sizeof(hdr) + i * sizeof(RunDataSnapshot), &r, sizeof(RunDataSnapshot));
    }
    len = sizeof(hdr) + newest * sizeof(RunDataSnapshot);
  }
  if (writeBlob(p, "q", blob, len, newestCache)) inFlash += newest;
  p.end();
  queueInFlash = inFlash;
}

// Haengt einen geladenen Lauf an; Doppelte (Stromausfall zwischen "q2" und "q") werden uebersprungen.
void appendRestored(RunDataSnapshot r) {
  r.ageKnown = false;  // millis()-Bezug ist nach dem Neustart ungueltig
  r.finishedAtMs = 0;
  for (size_t i = 0; i < queueCount; ++i) {
    if (strcmp(queueBuf[i].eventId, r.eventId) == 0) return;
  }
  if (queueCount < EXTERNAL_QUEUE_MAX) queueBuf[queueCount++] = r;
}

void restoreQueue() {
  Preferences p;
  if (!p.begin("runq", true)) return;
  // aeltere zuerst (Reihenfolge der Queue bleibt erhalten)
  const size_t olderLen = p.getBytesLength("q2");
  if (olderLen >= sizeof(QueueBlobHeader) && olderLen <= QUEUE_OLDER_BLOB_MAX) {
    static uint8_t olderBlob[QUEUE_OLDER_BLOB_MAX];
    p.getBytes("q2", olderBlob, olderLen);
    QueueBlobHeader hdr;
    memcpy(&hdr, olderBlob, sizeof(hdr));
    if (hdr.magic == QUEUE_OLDER_MAGIC && hdr.runSize == sizeof(CompactRun) &&
        hdr.count <= QUEUE_OLDER_MAX && olderLen == sizeof(hdr) + hdr.count * sizeof(CompactRun)) {
      for (uint32_t i = 0; i < hdr.count; ++i) {
        CompactRun c;
        memcpy(&c, olderBlob + sizeof(hdr) + i * sizeof(CompactRun), sizeof(c));
        c.deviceId[sizeof(c.deviceId) - 1] = '\0';
        RunDataSnapshot r;
        memset(&r, 0, sizeof(r));
        memcpy(r.deviceId, c.deviceId, sizeof(r.deviceId));
        r.bootId = c.bootId;
        r.runNumber = c.runNumber;
        r.durationMs = c.durationMs;
        r.referenceWeightG = c.referenceWeightG;
        r.minWeightG = c.minWeightG;
        r.startDropThresholdG = c.startDropThresholdG;
        r.stopRiseThresholdG = c.stopRiseThresholdG;
        formatRunEventId(r.eventId, sizeof(r.eventId), r.deviceId, r.bootId, r.runNumber);
        appendRestored(r);
      }
    }
  }
  const size_t len = p.getBytesLength("q");
  if (len >= sizeof(QueueBlobHeader) && len <= QUEUE_BLOB_MAX) {
    static uint8_t blob[QUEUE_BLOB_MAX];
    p.getBytes("q", blob, len);
    QueueBlobHeader hdr;
    memcpy(&hdr, blob, sizeof(hdr));
    // Nach einem Firmware-Update kann sich RunDataSnapshot geaendert haben: Groesse pruefen.
    if (hdr.magic == QUEUE_BLOB_MAGIC && hdr.runSize == sizeof(RunDataSnapshot) &&
        hdr.count <= QUEUE_PERSIST_MAX && len == sizeof(hdr) + hdr.count * sizeof(RunDataSnapshot)) {
      for (uint32_t i = 0; i < hdr.count; ++i) {
        RunDataSnapshot r;
        memcpy(&r, blob + sizeof(hdr) + i * sizeof(RunDataSnapshot), sizeof(r));
        r.eventId[sizeof(r.eventId) - 1] = '\0';
        r.deviceId[sizeof(r.deviceId) - 1] = '\0';
        appendRestored(r);
      }
    }
  }
  p.end();
  queueInFlash = queueCount;
  if (queueCount > 0) Serial.printf("[NET] %u Laeufe aus Flash-Queue wiederhergestellt\n", (unsigned)queueCount);
}

bool bodySignalsAccepted(const String& body) {
  if (body.length() == 0) return false;
  String compact;
  compact.reserve(body.length());
  for (size_t i = 0; i < body.length(); ++i) {
    const char c = body.charAt(i);
    if (c != ' ' && c != '\n' && c != '\r' && c != '\t') compact += c;
  }
  return compact.indexOf("\"accepted\":true") >= 0 || compact.indexOf("\"duplicate\":true") >= 0;
}


String jsonEscape(const char* text) {
  String out;
  if (text == nullptr) return out;
  out.reserve(strlen(text) + 8);
  for (const char* p = text; *p; ++p) {
    const char c = *p;
    switch (c) {
      case '\\': out += F("\\\\"); break;
      case '"': out += F("\\\""); break;
      case '\n': out += F("\\n"); break;
      case '\r': out += F("\\r"); break;
      case '\t': out += F("\\t"); break;
      default:
        if ((uint8_t)c < 0x20) {
          char buf[7];
          snprintf(buf, sizeof(buf), "\\u%04x", (unsigned)c);
          out += buf;
        } else {
          out += c;
        }
        break;
    }
  }
  return out;
}

String buildHeartbeatUrl() {
  // Heartbeat-URL: apiPath-Basis + /heartbeat
  // z.B. /api/v1/runs -> http://host:port/api/v1/runs/heartbeat
  String url = String("http://") + transportCfg.host + ":" + String(transportCfg.port);
  const bool pathHasLeadingSlash = transportCfg.apiPath[0] == '/';
  if (!pathHasLeadingSlash) url += '/';
  url += transportCfg.apiPath;
  if (url.charAt(url.length() - 1) != '/') url += '/';
  url += "heartbeat";
  return url;
}

// Pfad fuer den nicht-blockierenden Heartbeat (ohne http://host:port)
String buildHeartbeatPath() {
  String path;
  if (transportCfg.apiPath[0] != '/') path += '/';
  path += transportCfg.apiPath;
  if (path.charAt(path.length() - 1) != '/') path += '/';
  path += "heartbeat";
  return path;
}

String buildHeartbeatPayload() {
  String payload = String("{\"device_id\":\"") + jsonEscape(deviceId) + "\"";
  payload += String(",\"boot_id\":") + String(currentBootId);
  payload += String(",\"firmware_version\":\"") + jsonEscape(firmwareVersion) + "\"";
  payload += String(",\"queue_depth\":") + String(queueCount);
  // Waage kennt den Umzug in ein geaendertes Waage-WLAN (Pi darf neue Zugangsdaten vormerken)
  payload += String(",\"wifi_switch\":") + String((unsigned)wifisw::FEATURE_VERSION);
  payload += String(",\"wifi_switch_state\":") + String((unsigned)wifisw::state()) + "}";
  return payload;
}

// Ergebnis eines Heartbeats auswerten (beide Wege)
void noteHeartbeatResult(uint32_t now, int code) {
  if (code > 0) {
    piAnswered = true;
    noteLinkOk();  // der Pi hat geantwortet -> erreichbar
    if (code < 300) {
      setSendError(false);
      lastHeartbeatOkMs = now ? now : 1;
    }
  } else {
    noteLinkFailure();  // zaehlt auch im Probe-Modus fuer die Offline-Erkennung
  }
}

void pollHeartbeat(uint32_t now) {
  lastHeartbeatPollMs = now;
  const nbhttp::Poll r = heartbeat->step(now);
  if (r == nbhttp::Poll::Done) noteHeartbeatResult(now, heartbeat->status());
  else if (r == nbhttp::Poll::Failed) noteHeartbeatResult(now, -1);
}

// Bisheriger Weg fuer einen Rechnernamen als Ziel (HTTPClient loest ihn auf, blockiert dabei)
void sendHeartbeatBlocking(uint32_t now, const String& payload) {
  String url = buildHeartbeatUrl();
  HTTPClient http;
  if (!http.begin(url)) {
    noteLinkFailure();
    return;
  }
  http.setConnectTimeout(HTTP_CONNECT_TIMEOUT_MS);
  http.setTimeout(800);
  http.addHeader("Content-Type", "application/json");
  if (transportCfg.apiKey[0] != '\0') http.addHeader("X-API-Key", transportCfg.apiKey);
  const int code = http.POST((uint8_t*)payload.c_str(), payload.length());
  http.end();
  noteHeartbeatResult(now, code);
}

// 4xx, die am Lauf selbst liegen: erneutes Senden hilft nie, der Lauf wuerde die Queue dauerhaft blockieren.
// Alle anderen 4xx (404 falscher Pfad, 401/403 Schluessel, 405 ...) kommen von falschen Einstellungen -
// dann bleibt der Lauf erhalten und wird gesendet, sobald das Ziel stimmt.
bool isPayloadReject(int code) {
  return code == 400 || code == 413 || code == 415 || code == 422;
}

String buildTargetUrl() {
  String url = String("http://") + transportCfg.host + ":" + String(transportCfg.port);
  const bool pathHasLeadingSlash = transportCfg.apiPath[0] == '/';
  if (!pathHasLeadingSlash) url += '/';
  url += transportCfg.apiPath;
  return url;
}
String buildPayload(const RunDataSnapshot& run) {
  String payload;
  payload.reserve(400);
  payload += F("{\"protocol_version\":1");
  payload += F(",\"event_id\":\""); payload += jsonEscape(run.eventId); payload += '"';
  payload += F(",\"device_id\":\""); payload += jsonEscape(run.deviceId); payload += '"';
  payload += F(",\"boot_id\":"); payload += String(run.bootId);
  payload += F(",\"run_number\":"); payload += String(run.runNumber);
  payload += F(",\"time_ms\":"); payload += String(run.durationMs);
  payload += F(",\"start_weight_g\":"); payload += String(run.referenceWeightG, 3);
  payload += F(",\"min_weight_g\":"); payload += String(run.minWeightG, 3);
  payload += F(",\"start_drop_threshold_g\":"); payload += String(run.startDropThresholdG, 3);
  payload += F(",\"stop_rise_threshold_g\":"); payload += String(run.stopRiseThresholdG, 3);
  // Alter des Laufs: der Pi ordnet ihn der Person zu, die zur Messzeit aktiv war (nicht beim Eintreffen)
  if (run.ageKnown) { payload += F(",\"age_ms\":"); payload += String((uint32_t)(millis() - run.finishedAtMs)); }
  payload += F(",\"status\":\"ok\"");
  payload += F(",\"firmware_version\":\""); payload += jsonEscape(firmwareVersion); payload += '"';
  payload += F(",\"queue_depth\":"); payload += String(queueCount);
  payload += '}';
  return payload;
}

bool trySendHead() {
  if (queueCount == 0 || !hasValidTarget()) return false;
  const RunDataSnapshot& run = queueBuf[queueHead];
  String url = buildTargetUrl();

  HTTPClient http;
  if (!http.begin(url)) {
    setStatus("send fail begin");
    return false;
  }

  http.setConnectTimeout(HTTP_CONNECT_TIMEOUT_MS);
  http.setTimeout(EXTERNAL_SEND_TIMEOUT_MS);
  http.addHeader("Content-Type", "application/json");
  if (transportCfg.apiKey[0] != '\0') {
    http.addHeader("X-API-Key", transportCfg.apiKey);
  }

  const String payload = buildPayload(run);
  const int code = http.POST((uint8_t*)payload.c_str(), payload.length());
  String responseBody;
  if (code > 0) responseBody = http.getString();
  http.end();

  char statusBuf[96];
  if (code > 0) piAnswered = true;
  sendRetryIntervalMs = EXTERNAL_RETRY_INTERVAL_MS;
  if ((code >= 200 && code < 300) || bodySignalsAccepted(responseBody)) {
    queueHead = (queueHead + 1) % EXTERNAL_QUEUE_MAX;
    queueCount--;
    persistQueue();
    snprintf(statusBuf, sizeof(statusBuf), "send ok %d", code);
    setStatus(statusBuf);
    noteLinkOk();
    setSendError(false);
    return true;
  }

  if (code <= 0) {
    // Pi nicht erreichbar: spaeter erneut versuchen, zaehlt fuer die Offline-Erkennung
    snprintf(statusBuf, sizeof(statusBuf), "send fail code %d", code);
    setStatus(statusBuf);
    noteLinkFailure();
    setSendError(true);
    return false;
  }

  noteLinkOk();  // der Pi hat geantwortet
  if (isPayloadReject(code)) {
    // z.B. 422: Lauf verwerfen, damit er die Queue nicht blockiert.
    Serial.printf("[NET] Lauf %s verworfen (HTTP %d)\n", run.eventId, code);
    queueHead = (queueHead + 1) % EXTERNAL_QUEUE_MAX;
    queueCount--;
    persistQueue();
    snprintf(statusBuf, sizeof(statusBuf), "dropped http %d", code);
  } else if (code >= 400 && code < 500 && code != 408 && code != 429) {
    // Einstellungsfehler: Lauf behalten, seltener erneut versuchen
    Serial.printf("[NET] Lauf %s nicht angenommen (HTTP %d) - Ziel pruefen, Lauf bleibt gespeichert\n", run.eventId, code);
    sendRetryIntervalMs = EXTERNAL_REJECT_RETRY_MS;
    snprintf(statusBuf, sizeof(statusBuf), "send fail http %d - Ziel pruefen", code);
  } else {
    snprintf(statusBuf, sizeof(statusBuf), "send fail http %d", code);
  }
  setStatus(statusBuf);
  setSendError(true);
  return false;
}
}  // namespace

void externalInterfaceInit(const RuntimeConfig& cfg, const char* fwVersion, uint32_t bootId) {
  memset(queueBuf, 0, sizeof(queueBuf));
  queueHead = 0;
  queueCount = 0;
  lastSendAttemptMs = 0;
  lastHeartbeatMs = 0;  // direkt nach dem Start einen Heartbeat senden
  lastHeartbeatOkMs = 0;
  lastSendError = false;
  sendErrorEventCounter = 0;
  currentBootId = bootId;
  heartbeat->cancel();
  piAnswered = false;
  sendRetryIntervalMs = EXTERNAL_RETRY_INTERVAL_MS;
  newestCache = BlobCache{false, false, 0};
  olderCache = BlobCache{false, false, 0};
  queueInFlash = 0;
  restoreQueue();
  externalInterfaceUpdateConfig(cfg);
  if (fwVersion != nullptr) {
    strncpy(firmwareVersion, fwVersion, sizeof(firmwareVersion) - 1);
    firmwareVersion[sizeof(firmwareVersion) - 1] = '\0';
  }
  setStatus("ready");
  noteLinkOk();
  setSendError(false);
}

void externalInterfaceUpdateConfig(const RuntimeConfig& cfg) {
  const bool targetChanged = transportCfg.port != cfg.externalPort ||
                             strncmp(transportCfg.host, cfg.externalHost, sizeof(transportCfg.host) - 1) != 0 ||
                             strncmp(transportCfg.apiPath, cfg.externalApiPath, sizeof(transportCfg.apiPath) - 1) != 0;
  if (targetChanged) {
    heartbeat->cancel();
    sendRetryIntervalMs = EXTERNAL_RETRY_INTERVAL_MS;  // neues Ziel: gleich wieder versuchen
    lastSendAttemptMs = 0;
  }
  transportCfg.enabled = cfg.externalEnabled;
  strncpy(transportCfg.host, cfg.externalHost, sizeof(transportCfg.host) - 1);
  transportCfg.host[sizeof(transportCfg.host) - 1] = '\0';
  transportCfg.port = cfg.externalPort;
  strncpy(transportCfg.apiPath, cfg.externalApiPath, sizeof(transportCfg.apiPath) - 1);
  transportCfg.apiPath[sizeof(transportCfg.apiPath) - 1] = '\0';
  strncpy(transportCfg.apiKey, cfg.externalApiKey, sizeof(transportCfg.apiKey) - 1);
  transportCfg.apiKey[sizeof(transportCfg.apiKey) - 1] = '\0';
  // Geraete-Name fuer den Heartbeat; wirkt ohne Neustart
  strncpy(deviceId, cfg.deviceId, sizeof(deviceId) - 1);
  deviceId[sizeof(deviceId) - 1] = '\0';
}

bool externalInterfaceEnqueueRun(const RunDataSnapshot& snapshot) {
  // Schnittstelle aus: kein Ziel, Lauf wird nicht gepuffert
  if (!transportCfg.enabled) return false;
  bool droppedOldest = false;
  if (queueCount >= EXTERNAL_QUEUE_MAX) {
    queueHead = (queueHead + 1) % EXTERNAL_QUEUE_MAX;
    queueCount--;
    droppedOldest = true;
  }
  const size_t pos = (queueHead + queueCount) % EXTERNAL_QUEUE_MAX;
  queueBuf[pos] = snapshot;
  queueCount++;
  persistQueue();
  setStatus(droppedOldest ? "queue full dropped oldest" : "queued");
  return true;
}

void externalInterfaceService(uint32_t now, bool safeToRetry, bool heartbeatAllowed) {
  if (!transportCfg.enabled) {
    // Bereits gepufferte Laeufe bleiben erhalten und werden nach dem Wiedereinschalten gesendet
    // (frueher wurden sie beim Ausschalten kommentarlos geloescht).
    heartbeat->cancel();
    setStatus("disabled");
    setSendError(false);
    return;
  }
  // Laufenden Heartbeat weiterfuehren: kehrt sofort zurueck, auch waehrend einer Messung
  if (heartbeat->busy() && (now - lastHeartbeatPollMs) >= HEARTBEAT_POLL_MS) pollHeartbeat(now);

  // Im Offline-Modus: nur alle 60s einen kurzen Probe-Heartbeat senden
  // Im Online-Modus: normaler Heartbeat alle 30s
  const uint32_t heartbeatInterval = piOffline ? OFFLINE_PROBE_INTERVAL_MS : HEARTBEAT_INTERVAL_MS;
  const bool heartbeatDue = lastHeartbeatMs == 0 || (now - lastHeartbeatMs) >= heartbeatInterval;
  if (heartbeatDue && hasValidTarget() && !heartbeat->busy()) {
    const bool nonBlocking = nbhttp::isIpv4Literal(transportCfg.host);
    if (nonBlocking ? (safeToRetry || heartbeatAllowed) : safeToRetry) {
      lastHeartbeatMs = now;
      const String payload = buildHeartbeatPayload();
      if (nonBlocking) {
        const String path = buildHeartbeatPath();
        if (heartbeat->start(transportCfg.host, transportCfg.port, path.c_str(), transportCfg.apiKey,
                             payload.c_str(), now, HEARTBEAT_TIMEOUT_MS)) {
          pollHeartbeat(now);
        } else {
          noteHeartbeatResult(now, -1);
        }
      } else {
        sendHeartbeatBlocking(now, payload);
      }
    }
  }

  // Im Offline-Modus: Queue nicht abarbeiten (würde nur blockieren)
  if (piOffline) {
    setStatus("offline - probe alle 60s");
    return;
  }

  if (queueCount == 0) return;
  if (!hasValidTarget()) {
    setStatus("no target");
    setSendError(true);
    return;
  }
  if (!safeToRetry) return;
  if (lastSendAttemptMs != 0 && (now - lastSendAttemptMs) < sendRetryIntervalMs) return;
  lastSendAttemptMs = now;
  (void)trySendHead();
}

size_t externalInterfaceQueueDepth() { return queueCount; }
size_t externalInterfaceQueueInFlash() { return queueInFlash; }
bool externalInterfacePiAnswered() { return piAnswered; }
bool externalInterfaceHasTarget() { return hasValidTarget(); }
void externalInterfaceSetHeartbeatTransport(nbhttp::Transport* transport) {
  heartbeat->cancel();
  heartbeat = transport != nullptr ? transport : &heartbeatClient;
}
uint32_t externalInterfaceLastHeartbeatOkMs() { return lastHeartbeatOkMs; }
void externalInterfaceRequestHeartbeat() { lastHeartbeatMs = 0; }

const char* externalInterfaceLastStatus() { return lastStatus; }
bool externalInterfaceHasSendError() { return lastSendError; }
uint32_t externalInterfaceErrorEventCounter() { return sendErrorEventCounter; }
