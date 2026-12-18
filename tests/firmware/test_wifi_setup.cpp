// Host test of the phone Wi-Fi setup page in the real HarveyRobot.ino (included
// below). Intent, from the approved plan for switching the robot's Wi-Fi without
// reflashing: on the robot's own hotspot a phone can save a new network at /wifi
// with the same checks and keys as the USB set network command; replies and USB
// output never hold the password; unknown paths redirect to /wifi and every name
// resolves to the robot; on a joined network /wifi is 404; and the page leaves
// the watchdog, the start boost and the motors alone.
#include <cstring>
#include <iostream>
#include "HarveyRobot.ino"

static int failures = 0;
#define CHECK(cond) do { if (!(cond)) { ++failures; \
  std::cout << "FAIL line " << __LINE__ << ": " #cond "\n"; } } while (0)

static const char* PASSWORD = "correct horse 42";

static void run(unsigned long ms) {
  for (unsigned long i = 0; i < ms; i++) { board.now++; loop(); }
}
static void cmd(char d) { server.request("/cmd", {{"d", std::string(1, d)}, {"s", "220"}}); }
static bool stopped() {
  return !isMoving && board.duty[LEFT_EN] == 0 && board.duty[RIGHT_EN] == 0 &&
         board.level[LEFT_IN1] == LOW && board.level[LEFT_IN2] == LOW &&
         board.level[RIGHT_IN1] == LOW && board.level[RIGHT_IN2] == LOW;
}

// A power cycle: the saved settings stay, everything else starts over.
static void boot(bool joined) {
  stopMotors();
  WiFi = WiFiStub();
  WiFi.networkUp = joined;
  MDNS = MdnsStub();
  dns = DNSServer();
  restartAtMs = 0;
  Serial.in.clear();
  Serial.out.clear();
  ESP = EspStub();
  setup();
}
static void hotspot() { savedSettings.clear(); boot(false); }
static void post(const std::string& ssid, const std::string& pass) {
  server.request("/wifi", {{"ssid", ssid}, {"pass", pass}}, HTTP_POST);
}
// True when the secret reached the reply, the USB output or the DNS answer.
static bool leaks(const std::string& secret) {
  return server.body.find(secret) != std::string::npos ||
         Serial.out.find(secret) != std::string::npos ||
         dns.domain.find(secret) != std::string::npos;
}

static void formIsServedOnTheHotspotAndDriveStaysAtRoot() {
  hotspot();
  server.request("/wifi");
  CHECK(server.code == 200 && server.type == "text/html; charset=utf-8");
  CHECK(server.body.find("<form method=\"POST\" action=\"/wifi\"") != std::string::npos);
  CHECK(server.body.find("<meta charset=\"utf-8\">") != std::string::npos);
  CHECK(server.body.find("name=\"ssid\"") != std::string::npos);
  // Network names are case-sensitive, so phone keyboards must not change them.
  CHECK(server.body.find("autocapitalize=\"none\" autocorrect=\"off\"") != std::string::npos);
  CHECK(server.body.find("name=\"pass\" type=\"password\"") != std::string::npos);
  server.request("/");
  CHECK(server.code == 200 && server.body.find("Harvey Robot Wi-Fi Control") != std::string::npos);
}

static void validSaveUsesTheUsbKeysNamesTheNetworkAndRestartsAboutASecondLater() {
  hotspot();
  post("Spare Phone 2", PASSWORD);
  CHECK(server.code == 200 && server.type == "text/plain; charset=utf-8");
  CHECK(savedSettings["ssid"] == "Spare Phone 2" && savedSettings["pass"] == PASSWORD);
  CHECK(server.body.find("Spare Phone 2") != std::string::npos);
  CHECK(!leaks(PASSWORD));
  CHECK(ESP.restarts == 0);  // the reply goes out first
  run(900);
  CHECK(ESP.restarts == 0);
  run(200);
  CHECK(ESP.restarts == 1);
  CHECK(!leaks(PASSWORD));
  boot(true);  // the next boot joins what the phone saved
  CHECK(WiFi.ssid == "Spare Phone 2" && WiFi.pass == PASSWORD);
  CHECK(!leaks(PASSWORD));
}

static void nonAsciiNameIsSavedAsTheUtf8BytesTheUsbToolSaves() {
  hotspot();
  const std::string name = "Spare Phone\xE2\x80\x99s iPhone";  // curly apostrophe, as an older iPhone names itself
  post(name, PASSWORD);
  CHECK(server.code == 200 && server.type == "text/plain; charset=utf-8");
  CHECK(savedSettings["ssid"] == name);
  CHECK(server.body.find(name) != std::string::npos);
  CHECK(!leaks(PASSWORD));
}

