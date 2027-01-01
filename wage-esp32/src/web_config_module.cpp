#include "web_config_module.h"

#include <WiFi.h>
#include <WebServer.h>
#include <Preferences.h>
#include <mbedtls/sha256.h>

#include "config.h"
#include "display_module.h"
#include "external_interface_module.h"
#include "led_module.h"
#include "ota_module.h"
#include "fw_safety.h"
#include "wifi_switch.h"

extern State state;
extern ErrCode err;
extern RuntimeConfig activeConfig;

#ifndef FIRMWARE_VERSION
#define FIRMWARE_VERSION "dev"
#endif
static const char* FIRMWARE_VERSION_STR = FIRMWARE_VERSION;
// Aus main.cpp
extern const char* errToStr(ErrCode e);
extern const char* stateToStr(State s);

static RuntimeConfig pendingConfig;
static bool pendingConfigValid = false;
static bool wifiApMode = false;
static String networkInfo;
static WebServer server(WEB_SERVER_PORT);
static Preferences prefs;
static bool resetRequested = false;
static bool restartRequested = false;
static String resetStatusMsg;
static uint32_t lastWebServiceMs = 0;
static uint32_t lastReconnectAttemptMs = 0;
static constexpr uint32_t RECONNECT_INTERVAL_MS = 10000;
static const uint32_t STANDBY_MIN_S = 5U;
static const uint32_t STANDBY_MAX_S = 300U;
static const uint32_t STANDBY_MIN_MS = STANDBY_MIN_S * 1000U;
static const uint32_t STANDBY_MAX_MS = STANDBY_MAX_S * 1000U;
static const uint32_t STANDBY_FRAME_MIN_MS = 30U;
static const uint32_t STANDBY_FRAME_MAX_MS = 1000U;
static const uint32_t STANDBY_CHANGE_MIN_LIMIT_MS = 100U;
static const uint32_t STANDBY_CHANGE_MAX_LIMIT_MS = 5000U;
static const uint32_t WIFI_CONNECT_TIMEOUT_MIN_MS = 3000U;
static const uint32_t WIFI_CONNECT_TIMEOUT_MAX_MS = 30000U;

static String wifiDiagSsid;
static String wifiDiagStatusText = "not attempted";
static int wifiDiagStatusCode = -1;
static bool wifiDiagStaAttempted = false;
static bool wifiDiagStaConnected = false;
static bool wifiDiagStaticIpRequested = false;
static bool wifiDiagStaticIpConfigOk = false;
static bool wifiDiagFallbackApStarted = false;
static uint32_t wifiDiagAttemptAtMs = 0;
static uint32_t wifiDiagAttemptDurationMs = 0;
static String wifiDiagLocalIp;
static String wifiDiagGatewayIp;
static String wifiDiagDnsIp;

static const char* wifiStatusToText(wl_status_t status) {
  switch (status) {
    case WL_IDLE_STATUS: return "WL_IDLE_STATUS";
    case WL_NO_SSID_AVAIL: return "WL_NO_SSID_AVAIL";
    case WL_SCAN_COMPLETED: return "WL_SCAN_COMPLETED";
    case WL_CONNECTED: return "WL_CONNECTED";
    case WL_CONNECT_FAILED: return "WL_CONNECT_FAILED";
    case WL_CONNECTION_LOST: return "WL_CONNECTION_LOST";
    case WL_DISCONNECTED: return "WL_DISCONNECTED";
    default: return "WL_UNKNOWN";
  }
}

static void disableDebugModesNow() {
  ledRing1DiagnosticStop();
  activeConfig.oledDebugMode = false;
  activeConfig.debugMode = false;
  activeConfig.pixelDebugAllOn = false;
  activeConfig.ring1DiagnosticMode = false;
  activeConfig.ring2DebugAllOn = false;
  pendingConfig = activeConfig;
  pendingConfigValid = false;
  webConfigSaveToPrefs(activeConfig);
}

static String htmlEscape(const String& in) {
  String out;
  out.reserve(in.length() + 16);
  for (size_t i = 0; i < in.length(); ++i) {
    const char c = in.charAt(i);
    if (c == '&') out += F("&amp;");
    else if (c == '<') out += F("&lt;");
    else if (c == '>') out += F("&gt;");
    else if (c == '"') out += F("&quot;");
    else if (c == '\'') out += F("&#39;");
    else out += c;
  }
  return out;
}

static bool isConfigApplyAllowedState() {
  return (state == State::IDLE_WAIT_GLASS || state == State::STANDBY);
}

static bool parseFloatArg(const char* key, float& out) {
  if (!server.hasArg(key)) return false;
  const String v = server.arg(key);
  if (v.length() == 0) return false;
  out = v.toFloat();
  return true;
}

static bool parseUIntArg(const char* key, uint32_t& out) {
  if (!server.hasArg(key)) return false;
  const String v = server.arg(key);
  if (v.length() == 0) return false;
  const long parsed = v.toInt();
  out = parsed < 0 ? 0xFFFFFFFFUL : (uint32_t)parsed;  // negativ -> faellt bei der Bereichspruefung durch
  return true;
}

static bool parseU8Arg(const char* key, uint8_t& out) {
  uint32_t tmp = 0;
  if (!parseUIntArg(key, tmp)) return false;
  // Werte > 255 nicht abschneiden (300 wurde sonst zu 44 und bestand die Pruefung)
  out = (uint8_t)(tmp > 255U ? 255U : tmp);
  return true;
}

static bool parseBoolArg(const char* key, bool& out) {
  out = server.hasArg(key);
  return true;
}

static bool parseIpAddress(const String& input, IPAddress& out) {
  return out.fromString(input);
}

