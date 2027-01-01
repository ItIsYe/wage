#pragma once

#include <Arduino.h>

#include "types.h"

void externalInterfaceInit(const RuntimeConfig& cfg, const char* firmwareVersion, uint32_t bootId);
void externalInterfaceUpdateConfig(const RuntimeConfig& cfg);
// false: Schnittstelle ausgeschaltet, Lauf wird nicht gepuffert
bool externalInterfaceEnqueueRun(const RunDataSnapshot& snapshot);
namespace nbhttp { class Transport; }

// safeToRetry: Heartbeat und Senden der Queue sind erlaubt (Waage im Leerlauf).
// heartbeatAllowed: der Heartbeat darf zusaetzlich auch ausserhalb des Leerlaufs starten (z.B. bei
// bereitstehendem Glas, damit der Pi die Waage nicht nach 90 s als offline anzeigt). Er wartet nie auf
// das Netzwerk (siehe nb_http.h). Ein laufender Heartbeat wird in jedem Zustand weitergefuehrt.
void externalInterfaceService(uint32_t now, bool safeToRetry, bool heartbeatAllowed = false);
size_t externalInterfaceQueueDepth();
// So viele Laeufe der Queue liegen im Flash (alle, ausser der NVS ist knapp: dann die neuesten 20)
size_t externalInterfaceQueueInFlash();
// Der Pi hat seit dem Start mindestens einmal per HTTP geantwortet (fuer die Probezeit nach einem Update)
bool externalInterfacePiAnswered();
// Pi-Schnittstelle an und Ziel eingetragen
bool externalInterfaceHasTarget();
// Nur fuer die Host-Tests: Ersatz fuer den Heartbeat-Client (nullptr = wieder der echte)
void externalInterfaceSetHeartbeatTransport(nbhttp::Transport* transport);
// Zeitpunkt (millis) der letzten erfolgreichen Heartbeat-Antwort des Pi, 0 = noch keine
uint32_t externalInterfaceLastHeartbeatOkMs();
// Naechsten Heartbeat sofort senden (z.B. direkt nach einem WLAN-Wechsel)
void externalInterfaceRequestHeartbeat();
const char* externalInterfaceLastStatus();
bool externalInterfaceHasSendError();
uint32_t externalInterfaceErrorEventCounter();