static void refusedFormsSaveNothingAndEchoNoPassword() {
  hotspot();
  struct Case { std::string ssid, pass; };
  const Case cases[] = {
    {"", PASSWORD},
    {std::string(33, 'n'), PASSWORD},
    {"Spare Phone 2", ""},
    {"Spare Phone 2", "short77"},
    {"Spare Phone 2", std::string(64, 'p')},  // 64 characters is only valid as a hex key
    {"Spare Phone 2", std::string(64, 'z')},
    {"Spare Phone 2", std::string(64, 'a') + "a"},
  };
  for (const Case& c : cases) {
    server.body.clear();
    post(c.ssid, c.pass);
    CHECK(server.code == 400);
    CHECK(server.body.find("Nothing changed") != std::string::npos);
    CHECK(c.pass.empty() || !leaks(c.pass));
  }
  CHECK(savedSettings.empty());
  run(5000);
  CHECK(ESP.restarts == 0);
  post("Spare Phone 2", std::string(64, 'a'));  // a 64 digit hex key is valid
  CHECK(server.code == 200 && savedSettings["pass"] == std::string(64, 'a'));
}

static void joinedNetworkAnswers404OnWifiAndSavesNothing() {
  savedSettings = {{"ssid", "Home"}, {"pass", "homepass99"}};
  boot(true);
  CHECK(WiFi.currentMode == WIFI_STA);
  CHECK(!dns.started);
  server.request("/wifi");
  CHECK(server.code == 404);
  post("Other", PASSWORD);
  CHECK(server.code == 404);
  CHECK(savedSettings["ssid"] == "Home" && savedSettings["pass"] == "homepass99");
  run(5000);
  CHECK(ESP.restarts == 0 && dns.polls == 0);
  server.request("/nowhere");
  CHECK(server.code == 404 && server.headers.count("Location") == 0);
  server.request("/health");
  CHECK(server.code == 200);
}

static void hotspotRedirectsUnknownPathsAndAnswersEveryName() {
  hotspot();
  CHECK(dns.started && dns.port == 53 && dns.domain == "*" && dns.answer == "192.168.4.1");
  for (const char* path : {"/generate_204", "/hotspot-detect.html", "/ncsi.txt"}) {
    server.request(path);
    CHECK(server.code == 302);
    CHECK(server.headers["Location"] == "http://192.168.4.1/wifi");
  }
  int before = dns.polls;
  run(10);
  CHECK(dns.polls == before + 10);
}

static void setupPageLeavesWatchdogBoostAndMotorsAlone() {
  hotspot();
  cmd('F');
  run(50);  // inside the start boost
  unsigned long cmdAt = lastCmdTime;
  SimBoard before = board;
  server.request("/wifi");
  server.request("/generate_204");
  post("Spare Phone 2", "short77");  // refused
  CHECK(lastCmdTime == cmdAt);
  CHECK(isMoving && boost.boosting && !watchdogTripped);
  CHECK(std::memcmp(before.level, board.level, sizeof board.level) == 0);
  CHECK(std::memcmp(before.duty, board.duty, sizeof board.duty) == 0);
  // The page does not feed the watchdog: it stops on the command's schedule.
  run(WATCHDOG_MS - 50);
  server.request("/wifi");
  CHECK(isMoving);
  run(1);
  CHECK(stopped() && watchdogTripped);
  // A good save moves and stops nothing until the restart itself.
  cmd('F');
  post("Spare Phone 2", PASSWORD);
  CHECK(isMoving && ESP.restarts == 0);
  run(1100);
  CHECK(ESP.restarts == 1 && ESP.dutyAtRestart == 0);
}

int main() {
  formIsServedOnTheHotspotAndDriveStaysAtRoot();
  validSaveUsesTheUsbKeysNamesTheNetworkAndRestartsAboutASecondLater();
  nonAsciiNameIsSavedAsTheUtf8BytesTheUsbToolSaves();
  refusedFormsSaveNothingAndEchoNoPassword();
  joinedNetworkAnswers404OnWifiAndSavesNothing();
  hotspotRedirectsUnknownPathsAndAnswersEveryName();
  setupPageLeavesWatchdogBoostAndMotorsAlone();
  std::cout << (failures ? "FAILED: " : "all passed, failures: ") << failures << "\n";
  return failures ? 1 : 0;
}