static String renderConfigPage(const RuntimeConfig& c, const String& errorMsg = "") {
  String h;
  h.reserve(11000);
  h += F("<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>");
  h += F("<title>Waage Config</title><style>body{font-family:Arial,sans-serif;max-width:760px;margin:12px auto;padding:0 10px;}fieldset{margin:12px 0;padding:10px;}label{display:block;margin:7px 0 3px;}input:not([type=checkbox]):not([type=radio]),select{width:100%;padding:10px;font-size:16px;min-height:44px;box-sizing:border-box;}input[type=checkbox]{width:24px;height:24px;vertical-align:middle;margin-right:8px;}small{color:#666;}button{padding:12px 18px;font-size:16px;min-height:44px;margin-top:10px;}.meta p{margin:4px 0;}.err{background:#ffdede;border:1px solid #cc3a3a;padding:8px;margin:10px 0;color:#7a0000;}</style></head><body>");
  h += F("<h2>Waage Config</h2><div class='meta'>");
  h += F("<p><b>IP:</b> "); h += htmlEscape(networkInfo); h += F("</p>");
  h += F("<p><b>Modus:</b> "); h += (wifiApMode ? F("Fallback-AP") : F("WLAN")); h += F("</p>");
  h += F("<p><b>Feste IP aktiv:</b> "); h += (c.wifiUseStaticIp ? F("ja") : F("nein")); h += F("</p>");
  h += F("<p><b>Firmware:</b> "); h += FIRMWARE_VERSION_STR; h += F(" (<a href='/ota'>Update pruefen</a>)</p>");
  h += F("<p><b>State:</b> "); h += stateToStr(state); h += F("</p>");
  h += F("<p><b>Fehlerstatus:</b> "); h += errToStr(err); h += F("</p>");
  h += F("<p><b>Reset angefordert:</b> "); h += (resetRequested ? F("ja") : F("nein")); h += F("</p>");
  h += F("<p><b>Pending:</b> "); h += (pendingConfigValid ? F("ja") : F("nein")); h += F("</p>");
  h += F("<p><b>Hinweis:</b> Netzwerk / WLAN-Aenderungen werden gespeichert und erst nach Neustart aktiv.</p></div>");
  if (errorMsg.length()) { h += F("<div class='err'><b>Fehler:</b> "); h += htmlEscape(errorMsg); h += F("</div>"); }
  if (state == State::TIMING) { h += F("<div class='err'><b>Info:</b> Reset wird erst nach der Messung ausgefuehrt</div>"); }
  if (resetStatusMsg.length()) { h += F("<div class='err'><b>Status:</b> "); h += htmlEscape(resetStatusMsg); h += F("</div>"); }
  h += F("<form method='POST' action='/reset-error'><button type='submit'>Fehlerreset / Neu nullen</button></form>");
  h += F("<form method='POST' action='/debug/off'><button type='submit'>Alle Debug-Modi deaktivieren</button></form>");
  h += F("<p><a href='/debug/off'>Alle Debug-Modi per Link deaktivieren</a></p>");
  h += F("<form method='POST' action='/save'>");
  h += F("<fieldset><legend>System & Geraete-Identitaet</legend><label>Geraete-Name / Device-ID (eindeutig)</label><input name='deviceId' maxlength='31' value='"); h += htmlEscape(String(c.deviceId)); h += F("'><small>Min: 1, Max: 31 Zeichen. Wird fuer Wiedererkennung, Logs und externe Zuordnung genutzt. Wirkt nach Speichern sofort.</small>");
  h += F("<label>Firmware-Version</label><input value='"); h += FIRMWARE_VERSION_STR; h += F("' readonly>");
  h += F("<label>State</label><input value='"); h += stateToStr(state); h += F("' readonly></fieldset>");
  h += F("<fieldset><legend>Messwerte & Schwellwerte</legend>");
  h += F("<label>Messstart bei Gewichtsabfall (%)</label><input type='number' step='0.1' min='0' max='100' name='startDropPercent' value='"); h += String(c.startDropPercent,2); h += F("'><small>Min: 0, Max: 100. Startet die Messung beim Unterschreiten des Abfalls.</small>");
  h += F("<label>Messende bei Gewichtsanstieg (%)</label><input type='number' step='0.1' min='0' max='100' name='stopRisePercent' value='"); h += String(c.stopRisePercent,2); h += F("'><small>Min: 0, Max: 100. Beendet die Messung beim Rueckanstieg.</small>");
  h += F("<label>Glas erkannt ab (g)</label><input type='number' step='0.1' min='0' name='objectPresentG' value='"); h += String(c.objectPresentG,2); h += F("'><small>Min: 0. Schwelle, ab der ein Objekt als vorhanden gilt.</small>");
  h += F("<label>Leer erkannt bis (g)</label><input type='number' step='0.1' min='0' name='emptyThresholdG' value='"); h += String(c.emptyThresholdG,2); h += F("'><small>Min: 0 g. Werte bis hier gelten als leer / entfernt. Wirkt nach Speichern bei der naechsten Zustandspruefung.</small>");
  h += F("<label>Auto-Neutarierung Toleranz (g)</label><input type='number' step='0.1' min='0' name='retareTolG' value='"); h += String(c.retareTolG,2); h += F("'><small>Min: 0 g. Innerhalb dieser Abweichung wird der Nullpunkt als stabil akzeptiert. Wirkt nach Speichern sofort.</small>");
  h += F("<label>Standby verlassen ab Gewichtsanstieg (g)</label><input type='number' step='0.1' min='0' name='standbyWakeThresholdG' value='"); h += String(c.standbyWakeThresholdG,2); h += F("'><small>Min: 0 g. Ueberschreiten weckt aus Standby in den aktiven Betrieb. Wirkt nach Speichern sofort.</small>");
  h += F("<label>Standby nach (s)</label><input type='number' min='5' max='300' name='standbyAfterS' value='"); h += String(c.standbyAfterMs / 1000U); h += F("'><small>Min: 5, Max: 300. Wirkt nur im Idle ohne Glas. Wenn die Waage bereits im Standby ist, aendert dieser Wert den aktuellen Standby nicht rueckwirkend.</small></fieldset>");
  h += F("<fieldset><legend>Standby-Pattern (je Ring eigenes Twinkle)</legend>");
  h += F("<label>Bildwechsel-Intervall im Standby (ms)</label><input type='number' min='30' max='1000' name='standbyFrameMs' value='"); h += String(c.standbyFrameMs); h += F("'><small>Min: 30, Max: 1000 ms. Kleinere Werte = schnelleres Flackern. Wirkt nach Speichern sofort im Standby.</small>");
  h += F("<label>Zeit bis Musterwechsel: Minimum (ms)</label><input type='number' min='100' max='5000' name='standbyChangeMinMs' value='"); h += String(c.standbyChangeMinMs); h += F("'><small>Min: 100, Max: 5000 ms. Untere Grenze, wann ein neues Twinkle-Muster gewaehlt wird. Wirkt nach Speichern sofort.</small>");
  h += F("<label>Zeit bis Musterwechsel: Maximum (ms)</label><input type='number' min='100' max='5000' name='standbyChangeMaxMs' value='"); h += String(c.standbyChangeMaxMs); h += F("'><small>Min: 100, Max: 5000 ms. Obere Grenze fuer den zufaelligen Musterwechsel (muss >= Minimum sein). Wirkt nach Speichern sofort.</small>");
  h += F("<label>Anzahl aktiver LEDs im Twinkle: Minimum</label><input type='number' min='0' max='"); h += String(PIXEL_GROUPS); h += F("' name='standbyOnMin' value='"); h += String(c.standbyOnMin); h += F("'><small>Min: 0, Max: Anzahl der Dreiergruppen von Ring 1. Bezieht sich auf Ring 1. Ring 2 wird im Verhaeltnis der Pixelzahl umgerechnet. Wirkt nach Speichern sofort.</small>");
  h += F("<label>Anzahl aktiver LEDs im Twinkle: Maximum</label><input type='number' min='0' max='"); h += String(PIXEL_GROUPS); h += F("' name='standbyOnMax' value='"); h += String(c.standbyOnMax); h += F("'><small>Min: 0, Max: Anzahl der Dreiergruppen von Ring 1. Muss groesser/gleich Minimum sein. Bezieht sich auf Ring 1 und wird fuer Ring 2 im Verhaeltnis der Pixelzahl umgerechnet. Wirkt nach Speichern sofort.</small>");
  h += F("<label>Standby-Helligkeit Minimum (0-255)</label><input type='number' min='0' max='255' name='standbyValueMin' value='"); h += String(c.standbyValueMin); h += F("'><small>Min: 0, Max: 255. Untere Grenze der LED-Helligkeit im Standby.</small>");
  h += F("<label>Standby-Helligkeit Maximum (0-255)</label><input type='number' min='0' max='255' name='standbyValueMax' value='"); h += String(c.standbyValueMax); h += F("'><small>Min: 0, Max: 255. Obere Grenze der LED-Helligkeit im Standby (muss >= Minimum sein). Wirkt nach Speichern sofort.</small>");
  h += F("<label>Standby-Farbsaettigung (0-255)</label><input type='number' min='0' max='255' name='standbySaturation' value='"); h += String(c.standbySaturation); h += F("'><small>Min: 0, Max: 255. 0 = weiss/grau, 255 = volle Farbkraft. Wirkt nach Speichern sofort.</small></fieldset>");
  h += F("<fieldset><legend>Aktualisierung & Geschwindigkeit</legend>");
  h += F("<label>OLED-Aktualisierungsintervall (ms)</label><input type='number' min='50' max='1000' name='oledTimingRefreshMs' value='"); h += String(c.oledTimingRefreshMs); h += F("'><small>Min: 50, Max: 1000. Kleinere Werte aktualisieren haeufiger.</small>");
  h += F("<label>Waagen-Abfrageintervall (ms)</label><input type='number' min='10' max='500' name='scaleReadIntervalMs' value='"); h += String(c.scaleReadIntervalMs); h += F("'><small>Min: 10, Max: 500 ms. Kleinere Werte lesen die Waage haeufiger (reaktiver, aber mehr Last). Wirkt nach Speichern sofort.</small>");
  h += F("<label>Messproben pro Waagen-Lesung</label><input type='number' min='1' max='5' name='scaleReadSamples' value='"); h += String(c.scaleReadSamples); h += F("'><small>Min: 1, Max: 5. Mehr Proben beruhigen Rauschen, reagieren aber traeger. Wirkt nach Speichern sofort.</small>");
  h += F("<label>OLED-I2C-Takt (Hz)</label><select name='oledI2cClockHz'>");
  {
    static const uint32_t clocks[] = {100000, 200000, 400000, 800000, 1000000};
    bool currentListed = false;
    for (uint32_t hz : clocks) if (hz == c.oledI2cClockHz) currentListed = true;
    // Aktueller Wert fehlt in der Liste (z.B. aus dem Flash): trotzdem anbieten, sonst wuerde das
    // erste Speichern ihn stillschweigend durch den ersten Listenwert ersetzen.
    if (!currentListed) { h += F("<option value='"); h += String(c.oledI2cClockHz); h += F("' selected>"); h += String(c.oledI2cClockHz); h += F("</option>"); }
    for (uint32_t hz : clocks) {
      h += F("<option value='"); h += String(hz); h += F("'");
      if (hz == c.oledI2cClockHz) h += F(" selected");
      h += F(">"); h += String(hz); h += F("</option>");
    }
  }
  h += F("</select><small>Hoeherer Takt macht die Anzeige schneller, braucht aber stabile Verkabelung (SH1106 offiziell bis 400 kHz). Wirkt nach Speichern sofort.</small></fieldset>");
  h += F("<fieldset><legend>OLED-Anzeige</legend>");
  h += F("<label>OLED-Drehung</label><input type='number' min='0' max='3' name='oledRotation' value='"); h += String(c.oledRotation); h += F("'><small>Min: 0, Max: 3 (90-Grad-Schritte). 0 = Standardausrichtung. Wirkt nach Speichern sofort.</small>");
  h += F("<label>OLED-Schriftgroesse / Skalierung</label><input type='number' step='0.1' min='0.1' name='oledScaleValue' value='"); h += String(c.oledScaleValue,2); h += F("'><small>Min: 0.1. Groesserer Wert vergroessert die Anzeigeelemente. Wirkt nach Speichern sofort.</small>");
  h += F("<label><input type='checkbox' name='debugMode' "); if (c.debugMode) h += F("checked"); h += F("> Gewichts-Debug auf OLED anzeigen</label>");
  h += F("<label><input type='checkbox' name='oledDebugMode' "); if (c.oledDebugMode) h += F("checked"); h += F("> OLED-Pixel-Debug anzeigen</label></fieldset>");
  h += F("<fieldset><legend>Ring 1 / Haupt-LED-Ring</legend>");
  h += F("<label>Ring 1 Helligkeit im aktiven Betrieb (%)</label><input type='number' min='0' max='100' name='pixelBrightnessPercent' value='"); h += String(c.pixelBrightnessPercent); h += F("'><small>Min: 0, Max: 100. Grundhelligkeit waehrend normalem Betrieb. Wirkt nach Speichern sofort.</small>");
  h += F("<label>Ring 1 Helligkeit im Standby (%)</label><input type='number' min='0' max='100' name='standbyBrightnessPercent' value='"); h += String(c.standbyBrightnessPercent); h += F("'><small>Min: 0, Max: 100. Gesamthelligkeit fuer den Standby-Effekt. Wirkt nach Speichern sofort.</small>");
  h += F("<label><input type='checkbox' name='pixelDebugAllOn' "); if (c.pixelDebugAllOn) h += F("checked"); h += F("> Ring 1 Debug: alle Pixel an</label>");
  h += F("<label><input type='checkbox' name='ring1DiagnosticMode' "); if (c.ring1DiagnosticMode) h += F("checked"); h += F("> Ring 1 Diagnose: Pixel einzeln durchgehen (~400ms/Pixel, siehe Serial-Log)</label></fieldset>");
  h += F("<fieldset><legend>Ring 2 / Zusatz-LED-Ring</legend>");
  h += F("<label><input type='checkbox' name='ring2Enabled' "); if (c.ring2Enabled) h += F("checked"); h += F("> Ring 2 aktiv</label>");
  h += F("<label>Ring 2 Helligkeit im aktiven Betrieb (%)</label><input type='number' min='0' max='100' name='ring2BrightnessPercent' value='"); h += String(c.ring2BrightnessPercent); h += F("'><small>Min: 0, Max: 100. Helligkeit des zweiten Rings ausserhalb Standby. Wirkt nach Speichern sofort.</small>");
  h += F("<label>Ring 2 Helligkeit im Standby (%)</label><input type='number' min='0' max='100' name='ring2StandbyBrightnessPercent' value='"); h += String(c.ring2StandbyBrightnessPercent); h += F("'><small>Min: 0, Max: 100. Helligkeit des zweiten Rings waehrend Standby. Wirkt nach Speichern sofort.</small>");
  h += F("<label><input type='checkbox' name='ring2DebugAllOn' "); if (c.ring2DebugAllOn) h += F("checked"); h += F("> Ring 2 Debug alle Pixel an</label></fieldset>");


  h += F("<fieldset><legend>Netzwerk / WLAN</legend>");
  h += F("<label><input type='checkbox' name='wifiStaEnabled' "); if (c.wifiStaEnabled) h += F("checked"); h += F("> Pi-WLAN verbinden aktiv</label>");
  h += F("<label>WLAN SSID</label><input name='wifiSsid' maxlength='31' value='"); h += htmlEscape(String(c.wifiSsid)); h += F("'><small>Name des Ziel-WLANs fuer den STA-Modus. Darf bei aktivem STA nicht leer sein.</small>");
  h += F("<label>WLAN Passwort</label><input name='wifiPassword' maxlength='63' value='"); h += htmlEscape(String(c.wifiPassword)); h += F("'><small>Optional je nach WLAN. Leerlassen nur bei offenem Netz. Aenderungen greifen erst nach Neustart.</small>");
  h += F("<label>Verbindungs-Timeout (ms)</label><input type='number' min='3000' max='30000' name='wifiConnectTimeoutMs' value='"); h += String(c.wifiConnectTimeoutMs); h += F("'><small>Min: 3000, Max: 30000 ms. Zeitraum fuer den WLAN-Verbindungsversuch vor Fallback-AP.</small>");
  h += F("<label><input type='checkbox' name='wifiUseStaticIp' "); if (c.wifiUseStaticIp) h += F("checked"); h += F("> Statische IP verwenden</label><small>Empfehlung fuer Pi-AP-Test: aus lassen und DHCP vom Pi nutzen. Falsche Static-IP verhindert oft die Verbindung.</small>");
  h += F("<label>ESP statische IP</label><input name='wifiLocalIp' maxlength='15' value='"); h += htmlEscape(String(c.wifiLocalIp)); h += F("'><small>Nur bei statischer IP. Beispiel: 192.168.50.20.</small>");
  h += F("<label>Gateway</label><input name='wifiGateway' maxlength='15' value='"); h += htmlEscape(String(c.wifiGateway)); h += F("'><small>Meist die Pi-IP, z.B. 192.168.50.1.</small>");
  h += F("<label>Subnetzmaske</label><input name='wifiSubnet' maxlength='15' value='"); h += htmlEscape(String(c.wifiSubnet)); h += F("'><small>Meist 255.255.255.0.</small>");
  h += F("<label>DNS 1</label><input name='wifiDns1' maxlength='15' value='"); h += htmlEscape(String(c.wifiDns1)); h += F("'><small>Meist die Pi-IP oder Gateway.</small>");
  h += F("<label>DNS 2</label><input name='wifiDns2' maxlength='15' value='"); h += htmlEscape(String(c.wifiDns2)); h += F("'><small>Optional, z.B. 8.8.8.8.</small>");
  h += F("<label>Fallback-AP SSID</label><input name='configApSsid' maxlength='31' value='"); h += htmlEscape(String(c.configApSsid)); h += F("'><small>Access-Point Name fuer die Notfall-Konfiguration, wenn STA fehlschlaegt. Darf nicht leer sein.</small>");
  h += F("<label>Fallback-AP Passwort</label><input name='configApPassword' maxlength='63' value='"); h += htmlEscape(String(c.configApPassword)); h += F("'><small>8..63 Zeichen fuer WPA2; leer erlaubt nur offenen AP (nicht empfohlen). Netzwerk-Aenderungen werden gespeichert und erst nach Neustart aktiv.</small></fieldset>");

  h += F("<fieldset><legend>Netzwerk Diagnose</legend>");
  h += F("<label>STA versucht</label><input value='"); h += (wifiDiagStaAttempted ? F("ja") : F("nein")); h += F("' readonly>");
  h += F("<label>Ziel-SSID</label><input value='"); h += htmlEscape(wifiDiagSsid.length() ? wifiDiagSsid : String("-")); h += F("' readonly>");
  h += F("<label>WiFi.status</label><input value='"); h += htmlEscape(String(wifiDiagStatusCode) + " / " + wifiDiagStatusText); h += F("' readonly>");
  h += F("<label>STA verbunden</label><input value='"); h += (wifiDiagStaConnected ? F("ja") : F("nein")); h += F("' readonly>");
  h += F("<label>Static-IP angefordert</label><input value='"); h += (wifiDiagStaticIpRequested ? F("ja") : F("nein")); h += F("' readonly>");
  h += F("<label>Static-IP Config OK</label><input value='"); h += (wifiDiagStaticIpConfigOk ? F("ja") : F("nein")); h += F("' readonly>");
  h += F("<label>Fallback-AP aktiv</label><input value='"); h += (wifiDiagFallbackApStarted ? F("ja") : F("nein")); h += F("' readonly>");
  h += F("<label>Verbindungsdauer ms</label><input value='"); h += String(wifiDiagAttemptDurationMs); h += F("' readonly>");
  h += F("<label>Lokale IP</label><input value='"); h += htmlEscape(wifiDiagLocalIp.length() ? wifiDiagLocalIp : String("-")); h += F("' readonly>");
  h += F("<label>Gateway</label><input value='"); h += htmlEscape(wifiDiagGatewayIp.length() ? wifiDiagGatewayIp : String("-")); h += F("' readonly>");
  h += F("<label>DNS</label><input value='"); h += htmlEscape(wifiDiagDnsIp.length() ? wifiDiagDnsIp : String("-")); h += F("' readonly>");
  h += F("<small>Diese Werte stammen vom letzten Boot. Netzwerk-Aenderungen werden erst nach Neustart aktiv.</small>");
  h += F("</fieldset>");

  h += F("<fieldset><legend>Externe Datenuebertragung (API)</legend>");
  h += F("<label><input type='checkbox' name='externalEnabled' "); if (c.externalEnabled) h += F("checked"); h += F("> Externe Schnittstelle aktiv (Messdaten senden)</label><small>Ein/Aus fuer das Senden an einen externen Server. Wirkt nach Speichern sofort.</small>");
  h += F("<label>Ziel-Host / IP</label><input name='externalHost' maxlength='63' value='"); h += htmlEscape(String(c.externalHost)); h += F("'><small>Hostname oder IP ohne http://, z.B. 192.168.1.116. Wirkt nur, wenn externe Schnittstelle aktiv ist.</small>");
  h += F("<label>Port</label><input type='number' min='1' max='65535' name='externalPort' value='"); h += String(c.externalPort); h += F("'><small>Min: 1, Max: 65535. Standard-Port der Ziel-API.</small>");
  h += F("<label>API-Pfad</label><input name='externalApiPath' maxlength='63' value='"); h += htmlEscape(String(c.externalApiPath)); h += F("'><small>z.B. /api/v1/runs. Muss zur Ziel-API auf dem Server passen.</small>");
  h += F("<label>API-Key</label><input name='externalApiKey' maxlength='63' value='"); h += htmlEscape(String(c.externalApiKey)); h += F("'><small>Optionaler Schluessel fuer die Ziel-API. Leer lassen, wenn nicht benoetigt.</small>");
  h += F("<label>Queue-Tiefe</label><input value='"); h += String(externalInterfaceQueueDepth()); h += F("' readonly>");
  h += F("<label>Letzter Sendestatus</label><input value='"); h += htmlEscape(String(externalInterfaceLastStatus())); h += F("' readonly></fieldset>");

  h += F("<button type='submit'>Speichern</button></form></body></html>");
  return h;
}

