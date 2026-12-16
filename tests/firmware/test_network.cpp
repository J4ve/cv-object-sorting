// Host test of the network side of the real HarveyRobot.ino (included below), with
// a simulated network, saved settings and USB serial. Intent, from the approved
// plan for joining a saved network: the robot joins the network saved over USB,
// starts its own hotspot when nothing is saved or the join takes 15 s, keeps
// rejoining after a drop without restarting the motors, never prints the password,
// and answers GET /health without touching the motors or the watchdog.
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
static void type(const std::string& bytes) {
  for (char c : bytes) Serial.in.push_back(c);
  run(1);
}
static bool printed(const std::string& text) { return Serial.out.find(text) != std::string::npos; }
static int count(const std::string& text) {
  int n = 0;
  for (size_t at = 0; (at = Serial.out.find(text, at)) != std::string::npos; at++) n++;
  return n;
}
static bool called(const char* what) {
  for (auto& c : WiFi.calls) if (c == what) return true;
  return false;
}
static int order(const char* what) {
  for (size_t i = 0; i < WiFi.calls.size(); i++) if (WiFi.calls[i] == what) return i;
  return -1;
}
static void cmd(char d) { server.request("/cmd", {{"d", std::string(1, d)}, {"s", "220"}}); }
static bool stopped() {
  return !isMoving && board.duty[LEFT_EN] == 0 && board.duty[RIGHT_EN] == 0 &&
         board.level[LEFT_IN1] == LOW && board.level[LEFT_IN2] == LOW &&
         board.level[RIGHT_IN1] == LOW && board.level[RIGHT_IN2] == LOW;
}

// A power cycle: the saved settings stay, everything else starts over.
static void boot(bool networkUp = false, unsigned long joinDelay = 0) {
  stopMotors();
  WiFi = WiFiStub();
  WiFi.networkUp = networkUp;
  WiFi.joinDelay = joinDelay;
  MDNS = MdnsStub();
  Serial.in.clear();
  Serial.out.clear();
  ESP = EspStub();
  serialLine = LineReader();
  pendingName = "";
  setup();
}
static void save(const char* name) {
  savedSettings = {{"ssid", name}, {"pass", PASSWORD}};
}

static void nothingSavedStartsTheHotspotAtOnce() {
  savedSettings.clear();
  unsigned long before = board.now;
  boot(true);
  CHECK(!called("begin"));
  CHECK(WiFi.currentMode == WIFI_AP);
  CHECK(WiFi.apSsid == AP_SSID && WiFi.apPass == AP_PASS);
  CHECK(board.now - before < JOIN_TIMEOUT_MS);
  CHECK(printed("mode=ap ip=192.168.4.1 joined=no stations=1 uptime="));
  CHECK(MDNS.name == "");
}

static void joinThatTimesOutFallsBackToTheHotspot() {
  save("Spare Phone 2");
  boot(false);
  CHECK(called("begin"));
  CHECK(WiFi.currentMode == WIFI_AP);
  CHECK(WiFi.apSsid == AP_SSID);
  CHECK(board.now - WiFi.begunAt >= 15000 && board.now - WiFi.begunAt < 15100);
  CHECK(printed("mode=ap "));
  WiFi.networkUp = true;  // coming back later changes nothing until a restart
  run(60000);
  CHECK(WiFi.reconnects == 0);
  CHECK(WiFi.currentMode == WIFI_AP);
  CHECK(stopped());
}

static void joinedNetworkRunsAsClient() {
  save("Spare Phone 2");
  boot(true, 14900);  // just inside the 15 s limit
  CHECK(WiFi.currentMode == WIFI_STA);
  CHECK(!called("softAP"));
  CHECK(WiFi.ssid == "Spare Phone 2" && WiFi.pass == PASSWORD);
  CHECK(WiFi.hostname == "harveyrobot" && MDNS.name == "harveyrobot");
  CHECK(order("hostname") >= 0 && order("hostname") < order("mode sta"));
  CHECK(order("persistent off") >= 0 && order("persistent off") < order("mode sta"));
  CHECK(!WiFi.sleep);
  CHECK(stopped());
  CHECK(printed("mode=client ip=192.168.1.23 joined=yes rssi=-51 uptime="));
  int ledOff = 0;  // solid means never off across a whole blink period
  for (int i = 0; i < 1300; i++) {
    run(1);
    if (board.level[LED_GREEN] == LOW) ledOff++;
  }
  CHECK(ledOff == 0);
  CHECK(!printed(PASSWORD));
}

