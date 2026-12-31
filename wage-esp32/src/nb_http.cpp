#include "nb_http.h"

#include <errno.h>
#include <stdio.h>
#include <string.h>

#ifdef ARDUINO
// Gleiche Header wie WiFiClient.cpp im Arduino-Core (lwIP-Sockets; fcntl/select/close laufen ueber das VFS)
#include <Arduino.h>
#include <lwip/sockets.h>
#include <unistd.h>
#else
#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <unistd.h>
#endif

#if !defined(ARDUINO) && defined(MSG_NOSIGNAL)
static constexpr int kSendFlags = MSG_NOSIGNAL;  // Host-Tests: kein SIGPIPE, wenn die Gegenseite schon zu ist
#else  // lwIP kennt keine Signale (MSG_NOSIGNAL ist dort nur ein Platzhalter)
static constexpr int kSendFlags = 0;
#endif

namespace nbhttp {

bool isIpv4Literal(const char* text) {
  if (text == nullptr || *text == '\0') return false;
  struct in_addr a;
  return inet_pton(AF_INET, text, &a) == 1;
}

Client::~Client() { cancel(); }

void Client::cancel() {
  if (fd_ >= 0) {
    close(fd_);
    fd_ = -1;
  }
  phase_ = Phase::Idle;
}

Poll Client::fail() {
  cancel();
  return Poll::Failed;
}

bool Client::start(const char* ip, uint16_t port, const char* path, const char* apiKey,
                   const char* body, uint32_t nowMs, uint32_t timeoutMs) {
  cancel();
  status_ = 0;
  sent_ = 0;
  respLen_ = 0;
  resp_[0] = '\0';
  if (ip == nullptr || path == nullptr || body == nullptr) return false;

  struct sockaddr_in addr;
  memset(&addr, 0, sizeof(addr));
  addr.sin_family = AF_INET;
  addr.sin_port = htons(port);
  if (inet_pton(AF_INET, ip, &addr.sin_addr) != 1) return false;

  const bool withKey = apiKey != nullptr && apiKey[0] != '\0';
  const size_t bodyLen = strlen(body);
  const int head = snprintf(req_, sizeof(req_),
                            "POST %s HTTP/1.1\r\n"
                            "Host: %s:%u\r\n"
                            "Content-Type: application/json\r\n"
                            "Content-Length: %u\r\n"
                            "Connection: close\r\n"
                            "%s%s%s"
                            "\r\n",
                            path, ip, (unsigned)port, (unsigned)bodyLen,
                            withKey ? "X-API-Key: " : "", withKey ? apiKey : "", withKey ? "\r\n" : "");
  if (head <= 0 || (size_t)head + bodyLen >= sizeof(req_)) return false;
  memcpy(req_ + head, body, bodyLen);
  reqLen_ = (size_t)head + bodyLen;

  fd_ = socket(AF_INET, SOCK_STREAM, 0);
  if (fd_ < 0) {
    fd_ = -1;
    return false;
  }
  const int flags = fcntl(fd_, F_GETFL, 0);
  if (flags < 0 || fcntl(fd_, F_SETFL, flags | O_NONBLOCK) < 0) {
    cancel();
    return false;
  }
  const int res = connect(fd_, (struct sockaddr*)&addr, sizeof(addr));
  if (res < 0 && errno != EINPROGRESS) {
    cancel();
    return false;
  }
  startMs_ = nowMs;
  timeoutMs_ = timeoutMs;
  phase_ = (res == 0) ? Phase::Sending : Phase::Connecting;
  return true;
}

Poll Client::step(uint32_t nowMs) {
  if (phase_ == Phase::Idle) return Poll::Idle;
  // Erst weiterarbeiten, dann die Zeit pruefen: eine Antwort, die eintraf, waehrend die Hauptschleife
  // anderweitig beschaeftigt war, zaehlt noch.
  const Poll r = advance();
  if (r == Poll::Pending && (uint32_t)(nowMs - startMs_) >= timeoutMs_) return fail();
  return r;
}

Poll Client::advance() {
  if (phase_ == Phase::Connecting) {
    fd_set wfds;
    FD_ZERO(&wfds);
    FD_SET(fd_, &wfds);
    struct timeval tv;
    tv.tv_sec = 0;
    tv.tv_usec = 0;  // nicht warten
    const int r = select(fd_ + 1, nullptr, &wfds, nullptr, &tv);
    if (r < 0) return fail();
    if (r == 0) return Poll::Pending;
    int err = 0;
    socklen_t len = sizeof(err);
    if (getsockopt(fd_, SOL_SOCKET, SO_ERROR, &err, &len) < 0 || err != 0) return fail();
    phase_ = Phase::Sending;
  }

  if (phase_ == Phase::Sending) {
    while (sent_ < reqLen_) {
      const ssize_t n = send(fd_, req_ + sent_, reqLen_ - sent_, kSendFlags);
      if (n > 0) {
        sent_ += (size_t)n;
        continue;
      }
      if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return Poll::Pending;
      return fail();
    }
    phase_ = Phase::Receiving;
  }

  // Receiving: nur die Statuszeile ("HTTP/1.1 201 Created\r\n") lesen
  while (strstr(resp_, "\r\n") == nullptr && respLen_ < sizeof(resp_) - 1) {
    const ssize_t n = recv(fd_, resp_ + respLen_, sizeof(resp_) - 1 - respLen_, 0);
    if (n > 0) {
      respLen_ += (size_t)n;
      resp_[respLen_] = '\0';
      continue;
    }
    if (n == 0) break;  // Gegenseite hat geschlossen
    if (errno == EAGAIN || errno == EWOULDBLOCK) return Poll::Pending;
    return fail();
  }
  int code = 0;
  const bool ok = strstr(resp_, "\r\n") != nullptr && strncmp(resp_, "HTTP/1.", 7) == 0 &&
                  sscanf(resp_ + 7, "%*c %d", &code) == 1 && code >= 100 && code <= 599;
  cancel();
  if (!ok) return Poll::Failed;
  status_ = code;
  return Poll::Done;
}

}  // namespace nbhttp