static String renderBusyPage(const String& hint = "") {
  String h;
  h.reserve(1200);
  h += F("<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>");
  h += F("<title>Waage aktiv</title><style>body{font-family:Arial,sans-serif;max-width:560px;margin:12px auto;padding:0 10px;}button{padding:12px 18px;font-size:16px;min-height:44px;margin-top:10px;}p{margin:8px 0;}.hint{background:#fff3cd;border:1px solid #d6b656;padding:8px;color:#6b5200;}</style></head><body>");
  h += F("<h2>Waage aktiv</h2>");
  h += F("<p><b>State:</b> "); h += stateToStr(state); h += F("</p>");
  h += F("<p>Config in Idle oder Standby bearbeiten</p>");
  if (hint.length()) { h += F("<p class='hint'>"); h += htmlEscape(hint); h += F("</p>"); }
  if (resetStatusMsg.length()) { h += F("<p class='hint'><b>Status:</b> "); h += htmlEscape(resetStatusMsg); h += F("</p>"); }
  h += F("<form method='GET' action='/'><button type='submit'>Neu laden</button></form>");
  h += F("<form method='POST' action='/reset'><button type='submit'>Reset anfordern</button></form>");
  h += F("<form method='POST' action='/debug/off'><button type='submit'>Alle Debug-Modi deaktivieren</button></form>");
  h += F("<p><a href='/debug/off'>Alle Debug-Modi per Link deaktivieren</a></p>");
  h += F("</body></html>");
  return h;
}

void webConfigLoadDefaults(RuntimeConfig& cfg) { memset(&cfg,0,sizeof(cfg));
  cfg.startDropPercent=DEFAULT_START_DROP_PERCENT; cfg.stopRisePercent=DEFAULT_STOP_RISE_PERCENT;
  cfg.objectPresentG=DEFAULT_OBJECT_PRESENT_G; cfg.emptyThresholdG=DEFAULT_EMPTY_THRESHOLD_G;
  cfg.retareTolG=DEFAULT_RETARE_TOL_G; cfg.standbyWakeThresholdG=DEFAULT_STANDBY_WAKE_THRESHOLD_G; cfg.standbyAfterMs=STANDBY_AFTER_MS;
  cfg.standbyFrameMs=STANDBY_FRAME_MS; cfg.standbyChangeMinMs=STANDBY_CHANGE_MIN_MS; cfg.standbyChangeMaxMs=STANDBY_CHANGE_MAX_MS;
  cfg.standbySaturation=STANDBY_SATURATION; cfg.standbyValueMin=STANDBY_VALUE_MIN; cfg.standbyValueMax=STANDBY_VALUE_MAX;
  cfg.standbyOnMin=STANDBY_ON_MIN; cfg.standbyOnMax=STANDBY_ON_MAX;
  cfg.oledTimingRefreshMs=DEFAULT_OLED_TIMING_REFRESH_MS; cfg.scaleReadIntervalMs=DEFAULT_SCALE_READ_INTERVAL_MS;
  cfg.scaleReadSamples=DEFAULT_SCALE_READ_SAMPLES; cfg.oledI2cClockHz=DEFAULT_OLED_I2C_CLOCK_HZ;
  cfg.oledRotation=DEFAULT_OLED_ROTATION; cfg.oledScaleValue=1.5f; cfg.debugMode=false; cfg.oledDebugMode=false;
  cfg.pixelBrightnessPercent=DEFAULT_PIXEL_BRIGHTNESS_PERCENT; cfg.standbyBrightnessPercent=DEFAULT_STANDBY_BRIGHTNESS_PERCENT;
  cfg.pixelDebugAllOn=DEFAULT_PIXEL_DEBUG_ALL_ON;
  cfg.ring1DiagnosticMode=DEFAULT_RING1_DIAGNOSTIC_MODE;
  cfg.ring2Enabled=DEFAULT_RING2_ENABLED; cfg.ring2BrightnessPercent=DEFAULT_RING2_BRIGHTNESS_PERCENT;
  cfg.ring2StandbyBrightnessPercent=DEFAULT_RING2_STANDBY_BRIGHTNESS_PERCENT; cfg.ring2DebugAllOn=DEFAULT_RING2_DEBUG_ALL_ON;
  strncpy(cfg.deviceId,"waage-01",sizeof(cfg.deviceId)-1); cfg.deviceId[sizeof(cfg.deviceId)-1] = '\0';
  cfg.wifiStaEnabled=WIFI_STA_ENABLED;
  strncpy(cfg.wifiSsid, WIFI_SSID, sizeof(cfg.wifiSsid)-1); cfg.wifiSsid[sizeof(cfg.wifiSsid)-1] = '\0';
  strncpy(cfg.wifiPassword, WIFI_PASSWORD, sizeof(cfg.wifiPassword)-1); cfg.wifiPassword[sizeof(cfg.wifiPassword)-1] = '\0';
  cfg.wifiConnectTimeoutMs=WIFI_CONNECT_TIMEOUT_MS;
  cfg.wifiUseStaticIp=WIFI_USE_STATIC_IP;
  strncpy(cfg.wifiLocalIp, WIFI_LOCAL_IP.toString().c_str(), sizeof(cfg.wifiLocalIp)-1); cfg.wifiLocalIp[sizeof(cfg.wifiLocalIp)-1] = '\0';
  strncpy(cfg.wifiGateway, WIFI_GATEWAY.toString().c_str(), sizeof(cfg.wifiGateway)-1); cfg.wifiGateway[sizeof(cfg.wifiGateway)-1] = '\0';
  strncpy(cfg.wifiSubnet, WIFI_SUBNET.toString().c_str(), sizeof(cfg.wifiSubnet)-1); cfg.wifiSubnet[sizeof(cfg.wifiSubnet)-1] = '\0';
  strncpy(cfg.wifiDns1, WIFI_DNS1.toString().c_str(), sizeof(cfg.wifiDns1)-1); cfg.wifiDns1[sizeof(cfg.wifiDns1)-1] = '\0';
  strncpy(cfg.wifiDns2, WIFI_DNS2.toString().c_str(), sizeof(cfg.wifiDns2)-1); cfg.wifiDns2[sizeof(cfg.wifiDns2)-1] = '\0';
  strncpy(cfg.configApSsid, CONFIG_AP_SSID, sizeof(cfg.configApSsid)-1); cfg.configApSsid[sizeof(cfg.configApSsid)-1] = '\0';
  strncpy(cfg.configApPassword, CONFIG_AP_PASSWORD, sizeof(cfg.configApPassword)-1); cfg.configApPassword[sizeof(cfg.configApPassword)-1] = '\0';
  cfg.externalEnabled=EXTERNAL_INTERFACE_ENABLED_DEFAULT;
  strncpy(cfg.externalHost, EXTERNAL_TARGET_HOST_DEFAULT, sizeof(cfg.externalHost)-1); cfg.externalHost[sizeof(cfg.externalHost)-1] = '\0';
  cfg.externalPort=EXTERNAL_TARGET_PORT_DEFAULT;
  strncpy(cfg.externalApiPath, EXTERNAL_API_PATH_DEFAULT, sizeof(cfg.externalApiPath)-1); cfg.externalApiPath[sizeof(cfg.externalApiPath)-1] = '\0';
  strncpy(cfg.externalApiKey, EXTERNAL_API_KEY_DEFAULT, sizeof(cfg.externalApiKey)-1); cfg.externalApiKey[sizeof(cfg.externalApiKey)-1] = '\0';}