static void statusPrintsEveryTenSeconds() {
  save("Spare Phone 2");
  boot(true);
  run(30000);
  CHECK(count("mode=client ") == 4);  // at boot, then at 10, 20 and 30 s
  CHECK(!printed(PASSWORD));
}

static void dropKeepsRetryingAndNeverRestartsTheMotors() {
  save("Spare Phone 2");
  boot(true);
  cmd('F');
  WiFi.networkUp = false;
  Serial.out.clear();
  run(WATCHDOG_MS + 1);
  CHECK(stopped());
  int ledOn = 0, ledOff = 0;
  for (int i = 0; i < 35000; i++) {
    run(1);
    (board.level[LED_GREEN] == HIGH ? ledOn : ledOff)++;
  }
  CHECK(WiFi.reconnects == 3);
  CHECK(ledOn > 10000 && ledOff > 10000);  // blinking, not solid
  CHECK(WiFi.currentMode == WIFI_STA);
  CHECK(!called("softAP"));
  CHECK(printed("mode=client ip=0.0.0.0 joined=no rssi=0 uptime="));
  WiFi.networkUp = true;
  run(20000);
  CHECK(stopped());
  CHECK(board.level[LED_GREEN] == HIGH);
  CHECK(WiFi.reconnects == 3);
  cmd('F');  // only a fresh command drives again
  CHECK(isMoving);
}

static void setNetworkSavesAndRestartsWithoutEchoingThePassword() {
  savedSettings.clear();
  boot();
  cmd('F');
  Serial.out.clear();
  // Typed in pieces, as a serial port delivers it, with CR LF line ends.
  type("set netw");
  CHECK(Serial.out.empty());
  CHECK(isMoving);  // an unfinished line holds nothing up
  type("ork Spare Phone 2\r");
  type("\n");  // the second half of CR LF must not cancel the prompt
  CHECK(printed("Send the password as the next line"));
  CHECK(savedSettings.empty());
  type(std::string(PASSWORD) + "\r\n");
  CHECK(savedSettings["ssid"] == "Spare Phone 2");
  CHECK(savedSettings["pass"] == PASSWORD);
  CHECK(ESP.restarts == 1);
  CHECK(ESP.dutyAtRestart == 0);
  CHECK(!printed(PASSWORD));
  boot(true);
  CHECK(WiFi.ssid == "Spare Phone 2" && WiFi.pass == PASSWORD);
  CHECK(!printed(PASSWORD));
}

static void refusedPasswordsSaveNothing() {
  savedSettings.clear();
  boot();
  type("set network Spare Phone 2\n");
  type("short77\n");
  CHECK(printed("8 to 63"));
  CHECK(!printed("short77"));
  type("set network Spare Phone 2\n");
  type(std::string(64, 'z') + "\n");  // 64 characters is only valid as a hex key
  type("set network Spare Phone 2\n");
  type("\n");
  CHECK(printed("Cancelled"));
  type("set network Spare Phone 2\n");
  type(std::string(200, 'p') + "\n");
  CHECK(printed("line too long"));
  CHECK(savedSettings.empty());
  CHECK(ESP.restarts == 0);
  // The prompt is gone, so a password sent now is an unknown command, not repeated back.
  Serial.out.clear();
  type(std::string(PASSWORD) + "\n");
  CHECK(printed("Unknown command"));
  CHECK(!printed(PASSWORD));
  CHECK(savedSettings.empty());
  type("set network Spare Phone 2\n");
  type(std::string(64, 'a') + "\n");
  CHECK(savedSettings["pass"] == std::string(64, 'a'));
}

static void networkNameLength() {
  savedSettings.clear();
  boot();
  type("set network " + std::string(33, 'n') + "\n");
  CHECK(printed("1 to 32"));
  type(std::string(PASSWORD) + "\n");
  CHECK(savedSettings.empty());
}

