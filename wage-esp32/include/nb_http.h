#pragma once

#include <stddef.h>
#include <stdint.h>

// Nicht-blockierender HTTP-POST fuer kleine Anfragen (Heartbeat an den Pi).
//
// Hintergrund: HTTPClient wartet beim Verbinden und auf die Antwort. Lief der Heartbeat, waehrend das
// Glas bereitstand, konnte die Hauptschleife bis ~1,1 s stehen - begann genau dann jemand zu trinken,
// wurde der Messstart zu spaet erkannt und die Zeit zu kurz gemessen.
//
// Dieser Client arbeitet mit einem Socket im O_NONBLOCK-Modus (wie WiFiClient::connect intern) und
// select() mit Timeout 0: kein Aufruf wartet auf das Netzwerk. Die Hauptschleife ruft step() bei jedem
// Durchlauf auf, bis Done oder Failed kommt. Nur IPv4-Adressen (eine Namensaufloesung wuerde blockieren).
namespace nbhttp {

enum class Poll : uint8_t { Idle, Pending, Done, Failed };

// Schnittstelle, damit die Host-Tests des Lauf-Moduls einen Ersatz einsetzen koennen.
class Transport {
 public:
  virtual ~Transport() {}
  // false: sofort gescheitert (keine IPv4-Adresse, kein Socket, Anfrage zu gross, Verbindung abgelehnt)
  virtual bool start(const char* ip, uint16_t port, const char* path, const char* apiKey,
                     const char* body, uint32_t nowMs, uint32_t timeoutMs) = 0;
  // Fuehrt die Anfrage weiter. Done: HTTP-Status liegt vor (status()). Failed: Fehler oder Zeit abgelaufen.
  virtual Poll step(uint32_t nowMs) = 0;
  virtual void cancel() = 0;
  virtual bool busy() const = 0;
  virtual int status() const = 0;
};

class Client final : public Transport {
 public:
  ~Client() override;
  bool start(const char* ip, uint16_t port, const char* path, const char* apiKey,
             const char* body, uint32_t nowMs, uint32_t timeoutMs) override;
  Poll step(uint32_t nowMs) override;
  void cancel() override;
  bool busy() const override { return phase_ != Phase::Idle; }
  int status() const override { return status_; }

 private:
  enum class Phase : uint8_t { Idle, Connecting, Sending, Receiving };
  Poll fail();
  Poll advance();
  int fd_ = -1;
  Phase phase_ = Phase::Idle;
  uint32_t startMs_ = 0;
  uint32_t timeoutMs_ = 0;
  char req_[768] = {};
  size_t reqLen_ = 0;
  size_t sent_ = 0;
  char resp_[64] = {};   // nur die Statuszeile wird gebraucht
  size_t respLen_ = 0;
  int status_ = 0;
};

// true, wenn text eine IPv4-Adresse in Punktschreibweise ist (dann kann der Client sie ohne DNS nutzen)
bool isIpv4Literal(const char* text);

}  // namespace nbhttp