void webConfigSaveToPrefs(const RuntimeConfig& c){
  prefs.begin("cfg", false);
  prefs.putFloat("startDrop", c.startDropPercent); prefs.putFloat("stopRise", c.stopRisePercent);
  prefs.putFloat("obj", c.objectPresentG); prefs.putFloat("empty", c.emptyThresholdG); prefs.putFloat("retare", c.retareTolG);
  prefs.putFloat("wake", c.standbyWakeThresholdG); prefs.putUInt("stbyAfter", c.standbyAfterMs); prefs.putUInt("oledRef", c.oledTimingRefreshMs); prefs.putUInt("scaleInt", c.scaleReadIntervalMs);
  prefs.putUInt("stbyFrm", c.standbyFrameMs); prefs.putUInt("stbyCMin", c.standbyChangeMinMs); prefs.putUInt("stbyCMax", c.standbyChangeMaxMs);
  prefs.putUChar("stbySat", c.standbySaturation); prefs.putUChar("stbyVMin", c.standbyValueMin); prefs.putUChar("stbyVMax", c.standbyValueMax);
  prefs.putUChar("stbyOMin", c.standbyOnMin); prefs.putUChar("stbyOMax", c.standbyOnMax);
  prefs.putUChar("samples", c.scaleReadSamples); prefs.putUInt("i2c", c.oledI2cClockHz); prefs.putUChar("rot", c.oledRotation);
  prefs.putFloat("oledScale", c.oledScaleValue); prefs.putBool("dbg", c.debugMode); prefs.putBool("odbg", c.oledDebugMode);
  prefs.putUChar("pixB", c.pixelBrightnessPercent); prefs.putUChar("stbyB", c.standbyBrightnessPercent); prefs.putBool("pixDbg", c.pixelDebugAllOn);
  prefs.putBool("r2en", c.ring2Enabled); prefs.putUChar("r2b", c.ring2BrightnessPercent); prefs.putUChar("r2sb", c.ring2StandbyBrightnessPercent);
  prefs.putBool("r2dbg", c.ring2DebugAllOn);
  prefs.putString("dev", c.deviceId);
  prefs.putBool("wSta", c.wifiStaEnabled);
  prefs.putString("wSsid", c.wifiSsid);
  prefs.putString("wPass", c.wifiPassword);
  prefs.putUInt("wTout", c.wifiConnectTimeoutMs);
  prefs.putBool("wStIp", c.wifiUseStaticIp);
  prefs.putString("wLip", c.wifiLocalIp);
  prefs.putString("wGw", c.wifiGateway);
  prefs.putString("wSn", c.wifiSubnet);
  prefs.putString("wDns1", c.wifiDns1);
  prefs.putString("wDns2", c.wifiDns2);
  prefs.putString("apSsid", c.configApSsid);
  prefs.putString("apPass", c.configApPassword);
  prefs.putBool("exEn", c.externalEnabled);
  prefs.putString("exHost", c.externalHost);
  prefs.putUInt("exPort", c.externalPort);
  prefs.putString("exPath", c.externalApiPath);
  prefs.putString("exKey", c.externalApiKey);
  prefs.end();
}

void webConfigLoadFromPrefs(RuntimeConfig& cfg, float& oledScale){
  prefs.begin("cfg", true);
  cfg.startDropPercent=prefs.getFloat("startDrop", cfg.startDropPercent);
  cfg.stopRisePercent=prefs.getFloat("stopRise", cfg.stopRisePercent);
  cfg.objectPresentG=prefs.getFloat("obj", cfg.objectPresentG);
  cfg.emptyThresholdG=prefs.getFloat("empty", cfg.emptyThresholdG);
  cfg.retareTolG=prefs.getFloat("retare", cfg.retareTolG);
  cfg.standbyWakeThresholdG=prefs.getFloat("wake", cfg.standbyWakeThresholdG);
  cfg.standbyAfterMs=prefs.getUInt("stbyAfter", cfg.standbyAfterMs);
  cfg.standbyFrameMs=prefs.getUInt("stbyFrm", cfg.standbyFrameMs);
  cfg.standbyChangeMinMs=prefs.getUInt("stbyCMin", cfg.standbyChangeMinMs);
  cfg.standbyChangeMaxMs=prefs.getUInt("stbyCMax", cfg.standbyChangeMaxMs);
  cfg.standbySaturation=prefs.getUChar("stbySat", cfg.standbySaturation);
  cfg.standbyValueMin=prefs.getUChar("stbyVMin", cfg.standbyValueMin);
  cfg.standbyValueMax=prefs.getUChar("stbyVMax", cfg.standbyValueMax);
  cfg.standbyOnMin=prefs.getUChar("stbyOMin", cfg.standbyOnMin);
  cfg.standbyOnMax=prefs.getUChar("stbyOMax", cfg.standbyOnMax);
  if (cfg.standbyAfterMs < STANDBY_MIN_MS) cfg.standbyAfterMs = STANDBY_MIN_MS;
  if (cfg.standbyAfterMs > STANDBY_MAX_MS) cfg.standbyAfterMs = STANDBY_MAX_MS;
  if (cfg.standbyFrameMs < STANDBY_FRAME_MIN_MS) cfg.standbyFrameMs = STANDBY_FRAME_MIN_MS;
  if (cfg.standbyFrameMs > STANDBY_FRAME_MAX_MS) cfg.standbyFrameMs = STANDBY_FRAME_MAX_MS;
  if (cfg.standbyChangeMinMs < STANDBY_CHANGE_MIN_LIMIT_MS) cfg.standbyChangeMinMs = STANDBY_CHANGE_MIN_LIMIT_MS;
  if (cfg.standbyChangeMinMs > STANDBY_CHANGE_MAX_LIMIT_MS) cfg.standbyChangeMinMs = STANDBY_CHANGE_MAX_LIMIT_MS;
  if (cfg.standbyChangeMaxMs < STANDBY_CHANGE_MIN_LIMIT_MS) cfg.standbyChangeMaxMs = STANDBY_CHANGE_MIN_LIMIT_MS;
  if (cfg.standbyChangeMaxMs > STANDBY_CHANGE_MAX_LIMIT_MS) cfg.standbyChangeMaxMs = STANDBY_CHANGE_MAX_LIMIT_MS;
  if (cfg.standbyChangeMaxMs < cfg.standbyChangeMinMs) cfg.standbyChangeMaxMs = cfg.standbyChangeMinMs;
  if (cfg.standbyValueMax < cfg.standbyValueMin) cfg.standbyValueMax = cfg.standbyValueMin;
  if (cfg.standbyOnMin > PIXEL_GROUPS) cfg.standbyOnMin = PIXEL_GROUPS;
  if (cfg.standbyOnMax > PIXEL_GROUPS) cfg.standbyOnMax = PIXEL_GROUPS;
  if (cfg.standbyOnMax < cfg.standbyOnMin) cfg.standbyOnMax = cfg.standbyOnMin;
  cfg.oledTimingRefreshMs=prefs.getUInt("oledRef", cfg.oledTimingRefreshMs);
  cfg.scaleReadIntervalMs=prefs.getUInt("scaleInt", cfg.scaleReadIntervalMs);
  cfg.scaleReadSamples=prefs.getUChar("samples", cfg.scaleReadSamples);
  cfg.oledI2cClockHz=prefs.getUInt("i2c", cfg.oledI2cClockHz); cfg.oledRotation=prefs.getUChar("rot", cfg.oledRotation);
  cfg.oledScaleValue=prefs.getFloat("oledScale", cfg.oledScaleValue);
  cfg.debugMode=prefs.getBool("dbg", cfg.debugMode); cfg.oledDebugMode=prefs.getBool("odbg", cfg.oledDebugMode);
  cfg.pixelBrightnessPercent=prefs.getUChar("pixB", cfg.pixelBrightnessPercent); cfg.standbyBrightnessPercent=prefs.getUChar("stbyB", cfg.standbyBrightnessPercent); cfg.pixelDebugAllOn=prefs.getBool("pixDbg", cfg.pixelDebugAllOn);
  cfg.ring2Enabled=prefs.getBool("r2en", cfg.ring2Enabled); cfg.ring2BrightnessPercent=prefs.getUChar("r2b", cfg.ring2BrightnessPercent); cfg.ring2StandbyBrightnessPercent=prefs.getUChar("r2sb", cfg.ring2StandbyBrightnessPercent);
  cfg.ring2DebugAllOn=prefs.getBool("r2dbg", cfg.ring2DebugAllOn);
  if (cfg.pixelBrightnessPercent > 100) cfg.pixelBrightnessPercent = 100;
  if (cfg.standbyBrightnessPercent > 100) cfg.standbyBrightnessPercent = 100;
  if (cfg.ring2BrightnessPercent > 100) cfg.ring2BrightnessPercent = 100;
  if (cfg.ring2StandbyBrightnessPercent > 100) cfg.ring2StandbyBrightnessPercent = 100;
  String dev=prefs.getString("dev", cfg.deviceId); strncpy(cfg.deviceId, dev.c_str(), sizeof(cfg.deviceId)-1); cfg.deviceId[sizeof(cfg.deviceId)-1] = '\0';
  cfg.wifiStaEnabled=prefs.getBool("wSta", cfg.wifiStaEnabled);
  String wSsid=prefs.getString("wSsid", cfg.wifiSsid); strncpy(cfg.wifiSsid, wSsid.c_str(), sizeof(cfg.wifiSsid)-1); cfg.wifiSsid[sizeof(cfg.wifiSsid)-1] = '\0';
  String wPass=prefs.getString("wPass", cfg.wifiPassword); strncpy(cfg.wifiPassword, wPass.c_str(), sizeof(cfg.wifiPassword)-1); cfg.wifiPassword[sizeof(cfg.wifiPassword)-1] = '\0';
  cfg.wifiConnectTimeoutMs=prefs.getUInt("wTout", cfg.wifiConnectTimeoutMs);
  if (cfg.wifiConnectTimeoutMs < 3000) cfg.wifiConnectTimeoutMs = 3000;
  if (cfg.wifiConnectTimeoutMs > 30000) cfg.wifiConnectTimeoutMs = 30000;
  cfg.wifiUseStaticIp=prefs.getBool("wStIp", cfg.wifiUseStaticIp);
  String wLip=prefs.getString("wLip", cfg.wifiLocalIp); strncpy(cfg.wifiLocalIp, wLip.c_str(), sizeof(cfg.wifiLocalIp)-1); cfg.wifiLocalIp[sizeof(cfg.wifiLocalIp)-1] = '\0';
  String wGw=prefs.getString("wGw", cfg.wifiGateway); strncpy(cfg.wifiGateway, wGw.c_str(), sizeof(cfg.wifiGateway)-1); cfg.wifiGateway[sizeof(cfg.wifiGateway)-1] = '\0';
  String wSn=prefs.getString("wSn", cfg.wifiSubnet); strncpy(cfg.wifiSubnet, wSn.c_str(), sizeof(cfg.wifiSubnet)-1); cfg.wifiSubnet[sizeof(cfg.wifiSubnet)-1] = '\0';
  String wDns1=prefs.getString("wDns1", cfg.wifiDns1); strncpy(cfg.wifiDns1, wDns1.c_str(), sizeof(cfg.wifiDns1)-1); cfg.wifiDns1[sizeof(cfg.wifiDns1)-1] = '\0';
  String wDns2=prefs.getString("wDns2", cfg.wifiDns2); strncpy(cfg.wifiDns2, wDns2.c_str(), sizeof(cfg.wifiDns2)-1); cfg.wifiDns2[sizeof(cfg.wifiDns2)-1] = '\0';
  String apSsid=prefs.getString("apSsid", cfg.configApSsid); strncpy(cfg.configApSsid, apSsid.c_str(), sizeof(cfg.configApSsid)-1); cfg.configApSsid[sizeof(cfg.configApSsid)-1] = '\0';
  String apPass=prefs.getString("apPass", cfg.configApPassword); strncpy(cfg.configApPassword, apPass.c_str(), sizeof(cfg.configApPassword)-1); cfg.configApPassword[sizeof(cfg.configApPassword)-1] = '\0';
  cfg.externalEnabled=prefs.getBool("exEn", cfg.externalEnabled);
  String exHost=prefs.getString("exHost", cfg.externalHost); strncpy(cfg.externalHost, exHost.c_str(), sizeof(cfg.externalHost)-1); cfg.externalHost[sizeof(cfg.externalHost)-1] = '\0';
  cfg.externalPort=(uint16_t)prefs.getUInt("exPort", cfg.externalPort);
  String exPath=prefs.getString("exPath", cfg.externalApiPath); strncpy(cfg.externalApiPath, exPath.c_str(), sizeof(cfg.externalApiPath)-1); cfg.externalApiPath[sizeof(cfg.externalApiPath)-1] = '\0';
  String exKey=prefs.getString("exKey", cfg.externalApiKey); strncpy(cfg.externalApiKey, exKey.c_str(), sizeof(cfg.externalApiKey)-1); cfg.externalApiKey[sizeof(cfg.externalApiKey)-1] = '\0';
  prefs.end();
  oledScale=cfg.oledScaleValue;
}

