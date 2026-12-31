// Host-Tests fuer den nicht-blockierenden HTTP-Client (echte Sockets ueber 127.0.0.1).
#include <unity.h>

#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>

#include <atomic>
#include <cstdlib>
#include <cstring>
#include <chrono>
#include <string>
#include <thread>

#include "nb_http.h"

static uint32_t nowMs() {
  using namespace std::chrono;
  return (uint32_t)duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count();
}

// Kleiner Test-Server: nimmt eine Verbindung an und antwortet nach dem Muster der Funktion.
struct TestServer {
  int fd = -1;
  uint16_t port = 0;
  std::thread th;
  std::string request;
  std::atomic<bool> stop{false};

  template <class Fn> void run(Fn fn) {
    fd = socket(AF_INET, SOCK_STREAM, 0);
    int one = 1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    sockaddr_in a{};
    a.sin_family = AF_INET;
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    a.sin_port = 0;
    bind(fd, (sockaddr*)&a, sizeof a);
    listen(fd, 1);
    socklen_t l = sizeof a;
    getsockname(fd, (sockaddr*)&a, &l);
    port = ntohs(a.sin_port);
    th = std::thread([this, fn]() {
      int c = accept(fd, nullptr, nullptr);
      if (c < 0) return;
      fn(this, c);
      close(c);
    });
  }
  // liest Kopf + Body (Content-Length) vollstaendig
  void readRequest(int c) {
    char buf[1024];
    for (;;) {
      ssize_t n = recv(c, buf, sizeof buf, 0);
      if (n <= 0) return;
      request.append(buf, (size_t)n);
      size_t he = request.find("\r\n\r\n");
      if (he == std::string::npos) continue;
      size_t cl = request.find("Content-Length: ");
      size_t len = cl == std::string::npos ? 0 : (size_t)atoi(request.c_str() + cl + 16);
      if (request.size() >= he + 4 + len) return;
    }
  }
  ~TestServer() {
    stop = true;
    if (fd >= 0) { shutdown(fd, SHUT_RDWR); close(fd); }
    if (th.joinable()) th.join();
  }
};

// Treibt den Client bis Done/Failed; misst die laengste Dauer eines einzelnen step()-Aufrufs.
static nbhttp::Poll drive(nbhttp::Client& c, uint32_t& maxStepMs, uint32_t limitMs = 5000) {
  const uint32_t t0 = nowMs();
  maxStepMs = 0;
  for (;;) {
    const uint32_t a = nowMs();
    const nbhttp::Poll p = c.step(nowMs());
    const uint32_t d = nowMs() - a;
    if (d > maxStepMs) maxStepMs = d;
    if (p == nbhttp::Poll::Done || p == nbhttp::Poll::Failed || p == nbhttp::Poll::Idle) return p;
    if (nowMs() - t0 > limitMs) return nbhttp::Poll::Pending;
    std::this_thread::sleep_for(std::chrono::milliseconds(1));
  }
}

void setUp() {}
void tearDown() {}

void test_post_success_reports_status_and_sends_body() {
  TestServer s;
  s.run([](TestServer* self, int c) {
    self->readRequest(c);
    const char* r = "HTTP/1.1 201 Created\r\nContent-Length: 2\r\n\r\n{}";
    send(c, r, strlen(r), 0);
  });
  nbhttp::Client cl;
  TEST_ASSERT_TRUE(cl.start("127.0.0.1", s.port, "/api/v1/runs/heartbeat", "", "{\"device_id\":\"w\"}", nowMs(), 3000));
  uint32_t maxStep;
  TEST_ASSERT_EQUAL(nbhttp::Poll::Done, drive(cl, maxStep));
  TEST_ASSERT_EQUAL_INT(201, cl.status());
  TEST_ASSERT_FALSE(cl.busy());
  s.th.join();
  TEST_ASSERT_TRUE(s.request.find("POST /api/v1/runs/heartbeat HTTP/1.1\r\n") == 0);
  TEST_ASSERT_TRUE(s.request.find("Content-Length: 17\r\n") != std::string::npos);
  TEST_ASSERT_TRUE(s.request.find("\r\n\r\n{\"device_id\":\"w\"}") != std::string::npos);
  TEST_ASSERT_TRUE(s.request.find("X-API-Key") == std::string::npos);
}

void test_api_key_header_is_sent() {
  TestServer s;
  s.run([](TestServer* self, int c) {
    self->readRequest(c);
    const char* r = "HTTP/1.1 200 OK\r\n\r\n";
    send(c, r, strlen(r), 0);
  });
  nbhttp::Client cl;
  TEST_ASSERT_TRUE(cl.start("127.0.0.1", s.port, "/hb", "geheim", "{}", nowMs(), 3000));
  uint32_t maxStep;
  TEST_ASSERT_EQUAL(nbhttp::Poll::Done, drive(cl, maxStep));
  s.th.join();
  TEST_ASSERT_TRUE(s.request.find("X-API-Key: geheim\r\n") != std::string::npos);
}