static void robotNameIsCheckedSavedAndUsed() {
  save("Spare Phone 2");
  boot(true);
  for (const char* bad : {"my robot", "-harvey", "harvey-", "", "abcdefghijklmnopqrstuvwxyz123456"}) {
    Serial.out.clear();
    type(std::string("set robot name ") + bad + "\n");
    CHECK(printed("Error: use 1 to 31"));
  }
  CHECK(savedSettings.count("name") == 0 && ESP.restarts == 0);
  type("set robot name harvey-2\n");
  CHECK(savedSettings["name"] == "harvey-2");
  CHECK(ESP.restarts == 1);
  boot(true);
  CHECK(WiFi.hostname == "harvey-2" && MDNS.name == "harvey-2");
}

static void showAndForget() {
  save("Spare Phone 2");
  savedSettings["name"] = "harvey-2";
  boot(true);
  Serial.out.clear();
  type("show settings\n");
  CHECK(printed("network: Spare Phone 2\r\npassword: saved\r\nrobot name: harvey-2\r\n"));
  CHECK(!printed(PASSWORD));
  CHECK(ESP.restarts == 0);
  cmd('F');
  type("forget network\n");
  CHECK(savedSettings.count("ssid") == 0 && savedSettings.count("pass") == 0);
  CHECK(savedSettings["name"] == "harvey-2");
  CHECK(ESP.restarts == 1);
  CHECK(ESP.dutyAtRestart == 0);
  boot(true);
  CHECK(!called("begin"));
  CHECK(WiFi.currentMode == WIFI_AP);
  Serial.out.clear();
  type("show settings\n");
  CHECK(printed("network: (none)\r\npassword: (none)\r\n"));
}

static void healthLeavesDrivingUntouched() {
  save("Spare Phone 2");
  boot(true);
  cmd('F');
  run(50);  // inside the start boost
  unsigned long cmdAt = lastCmdTime;
  SimBoard before = board;
  server.request("/health");
  CHECK(server.code == 200 && server.type == "text/plain");
  CHECK(server.body.find("mode=client ip=192.168.1.23 joined=yes rssi=-51 uptime=") == 0);
  CHECK(server.body.find('\n') == std::string::npos);
  CHECK(lastCmdTime == cmdAt);
  CHECK(isMoving && boost.boosting && !watchdogTripped);
  CHECK(std::memcmp(before.level, board.level, sizeof board.level) == 0);
  CHECK(std::memcmp(before.duty, board.duty, sizeof board.duty) == 0);
  // Polling /health does not feed the watchdog: it stops on the command's schedule.
  run(WATCHDOG_MS - 50);
  server.request("/health");
  CHECK(isMoving);
  run(1);
  CHECK(stopped() && watchdogTripped);
  server.request("/health");
  CHECK(stopped() && watchdogTripped);
}

static void healthFitsAtItsLongest() {
  save("Spare Phone 2");
  boot(true);
  WiFi.staIP = "255.255.255.255";
  WiFi.rssi = -127;
  board.now = 0xFFFFFFFFul;
  server.request("/health");
  CHECK(server.body == "mode=client ip=255.255.255.255 joined=yes rssi=-127 uptime=4294967s");
  CHECK(server.body.size() < 128);
  savedSettings.clear();
  boot();
  server.request("/health");
  CHECK(server.body.find("mode=ap ip=192.168.4.1 joined=no stations=1 uptime=") == 0);
}

int main() {
  nothingSavedStartsTheHotspotAtOnce();
  joinThatTimesOutFallsBackToTheHotspot();
  joinedNetworkRunsAsClient();
  statusPrintsEveryTenSeconds();
  dropKeepsRetryingAndNeverRestartsTheMotors();
  setNetworkSavesAndRestartsWithoutEchoingThePassword();
  refusedPasswordsSaveNothing();
  networkNameLength();
  robotNameIsCheckedSavedAndUsed();
  showAndForget();
  healthLeavesDrivingUntouched();
  healthFitsAtItsLongest();
  std::cout << (failures ? "FAILED: " : "all passed, failures: ") << failures << "\n";
  return failures ? 1 : 0;
}