// --- Umzug in ein geaendertes Waage-WLAN (vom Pi angestossen, Ablauf siehe wifi_switch.h) ---------------

// Pruefsumme der vorgemerkten Daten: der Pi vergleicht sie, ohne dass das Passwort zurueckgeschickt wird
static String wifiSwitchChecksum(const char* ssid, const char* pass) {
  String data = String(ssid) + "\n" + pass;
  unsigned char out[32];
  mbedtls_sha256_ret((const unsigned char*)data.c_str(), data.length(), out, 0);
  char hex[65];
  for (int i = 0; i < 32; ++i) snprintf(hex + 2 * i, 3, "%02x", out[i]);
  hex[64] = '\0';
  return String(hex);
}

static String jsonEsc(const char* in) {
  String out;
  for (const char* c = in; *c; ++c) {
    if (*c == '"' || *c == '\\') { out += '\\'; out += *c; }
    else if ((unsigned char)*c < 32) { out += ' '; }
    else out += *c;
  }
  return out;
}

static void sendJsonResult(int code, bool ok, const char* msg) {
  String j = String("{\"ok\":") + (ok ? "true" : "false") + ",\"message\":\"" + jsonEsc(msg) + "\"}";
  server.send(code, "application/json", j);
}

// Sofort neu verbinden (mit den Daten, die die Reconnect-Logik gerade waehlt)
static void wifiForceReconnect(uint32_t now) {
  WiFi.disconnect(false);
  lastReconnectAttemptMs = now - RECONNECT_INTERVAL_MS;
}

// Neue Zugangsdaten endgueltig uebernehmen; erst jetzt werden die alten ueberschrieben
static void wifiSwitchCommit(const char* by) {
  strncpy(activeConfig.wifiSsid, wifisw::ssid(), sizeof(activeConfig.wifiSsid) - 1);
  activeConfig.wifiSsid[sizeof(activeConfig.wifiSsid) - 1] = '\0';
  strncpy(activeConfig.wifiPassword, wifisw::pass(), sizeof(activeConfig.wifiPassword) - 1);
  activeConfig.wifiPassword[sizeof(activeConfig.wifiPassword) - 1] = '\0';
  prefs.begin("cfg", false);
  prefs.putString("wSsid", activeConfig.wifiSsid);
  prefs.putString("wPass", activeConfig.wifiPassword);
  prefs.end();
  wifisw::reset();
  Serial.print("[NET] WLAN-Umzug uebernommen (");
  Serial.print(by);
  Serial.print("), SSID=");
  Serial.println(activeConfig.wifiSsid);
}

static void wifiSwitchService(uint32_t now) {
  if (wifiApMode || wifisw::state() == wifisw::State::None) return;
  switch (wifisw::update(now, WiFi.status() == WL_CONNECTED, externalInterfaceLastHeartbeatOkMs())) {
    case wifisw::Action::UseNew:
      Serial.print("[NET] WLAN-Umzug: verbinde mit vorgemerktem WLAN ");
      Serial.println(wifisw::ssid());
      wifiForceReconnect(now);
      break;
    case wifisw::Action::Commit:
      wifiSwitchCommit("automatisch, stabil verbunden");
      break;
    case wifisw::Action::Rollback:
      Serial.println("[NET] WLAN-Umzug fehlgeschlagen - zurueck zum bisherigen WLAN");
      wifiForceReconnect(now);
      break;
    case wifisw::Action::Expire:
      Serial.println("[NET] WLAN-Umzug: Vormerkung verfallen (Pi hat nicht umgestellt)");
      break;
    default:
      break;
  }
}

static void registerWifiSwitchRoutes() {
  server.on("/api/wifi/switch", HTTP_GET, [](){
    String j = String("{\"feature\":") + String((unsigned)wifisw::FEATURE_VERSION)
      + ",\"state\":" + String((unsigned)wifisw::state())
      + ",\"idle\":" + (isConfigApplyAllowedState() ? "true" : "false")
      + ",\"ap_mode\":" + (wifiApMode ? "true" : "false")
      + ",\"ssid\":\"" + jsonEsc(activeConfig.wifiSsid) + "\""
      + ",\"pending_ssid\":\"" + jsonEsc(wifisw::ssid()) + "\"}";
    server.send(200, "application/json", j);
  });
  // Neue Zugangsdaten vormerken (die alten bleiben aktiv, bis der Umzug klappt)
  server.on("/api/wifi/switch", HTTP_POST, [](){
    if (!isConfigApplyAllowedState()) { sendJsonResult(409, false, "Waage beschaeftigt (Lauf oder Update)"); return; }
    if (wifiApMode || WiFi.status() != WL_CONNECTED) { sendJsonResult(409, false, "Waage nicht mit dem Waage-WLAN verbunden"); return; }
    const String ssid = server.arg("ssid");
    const String pass = server.arg("password");
    if (!wifisw::setPending(ssid.c_str(), pass.c_str(), millis())) { sendJsonResult(400, false, "Ungueltige Zugangsdaten"); return; }
    Serial.print("[NET] WLAN-Umzug vorgemerkt: ");
    Serial.println(wifisw::ssid());
    server.send(200, "application/json",
                String("{\"ok\":true,\"checksum\":\"") + wifiSwitchChecksum(wifisw::ssid(), wifisw::pass()) + "\"}");
  });
  // Freigabe durch den Pi, sobald sich die Waage ueber den neuen AP gemeldet hat
  server.on("/api/wifi/switch/commit", HTTP_POST, [](){
    if (!wifisw::canCommit()) { sendJsonResult(409, false, "Kein Umzug im Gange"); return; }
    if (server.arg("checksum") != wifiSwitchChecksum(wifisw::ssid(), wifisw::pass())) {
      sendJsonResult(400, false, "Pruefsumme passt nicht");
      return;
    }
    wifiSwitchCommit("Freigabe vom Pi");
    sendJsonResult(200, true, "uebernommen");
  });
  server.on("/api/wifi/switch/cancel", HTTP_POST, [](){
    if (wifisw::cancel()) wifiForceReconnect(millis());
    sendJsonResult(200, true, "verworfen");
  });
}