// Antwort kommt in Stuecken: step() darf dazwischen nicht warten.
void test_split_status_line_is_parsed_without_blocking() {
  TestServer s;
  s.run([](TestServer* self, int c) {
    self->readRequest(c);
    send(c, "HTTP/1.1 4", 10, 0);
    std::this_thread::sleep_for(std::chrono::milliseconds(300));
    send(c, "04 Not Found\r\n\r\n", 16, 0);
  });
  nbhttp::Client cl;
  TEST_ASSERT_TRUE(cl.start("127.0.0.1", s.port, "/x", "", "{}", nowMs(), 3000));
  uint32_t maxStep;
  TEST_ASSERT_EQUAL(nbhttp::Poll::Done, drive(cl, maxStep));
  TEST_ASSERT_EQUAL_INT(404, cl.status());
  TEST_ASSERT_TRUE(maxStep < 100);   // ein wartender Client laege bei >= 300 ms
}

// Server nimmt an, antwortet aber nie: Pending ohne Warten, dann Failed nach dem Timeout.
void test_silent_server_times_out_without_blocking() {
  TestServer s;
  s.run([](TestServer* self, int c) {
    self->readRequest(c);
    while (!self->stop) std::this_thread::sleep_for(std::chrono::milliseconds(5));
  });
  nbhttp::Client cl;
  const uint32_t t0 = nowMs();
  TEST_ASSERT_TRUE(cl.start("127.0.0.1", s.port, "/x", "", "{}", t0, 400));   // Timeout 400 ms
  uint32_t maxStep;
  TEST_ASSERT_EQUAL(nbhttp::Poll::Failed, drive(cl, maxStep));
  const uint32_t took = nowMs() - t0;
  TEST_ASSERT_TRUE(took >= 400 && took < 1500);
  TEST_ASSERT_TRUE(maxStep < 100);   // ein wartender Client laege beim Timeout (400 ms)
  TEST_ASSERT_FALSE(cl.busy());
}

void test_refused_connection_fails() {
  // Freien Port besorgen und wieder schliessen: dort lauscht niemand
  int fd = socket(AF_INET, SOCK_STREAM, 0);
  sockaddr_in a{};
  a.sin_family = AF_INET;
  a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
  bind(fd, (sockaddr*)&a, sizeof a);
  socklen_t l = sizeof a;
  getsockname(fd, (sockaddr*)&a, &l);
  const uint16_t port = ntohs(a.sin_port);
  close(fd);
  nbhttp::Client cl;
  if (cl.start("127.0.0.1", port, "/x", "", "{}", nowMs(), 2000)) {
    uint32_t maxStep;
    TEST_ASSERT_EQUAL(nbhttp::Poll::Failed, drive(cl, maxStep));
  }
  TEST_ASSERT_FALSE(cl.busy());
}

void test_garbage_response_fails() {
  TestServer s;
  s.run([](TestServer* self, int c) {
    self->readRequest(c);
    send(c, "hallo\r\n", 7, 0);
  });
  nbhttp::Client cl;
  TEST_ASSERT_TRUE(cl.start("127.0.0.1", s.port, "/x", "", "{}", nowMs(), 3000));
  uint32_t maxStep;
  TEST_ASSERT_EQUAL(nbhttp::Poll::Failed, drive(cl, maxStep));
}

void test_closed_without_answer_fails() {
  TestServer s;
  s.run([](TestServer* self, int c) { self->readRequest(c); });
  nbhttp::Client cl;
  TEST_ASSERT_TRUE(cl.start("127.0.0.1", s.port, "/x", "", "{}", nowMs(), 3000));
  uint32_t maxStep;
  TEST_ASSERT_EQUAL(nbhttp::Poll::Failed, drive(cl, maxStep));
}

void test_hostname_and_oversize_are_rejected() {
  nbhttp::Client cl;
  TEST_ASSERT_FALSE(cl.start("wage-pi.local", 8000, "/x", "", "{}", nowMs(), 1000));
  std::string big(800, 'x');
  TEST_ASSERT_FALSE(cl.start("127.0.0.1", 8000, "/x", "", big.c_str(), nowMs(), 1000));
  TEST_ASSERT_FALSE(cl.busy());
  TEST_ASSERT_TRUE(nbhttp::isIpv4Literal("192.168.50.1"));
  TEST_ASSERT_FALSE(nbhttp::isIpv4Literal("wage-pi.local"));
  TEST_ASSERT_FALSE(nbhttp::isIpv4Literal(""));
}

void test_cancel_while_pending() {
  TestServer s;
  s.run([](TestServer* self, int c) {
    self->readRequest(c);
    while (!self->stop) std::this_thread::sleep_for(std::chrono::milliseconds(5));
  });
  nbhttp::Client cl;
  TEST_ASSERT_TRUE(cl.start("127.0.0.1", s.port, "/x", "", "{}", nowMs(), 3000));
  cl.step(nowMs());
  TEST_ASSERT_TRUE(cl.busy());
  cl.cancel();
  TEST_ASSERT_FALSE(cl.busy());
  TEST_ASSERT_EQUAL(nbhttp::Poll::Idle, cl.step(nowMs()));
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_post_success_reports_status_and_sends_body);
  RUN_TEST(test_api_key_header_is_sent);
  RUN_TEST(test_split_status_line_is_parsed_without_blocking);
  RUN_TEST(test_silent_server_times_out_without_blocking);
  RUN_TEST(test_refused_connection_fails);
  RUN_TEST(test_garbage_response_fails);
  RUN_TEST(test_closed_without_answer_fails);
  RUN_TEST(test_hostname_and_oversize_are_rejected);
  RUN_TEST(test_cancel_while_pending);
  return UNITY_END();
}