void webConfigSetup() {
  if (!WEB_CONFIG_ENABLED) return;

  bool connectedAsSta = false;
  const bool staConfigured = activeConfig.wifiStaEnabled && strlen(activeConfig.wifiSsid) > 0;

  wifiDiagSsid = "";
  wifiDiagStatusText = "not attempted";
  wifiDiagStatusCode = -1;
  wifiDiagStaAttempted = false;
  wifiDiagStaConnected = false;
  wifiDiagStaticIpRequested = false;
  wifiDiagStaticIpConfigOk = false;
  wifiDiagFallbackApStarted = false;
  wifiDiagAttemptAtMs = 0;
  wifiDiagAttemptDurationMs = 0;
  wifiDiagLocalIp = "";
  wifiDiagGatewayIp = "";
  wifiDiagDnsIp = "";

  if (staConfigured) {
    wifiDiagStaAttempted = true;
    wifiDiagSsid = String(activeConfig.wifiSsid);
    wifiDiagAttemptAtMs = millis();
    wifiDiagStaticIpRequested = activeConfig.wifiUseStaticIp;

    Serial.println("[NET] STA reset state before scan/connect");
    WiFi.disconnect(true, true);
    delay(50);
    WiFi.mode(WIFI_STA);
    WiFi.setSleep(false);

    Serial.println("[NET] STA scan start");
    oledMsg2("WLAN", "Suche Netzwerk...");
    const int networkCount = WiFi.scanNetworks();
    Serial.print("[NET] STA scan found=");
    Serial.println(networkCount);
    if (networkCount < 0) {
      Serial.print("[NET] STA scan error=");
      Serial.println(networkCount);
    } else {
      bool targetSsidSeen = false;
      for (int i = 0; i < networkCount; ++i) {
        const String foundSsid = WiFi.SSID(i);
        const bool isTarget = (foundSsid == String(activeConfig.wifiSsid));
        if (isTarget) targetSsidSeen = true;
        Serial.print("[NET] STA scan[");
        Serial.print(i);
        Serial.print("] ssid=");
        Serial.print(foundSsid);
        Serial.print(" rssi=");
        Serial.print(WiFi.RSSI(i));
        Serial.print(" ch=");
        Serial.print(WiFi.channel(i));
        Serial.print(" enc=");
        Serial.print(WiFi.encryptionType(i));
        if (isTarget) Serial.print(" <- target");
        Serial.println();
      }
      Serial.print("[NET] STA target visible=");
      Serial.println(targetSsidSeen ? 1 : 0);
    }
    WiFi.scanDelete();

    // Static-IP nach Scan setzen, direkt vor WiFi.begin()
    if (activeConfig.wifiUseStaticIp) {
      IPAddress ip, gw, sn, d1, d2;
      wifiDiagStaticIpConfigOk = parseIpAddress(activeConfig.wifiLocalIp, ip)
        && parseIpAddress(activeConfig.wifiGateway, gw)
        && parseIpAddress(activeConfig.wifiSubnet, sn)
        && parseIpAddress(activeConfig.wifiDns1, d1)
        && parseIpAddress(activeConfig.wifiDns2, d2)
        && WiFi.config(ip, gw, sn, d1, d2);
      if (!wifiDiagStaticIpConfigOk) {
        Serial.println("[NET] STA static IP Konfiguration fehlgeschlagen");
      }
    }

    Serial.print("[NET] STA connect ssid=");
    Serial.print(activeConfig.wifiSsid);
    Serial.print(" static=");
    Serial.print(activeConfig.wifiUseStaticIp ? 1 : 0);
    Serial.print(" timeout=");
    Serial.println(activeConfig.wifiConnectTimeoutMs);
    WiFi.begin(activeConfig.wifiSsid, activeConfig.wifiPassword);
    oledMsg2("WLAN", "Verbinde...");
    const uint32_t startMs = millis();
    uint32_t lastStatusLogMs = startMs - 1000U;
    while (WiFi.status() != WL_CONNECTED && (millis() - startMs) < activeConfig.wifiConnectTimeoutMs) {
      const uint32_t nowMs = millis();
      if ((nowMs - lastStatusLogMs) >= 1000U) {
        const wl_status_t loopStatus = WiFi.status();
        Serial.print("[NET] STA wait t=");
        Serial.print((nowMs - startMs) / 1000U);
        Serial.print("s status=");
        Serial.print((int) loopStatus);
        Serial.print(" ");
        Serial.println(wifiStatusToText(loopStatus));
        lastStatusLogMs = nowMs;
      }
      delay(100);
    }
    wifiDiagAttemptDurationMs = millis() - startMs;
    const wl_status_t finalStatus = WiFi.status();
    wifiDiagStatusCode = (int) finalStatus;
    wifiDiagStatusText = wifiStatusToText(finalStatus);
    connectedAsSta = (finalStatus == WL_CONNECTED);
    wifiDiagStaConnected = connectedAsSta;
    wifiDiagLocalIp = WiFi.localIP().toString();
    wifiDiagGatewayIp = WiFi.gatewayIP().toString();
    wifiDiagDnsIp = WiFi.dnsIP().toString();
    Serial.print("[NET] STA result status=");
    Serial.print(wifiDiagStatusCode);
    Serial.print(" ");
    Serial.print(wifiDiagStatusText);
    Serial.print(" connected=");
    Serial.print(wifiDiagStaConnected ? 1 : 0);
    Serial.print(" ip=");
    Serial.println(wifiDiagLocalIp);
  }

  if (connectedAsSta) {
    wifiApMode = false;
    networkInfo = WiFi.localIP().toString();
    showNetworkStatus("WLAN", networkInfo);
  } else {
    WiFi.mode(WIFI_AP);
    WiFi.setSleep(false);  // Kein Modem-Sleep im AP-Modus, sonst verliert das Smartphone die Verbindung
    const bool apStarted = WiFi.softAP(activeConfig.configApSsid, activeConfig.configApPassword);
    Serial.print("[NET] Fallback AP ssid=");
    Serial.print(activeConfig.configApSsid);
    Serial.print(" started=");
    Serial.println(apStarted ? 1 : 0);
    wifiDiagFallbackApStarted = apStarted;
    wifiApMode = true;
    networkInfo = apStarted ? WiFi.softAPIP().toString() : String("0.0.0.0");
    if (!apStarted) Serial.println("[NET] Config AP Start fehlgeschlagen");
    showNetworkStatus("Config AP", networkInfo);
  }

  server.on("/", HTTP_GET, [](){
    if (isConfigApplyAllowedState()) server.send(200, "text/html", renderConfigPage(activeConfig));
    else server.send(200, "text/html", renderBusyPage());
  });
  server.on("/save", HTTP_POST, [](){
    if (!isConfigApplyAllowedState()) {
      server.send(409, "text/html", renderBusyPage("Speichern nur in Idle oder Standby moeglich."));
      return;
    }
    RuntimeConfig n = activeConfig;
    String errMsg;
    String dev = server.arg("deviceId");
    dev.trim();
    if (dev.length() < 1 || dev.length() > 31) errMsg = "deviceId muss 1..31 Zeichen haben.";
    else { strncpy(n.deviceId, dev.c_str(), sizeof(n.deviceId)-1); n.deviceId[sizeof(n.deviceId)-1] = '\0'; }
    parseFloatArg("startDropPercent", n.startDropPercent);
    parseFloatArg("stopRisePercent", n.stopRisePercent);
    parseFloatArg("objectPresentG", n.objectPresentG);
    parseFloatArg("emptyThresholdG", n.emptyThresholdG);
    parseFloatArg("retareTolG", n.retareTolG);
    parseFloatArg("standbyWakeThresholdG", n.standbyWakeThresholdG);
    uint32_t standbyAfterS = n.standbyAfterMs / 1000U;
    parseUIntArg("standbyAfterS", standbyAfterS);
    if (standbyAfterS < STANDBY_MIN_S) standbyAfterS = STANDBY_MIN_S;
    if (standbyAfterS > STANDBY_MAX_S) standbyAfterS = STANDBY_MAX_S;
    n.standbyAfterMs = standbyAfterS * 1000U;
    parseUIntArg("standbyFrameMs", n.standbyFrameMs);
    parseUIntArg("standbyChangeMinMs", n.standbyChangeMinMs);
    parseUIntArg("standbyChangeMaxMs", n.standbyChangeMaxMs);
    parseU8Arg("standbyOnMin", n.standbyOnMin);
    parseU8Arg("standbyOnMax", n.standbyOnMax);
    parseU8Arg("standbyValueMin", n.standbyValueMin);
    parseU8Arg("standbyValueMax", n.standbyValueMax);
    parseU8Arg("standbySaturation", n.standbySaturation);
    parseUIntArg("oledTimingRefreshMs", n.oledTimingRefreshMs);
    parseUIntArg("scaleReadIntervalMs", n.scaleReadIntervalMs);
    parseU8Arg("scaleReadSamples", n.scaleReadSamples);
    parseUIntArg("oledI2cClockHz", n.oledI2cClockHz);
    parseU8Arg("oledRotation", n.oledRotation);
    parseFloatArg("oledScaleValue", n.oledScaleValue);
    parseBoolArg("debugMode", n.debugMode);
    parseBoolArg("oledDebugMode", n.oledDebugMode);
    parseU8Arg("pixelBrightnessPercent", n.pixelBrightnessPercent);
    parseU8Arg("standbyBrightnessPercent", n.standbyBrightnessPercent);
    parseBoolArg("pixelDebugAllOn", n.pixelDebugAllOn);
    parseBoolArg("ring1DiagnosticMode", n.ring1DiagnosticMode);
    parseBoolArg("ring2Enabled", n.ring2Enabled);
    parseU8Arg("ring2BrightnessPercent", n.ring2BrightnessPercent);
    parseU8Arg("ring2StandbyBrightnessPercent", n.ring2StandbyBrightnessPercent);
    parseBoolArg("ring2DebugAllOn", n.ring2DebugAllOn);
    parseBoolArg("wifiStaEnabled", n.wifiStaEnabled);
    String wifiSsid = server.arg("wifiSsid"); wifiSsid.trim(); strncpy(n.wifiSsid, wifiSsid.c_str(), sizeof(n.wifiSsid)-1); n.wifiSsid[sizeof(n.wifiSsid)-1] = '\0';
    String wifiPassword = server.arg("wifiPassword"); wifiPassword.trim(); strncpy(n.wifiPassword, wifiPassword.c_str(), sizeof(n.wifiPassword)-1); n.wifiPassword[sizeof(n.wifiPassword)-1] = '\0';
    parseUIntArg("wifiConnectTimeoutMs", n.wifiConnectTimeoutMs);
    parseBoolArg("wifiUseStaticIp", n.wifiUseStaticIp);
    String wifiLocalIp = server.arg("wifiLocalIp"); wifiLocalIp.trim(); strncpy(n.wifiLocalIp, wifiLocalIp.c_str(), sizeof(n.wifiLocalIp)-1); n.wifiLocalIp[sizeof(n.wifiLocalIp)-1] = '\0';
    String wifiGateway = server.arg("wifiGateway"); wifiGateway.trim(); strncpy(n.wifiGateway, wifiGateway.c_str(), sizeof(n.wifiGateway)-1); n.wifiGateway[sizeof(n.wifiGateway)-1] = '\0';
    String wifiSubnet = server.arg("wifiSubnet"); wifiSubnet.trim(); strncpy(n.wifiSubnet, wifiSubnet.c_str(), sizeof(n.wifiSubnet)-1); n.wifiSubnet[sizeof(n.wifiSubnet)-1] = '\0';
    String wifiDns1 = server.arg("wifiDns1"); wifiDns1.trim(); strncpy(n.wifiDns1, wifiDns1.c_str(), sizeof(n.wifiDns1)-1); n.wifiDns1[sizeof(n.wifiDns1)-1] = '\0';
    String wifiDns2 = server.arg("wifiDns2"); wifiDns2.trim(); strncpy(n.wifiDns2, wifiDns2.c_str(), sizeof(n.wifiDns2)-1); n.wifiDns2[sizeof(n.wifiDns2)-1] = '\0';
    String configApSsid = server.arg("configApSsid"); configApSsid.trim(); strncpy(n.configApSsid, configApSsid.c_str(), sizeof(n.configApSsid)-1); n.configApSsid[sizeof(n.configApSsid)-1] = '\0';
    String configApPassword = server.arg("configApPassword"); configApPassword.trim(); strncpy(n.configApPassword, configApPassword.c_str(), sizeof(n.configApPassword)-1); n.configApPassword[sizeof(n.configApPassword)-1] = '\0';
    parseBoolArg("externalEnabled", n.externalEnabled);
    String extHost = server.arg("externalHost"); extHost.trim(); strncpy(n.externalHost, extHost.c_str(), sizeof(n.externalHost)-1); n.externalHost[sizeof(n.externalHost)-1] = '\0';
    uint32_t extPort = n.externalPort; parseUIntArg("externalPort", extPort);
    if (!errMsg.length() && (extPort == 0 || extPort > 65535)) errMsg = "externalPort muss 1..65535 sein.";
    if (extPort >= 1 && extPort <= 65535) n.externalPort = (uint16_t) extPort;
    String extPath = server.arg("externalApiPath"); extPath.trim(); strncpy(n.externalApiPath, extPath.c_str(), sizeof(n.externalApiPath)-1); n.externalApiPath[sizeof(n.externalApiPath)-1] = '\0';
    String extKey = server.arg("externalApiKey"); extKey.trim(); strncpy(n.externalApiKey, extKey.c_str(), sizeof(n.externalApiKey)-1); n.externalApiKey[sizeof(n.externalApiKey)-1] = '\0';

    if (!errMsg.length() && (n.startDropPercent < 0 || n.startDropPercent > 100 || n.stopRisePercent < 0 || n.stopRisePercent > 100)) errMsg = "Prozentwerte muessen zwischen 0 und 100 liegen.";
    if (!errMsg.length() && (n.pixelBrightnessPercent > 100 || n.standbyBrightnessPercent > 100)) errMsg = "Helligkeit muss 0..100 sein.";
    if (!errMsg.length() && (n.ring2BrightnessPercent > 100 || n.ring2StandbyBrightnessPercent > 100)) errMsg = "Ring-2-Helligkeit muss 0..100 sein.";
    if (!errMsg.length() && (n.scaleReadSamples < 1 || n.scaleReadSamples > 5)) errMsg = "scaleReadSamples muss 1..5 sein.";
    if (!errMsg.length() && n.oledRotation > 3) errMsg = "oledRotation muss 0..3 sein.";
    if (!errMsg.length() && (n.oledTimingRefreshMs < 50 || n.oledTimingRefreshMs > 1000)) errMsg = "oledTimingRefreshMs muss 50..1000 ms sein.";
    if (!errMsg.length() && (n.scaleReadIntervalMs < 10 || n.scaleReadIntervalMs > 500)) errMsg = "scaleReadIntervalMs muss 10..500 ms sein.";
    if (!errMsg.length() && (n.standbyAfterMs < STANDBY_MIN_MS || n.standbyAfterMs > STANDBY_MAX_MS)) errMsg = "Standby nach muss 5..300 s sein.";
    if (!errMsg.length() && (n.standbyFrameMs < STANDBY_FRAME_MIN_MS || n.standbyFrameMs > STANDBY_FRAME_MAX_MS)) errMsg = "Standby Frame-Zeit muss 30..1000 ms sein.";
    if (!errMsg.length() && (n.standbyChangeMinMs < STANDBY_CHANGE_MIN_LIMIT_MS || n.standbyChangeMinMs > STANDBY_CHANGE_MAX_LIMIT_MS)) errMsg = "Standby Change Min muss 100..5000 ms sein.";
    if (!errMsg.length() && (n.standbyChangeMaxMs < STANDBY_CHANGE_MIN_LIMIT_MS || n.standbyChangeMaxMs > STANDBY_CHANGE_MAX_LIMIT_MS)) errMsg = "Standby Change Max muss 100..5000 ms sein.";
    if (!errMsg.length() && n.standbyChangeMinMs > n.standbyChangeMaxMs) errMsg = "Standby Change Min darf nicht groesser als Max sein.";
    if (!errMsg.length() && n.standbyOnMin > PIXEL_GROUPS) errMsg = "Standby Anzahl Min darf Ringgroesse nicht ueberschreiten.";
    if (!errMsg.length() && n.standbyOnMax > PIXEL_GROUPS) errMsg = "Standby Anzahl Max darf Ringgroesse nicht ueberschreiten.";
    if (!errMsg.length() && n.standbyOnMin > n.standbyOnMax) errMsg = "Standby Anzahl Min darf nicht groesser als Max sein.";
    if (!errMsg.length() && n.standbyValueMin > n.standbyValueMax) errMsg = "Standby Value Min darf nicht groesser als Max sein.";
    if (!errMsg.length() && !(n.oledI2cClockHz >= 100000 && n.oledI2cClockHz <= 1000000)) errMsg = "oledI2cClockHz muss 100000..1000000 sein.";
    if (!errMsg.length() && (n.objectPresentG <= 0 || n.emptyThresholdG < 0 || n.retareTolG <= 0 || n.standbyWakeThresholdG <= 0 || n.oledScaleValue <= 0)) errMsg = "Gramm- und OLED-Skalierungswerte muessen positiv und sinnvoll sein.";
    if (!errMsg.length() && (n.wifiConnectTimeoutMs < 3000 || n.wifiConnectTimeoutMs > 30000)) {
      errMsg = "WLAN Timeout muss 3000..30000 ms sein.";
    }
    if (!errMsg.length() && strlen(n.configApSsid) == 0) errMsg = "Fallback-AP SSID darf nicht leer sein.";
    if (!errMsg.length() && strlen(n.configApPassword) > 0 && strlen(n.configApPassword) < 8) {
      errMsg = "Fallback-AP Passwort muss leer oder mindestens 8 Zeichen lang sein.";
    }
    const size_t apPassLen = strlen(n.configApPassword);
    if (!errMsg.length() && apPassLen > 63) errMsg = "Fallback-AP Passwort muss leer oder 8..63 Zeichen lang sein.";
    if (!errMsg.length() && n.wifiStaEnabled && strlen(n.wifiSsid) == 0) errMsg = "WLAN SSID darf bei aktivem STA nicht leer sein.";
    if (!errMsg.length() && n.wifiUseStaticIp) { IPAddress ip; if (!parseIpAddress(n.wifiLocalIp, ip) || !parseIpAddress(n.wifiGateway, ip) || !parseIpAddress(n.wifiSubnet, ip) || !parseIpAddress(n.wifiDns1, ip) || !parseIpAddress(n.wifiDns2, ip)) errMsg = "Ungueltige statische IP-Konfiguration."; }
    if (!errMsg.length() && n.externalEnabled && strlen(n.externalHost) == 0) errMsg = "externalHost darf bei aktivierter Schnittstelle nicht leer sein.";
    if (!errMsg.length() && n.externalEnabled && strlen(n.externalApiPath) == 0) errMsg = "externalApiPath darf bei aktivierter Schnittstelle nicht leer sein.";

    if (errMsg.length()) { server.send(400, "text/html", renderConfigPage(n, errMsg)); return; }
    // Diagnose erst nach erfolgreicher Pruefung starten/stoppen (vorher lief sie auch bei
    // abgelehntem Formular los und liess sich dann nicht mehr ausschalten)
    if (!activeConfig.ring1DiagnosticMode && n.ring1DiagnosticMode) ledRing1DiagnosticStart();
    else if (activeConfig.ring1DiagnosticMode && !n.ring1DiagnosticMode) ledRing1DiagnosticStop();
    pendingConfig = n;
    pendingConfigValid = true;
    server.sendHeader("Location","/");
    server.send(303);
  });
  // /reset-error (Konfigseite) und /reset (Seite "Waage aktiv") loesen denselben Reset aus
  auto resetHandler = [](){
    resetRequested = true;
    resetStatusMsg = "Reset angefordert. Nullung folgt sofort.";
    server.sendHeader("Location","/");
    server.send(303);
  };
  server.on("/reset-error", HTTP_POST, resetHandler);
  server.on("/reset", HTTP_POST, resetHandler);
  // Neustart (vom Pi): ausgefuehrt in main.cpp, nie mitten in einer Messung. Gesperrt waehrend
  // Firmware-Update und WLAN-Umzug (der Umzug steht nur im RAM und waere sonst weg).
  server.on("/api/restart", HTTP_POST, [](){
    if (otaIsBusy()) { sendJsonResult(409, false, "Firmware-Update laeuft"); return; }
    if (wifisw::state() != wifisw::State::None) { sendJsonResult(409, false, "WLAN-Umzug laeuft"); return; }
    restartRequested = true;
    sendJsonResult(200, true, "Neustart folgt");
  });
  auto disableDebugModesHandler = [](){
    disableDebugModesNow();
    server.send(200, "text/plain; charset=utf-8", "Debug deaktiviert");
  };
  server.on("/debug/off", HTTP_GET, disableDebugModesHandler);
  server.on("/debug/off", HTTP_POST, disableDebugModesHandler);

  // OTA: Pi-Ziel aus der bestehenden externen API-Konfiguration übernehmen,
  // damit nicht zwei separate Host/Port-Felder gepflegt werden müssen.
  otaInit(FIRMWARE_VERSION_STR);
  otaSetTarget(activeConfig.externalHost, activeConfig.externalPort);

  server.on("/ota/check", HTTP_POST, [](){
    if (!isConfigApplyAllowedState()) {
      server.send(409, "text/plain; charset=utf-8", "Update-Pruefung nur im Leerlauf moeglich (kein aktiver Wiege-Vorgang).");
      return;
    }
    otaSetTarget(activeConfig.externalHost, activeConfig.externalPort);
    otaCheckForUpdate();
    server.sendHeader("Location", "/ota");
    server.send(303);
  });

  server.on("/ota/apply", HTTP_POST, [](){
    if (!isConfigApplyAllowedState()) {
      server.send(409, "text/plain; charset=utf-8", "Update nur im Leerlauf moeglich (kein aktiver Wiege-Vorgang).");
      return;
    }
    if (otaGetState() != OtaState::UPDATE_AVAILABLE) {
      server.send(409, "text/plain; charset=utf-8", "Kein verfuegbares Update. Bitte zuerst pruefen.");
      return;
    }
    // Antwort vor dem (blockierenden) Update senden, da der ESP danach
    // neu startet und keine Antwort mehr senden kann.
    server.send(200, "text/plain; charset=utf-8", "Update wird gestartet. Geraet startet nach Abschluss automatisch neu.");
    delay(100);
    otaPerformUpdate();
  });

  server.on("/ota/status", HTTP_GET, [](){
    // Sicherheitsnetz (fw_safety.h): Probezeit, automatisches Zurueck, andere Firmware im Speicher.
    // Dazu, wie viele Laeufe im Flash liegen und wie viel Platz der NVS noch hat.
    Preferences nvs;
    char json[640];
    snprintf(json, sizeof(json),
      "{\"state\":%d,\"status\":\"%s\",\"current_version\":\"%s\",\"available_version\":\"%s\",\"progress\":%u,\"busy\":%s"
      ",\"fw_state\":\"%s\",\"auto_rollback\":\"%s\",\"probe_left_s\":%u,\"other_version\":\"%s\",\"can_switch\":%s"
      ",\"queue_depth\":%u,\"queue_flash\":%u,\"nvs_free\":%u}",
      (int)otaGetState(), otaGetStatusText(), FIRMWARE_VERSION_STR, otaGetAvailableVersion(),
      (unsigned)otaGetDownloadProgressPercent(), otaIsBusy() ? "true" : "false",
      fwsafe::stateText(), fwsafe::autoRollbackText(), (unsigned)fwsafe::probeSecondsLeft(millis()),
      fwsafe::otherVersion(), (!otaIsBusy() && fwsafe::canSwitch()) ? "true" : "false",
      (unsigned)externalInterfaceQueueDepth(), (unsigned)externalInterfaceQueueInFlash(), (unsigned)nvs.freeEntries());
    server.send(200, "application/json", json);
  });

  // Knopf "Vorherige Firmware starten" (Pi-Seite Firmware): beim naechsten Start die Firmware aus dem anderen
  // Speicherbereich nehmen. Die Waage prueft das Image vorher vollstaendig. Neustart ueber main.cpp, nie
  // mitten in einer Messung.
  server.on("/ota/rollback", HTTP_POST, [](){
    if (!isConfigApplyAllowedState()) { sendJsonResult(409, false, "Nur im Leerlauf moeglich (kein Glas, keine Messung)"); return; }
    if (otaIsBusy()) { sendJsonResult(409, false, "Firmware-Update laeuft"); return; }
    if (wifisw::state() != wifisw::State::None) { sendJsonResult(409, false, "WLAN-Umzug laeuft"); return; }
    if (fwsafe::otherFailed()) { sendJsonResult(409, false, "Die andere Firmware hat ihre Probezeit nicht bestanden"); return; }
    if (!fwsafe::canSwitch()) { sendJsonResult(409, false, "Keine andere Firmware im Speicher"); return; }
    if (!fwsafe::switchToOther()) { sendJsonResult(500, false, "Die andere Firmware ist nicht startfaehig"); return; }
    restartRequested = true;
    sendJsonResult(200, true, "Andere Firmware wird gestartet, die Waage startet neu");
  });

  server.on("/ota", HTTP_GET, [](){
    String h = F("<!doctype html><html lang='de'><head><meta charset='utf-8'>"
                 "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                 "<title>WAGE Firmware-Update</title>"
                 "<style>"
                 "body{font-family:sans-serif;max-width:480px;margin:2em auto;padding:0 1em;}"
                 "button{padding:0.6em 1.2em;font-size:1em;margin-top:0.6em;cursor:pointer;}"
                 "button:disabled{opacity:0.4;cursor:not-allowed;}"
                 ".warn{color:#a33;font-size:0.9em;}"
                 ".ok{color:#1a7a1a;font-size:0.9em;}"
                 ".bar-wrap{background:#ddd;border-radius:6px;height:22px;width:100%;margin:0.5em 0;overflow:hidden;}"
                 ".bar{background:#2a7;height:100%;width:0%;border-radius:6px;transition:width 0.3s;text-align:center;color:#fff;font-size:0.85em;line-height:22px;}"
                 "</style></head><body>");
    h += F("<h2>WAGE Firmware-Update</h2>");
    h += F("<p>Aktuelle Version: <b>");
    h += FIRMWARE_VERSION_STR;
    h += F("</b></p>");
    h += F("<p>Verfuegbare Version: <b><span id='avail'>-</span></b></p>");
    if (!isConfigApplyAllowedState()) {
      h += F("<p class='warn'>Geraet ist gerade aktiv — Update-Aktionen erst im Leerlauf moeglich.</p>");
    }
    h += F("<p>Status: <span id='status'>");
    h += otaGetStatusText();
    h += F("</span></p>");
    h += F("<div class='bar-wrap'><div class='bar' id='bar'>0%</div></div>");
    h += F("<p style='margin:0'><small><span id='progress'>0</span>%</small></p>");
    h += F("<br>");
    h += F("<button id='btn-check' onclick='doCheck()'>Auf Update pruefen</button><br>");
    h += F("<button id='btn-apply' onclick='doApply()' disabled>Update installieren</button><br>");
    h += F("<p><a href='/'>Zurueck</a></p>");
    h += F("<p class='warn'>Waehrend des Updates nicht vom Strom trennen.</p>");
    h += F("<script>"
           "var polling=null;"
           "function poll(){"
           "  fetch('/ota/status').then(r=>r.json()).then(d=>{"
           "    document.getElementById('status').innerText=d.status||'-';"
           "    document.getElementById('avail').innerText=d.available_version||'-';"
           "    var p=d.progress||0;"
           "    document.getElementById('progress').innerText=p;"
           "    var bar=document.getElementById('bar');"
           "    bar.style.width=p+'%';"
           "    bar.innerText=p+'%';"
           "    var busy=d.busy;"
           "    document.getElementById('btn-check').disabled=busy;"
           "    document.getElementById('btn-apply').disabled=(busy||d.state!=3);"
           "    if(busy&&!polling) polling=setInterval(poll,800);"
           "    if(!busy&&polling){clearInterval(polling);polling=null;}"
           "    if(d.state==6){location.reload();}"  // SUCCESS_PENDING_REBOOT
           "  }).catch(function(){});"
           "}"
           "function doCheck(){"
           "  document.getElementById('btn-check').disabled=true;"
           "  document.getElementById('status').innerText='Pruefe...';"
           "  fetch('/ota/check',{method:'POST'}).then(()=>{"
           "    poll();"
           "    polling=setInterval(poll,1500);"
           "  });"
           "}"
           "function doApply(){"
           "  if(!confirm('Firmware jetzt aktualisieren? Das Geraet startet danach neu.')) return;"
           "  document.getElementById('btn-apply').disabled=true;"
           "  document.getElementById('btn-check').disabled=true;"
           "  document.getElementById('status').innerText='Update wird gestartet...';"
           "  fetch('/ota/apply',{method:'POST'}).then(r=>r.text()).then(t=>{"
           "    document.getElementById('status').innerText=t;"
           "  });"
           "  polling=setInterval(poll,800);"
           "}"
           "poll();"
           "</script>");
    h += F("</body></html>");
    server.send(200, "text/html", h);
  });

  registerWifiSwitchRoutes();
  server.begin();
}

void webService(uint32_t now){
  if (!WEB_CONFIG_ENABLED) return;
  // Während aktiver Zeitmessung: kein Web-Handling um Scale-Reads nicht zu blockieren
  if (state == State::TIMING) return;

  // WLAN-Umzug (Pi hat neue Zugangsdaten vorgemerkt): Wechsel, Freigabe, Rueckfall
  wifiSwitchService(now);

  // Reconnect-Logik: nur im STA-Modus, nicht im Fallback-AP
  if (!wifiApMode && activeConfig.wifiStaEnabled) {
    if (WiFi.status() != WL_CONNECTED) {
      if ((now - lastReconnectAttemptMs) >= RECONNECT_INTERVAL_MS) {
        lastReconnectAttemptMs = now;
        const wl_status_t s = WiFi.status();
        Serial.print("[NET] Verbindung verloren (status=");
        Serial.print((int)s);
        Serial.print(" ");
        Serial.print(wifiStatusToText(s));
        Serial.println("), reconnect...");
        WiFi.disconnect(false);
        // kein delay() im Loop – WiFi-Stack braucht keinen harten Pause hier
        if (activeConfig.wifiUseStaticIp) {
          IPAddress ip, gw, sn, d1, d2;
          if (parseIpAddress(activeConfig.wifiLocalIp, ip)
              && parseIpAddress(activeConfig.wifiGateway, gw)
              && parseIpAddress(activeConfig.wifiSubnet, sn)
              && parseIpAddress(activeConfig.wifiDns1, d1)
              && parseIpAddress(activeConfig.wifiDns2, d2)) {
            WiFi.config(ip, gw, sn, d1, d2);
          }
        }
        // Waehrend eines WLAN-Umzugs mit den vorgemerkten Daten, sonst mit den gespeicherten
        const bool useNew = (wifisw::state() == wifisw::State::Trying);
        WiFi.begin(useNew ? wifisw::ssid() : activeConfig.wifiSsid, useNew ? wifisw::pass() : activeConfig.wifiPassword);
        Serial.println(useNew ? "[NET] reconnect begin gesendet (vorgemerktes WLAN)" : "[NET] reconnect begin gesendet");
      }
    } else if (lastReconnectAttemptMs != 0) {
      // Verbindung wieder da
      Serial.print("[NET] reconnect erfolgreich, IP=");
      Serial.println(WiFi.localIP().toString());
      networkInfo = WiFi.localIP().toString();
      lastReconnectAttemptMs = 0;
      externalInterfaceRequestHeartbeat();  // dem Pi sofort Bescheid geben (z.B. nach einem WLAN-Umzug)
    }
  }

  // Fallback-AP: alle 60s versuchen ob wage-net wieder erreichbar ist
  if (wifiApMode && activeConfig.wifiStaEnabled && activeConfig.wifiSsid[0] != '\0') {
    static constexpr uint32_t AP_RETRY_INTERVAL_MS = 60000;
    static constexpr uint32_t AP_RETRY_WAIT_MS     = 8000;
    static bool apRetryInProgress = false;
    static uint32_t apRetryStartMs = 0;

    // Nicht abschalten, solange ein Geraet (z.B. Handy mit Konfigseite) am AP haengt:
    // der Wechsel in den STA-Modus trennt den AP fuer bis zu 8 s.
    if (!apRetryInProgress && (now - lastReconnectAttemptMs) >= AP_RETRY_INTERVAL_MS
        && WiFi.softAPgetStationNum() == 0) {
      lastReconnectAttemptMs = now;
      apRetryStartMs = now;
      apRetryInProgress = true;
      Serial.println("[NET] Fallback-AP: versuche STA-Reconnect...");
      WiFi.softAPdisconnect(false);
      WiFi.mode(WIFI_STA);
      WiFi.setSleep(false);
      if (activeConfig.wifiUseStaticIp) {
        IPAddress ip, gw, sn, d1, d2;
        if (parseIpAddress(activeConfig.wifiLocalIp, ip)
            && parseIpAddress(activeConfig.wifiGateway, gw)
            && parseIpAddress(activeConfig.wifiSubnet, sn)
            && parseIpAddress(activeConfig.wifiDns1, d1)
            && parseIpAddress(activeConfig.wifiDns2, d2)) {
          WiFi.config(ip, gw, sn, d1, d2);
        }
      }
      WiFi.begin(activeConfig.wifiSsid, activeConfig.wifiPassword);
    }

    if (apRetryInProgress) {
      if (WiFi.status() == WL_CONNECTED) {
        apRetryInProgress = false;
        Serial.print("[NET] Fallback-AP -> STA erfolgreich, IP=");
        Serial.println(WiFi.localIP().toString());
        wifiApMode = false;
        networkInfo = WiFi.localIP().toString();
        showNetworkStatus("WLAN", networkInfo, false);  // im Betrieb nicht blockieren
        lastReconnectAttemptMs = 0;
        externalInterfaceRequestHeartbeat();  // dem Pi sofort Bescheid geben, nicht erst nach 30 s
      } else if ((now - apRetryStartMs) >= AP_RETRY_WAIT_MS) {
        apRetryInProgress = false;
        Serial.println("[NET] Fallback-AP: STA fehlgeschlagen, bleibe im AP");
        WiFi.disconnect(false);
        WiFi.mode(WIFI_AP);
        WiFi.setSleep(false);
        WiFi.softAP(activeConfig.configApSsid, activeConfig.configApPassword);
      }
      // sonst: warten auf nächsten webService()-Aufruf, Loop läuft frei weiter
    }
  }

  const bool isIdleState = (state == State::IDLE_WAIT_GLASS || state == State::STANDBY);
  const uint32_t interval = isIdleState ? WEB_SERVICE_INTERVAL_IDLE_MS : WEB_SERVICE_INTERVAL_BUSY_MS;
  if (now - lastWebServiceMs < interval) return;
  lastWebServiceMs = now;
  server.handleClient();
}

bool webHasPendingConfig() { return pendingConfigValid; }
RuntimeConfig webGetPendingConfig() { return pendingConfig; }
void webClearPendingConfig() { pendingConfigValid = false; }
bool webIsResetRequested() { return resetRequested; }
bool webIsRestartRequested() { return restartRequested; }
void webClearResetRequested() { resetRequested = false; }
void webSetResetStatusMsg(const String& msg) { resetStatusMsg = msg; }
bool webIsWifiApMode() { return wifiApMode; }
