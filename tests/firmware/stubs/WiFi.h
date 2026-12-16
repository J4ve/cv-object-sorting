// Stand-in for the ESP32 Wi-Fi driver: one saved network that can be joined
// after a delay and can go away, plus the robot's own hotspot.
#pragma once
#include <vector>
#include "Arduino.h"

enum wifi_mode_t { WIFI_OFF, WIFI_STA, WIFI_AP };
enum wl_status_t { WL_DISCONNECTED, WL_CONNECTED };

struct IPAddress {
  std::string text;
  String toString() const { return String(text.c_str()); }
  operator String() const { return toString(); }  // as Serial prints it
};

struct WiFiStub {
  // What the simulated network does.
  bool networkUp = false;
  unsigned long joinDelay = 0;  // from begin() until joined
  int rssi = -51;
  int stations = 1;
  std::string staIP = "192.168.1.23";
  std::string apIP = "192.168.4.1";

  // What the sketch asked for, in order.
  std::vector<std::string> calls;
  std::string hostname, ssid, pass, apSsid, apPass;
  wifi_mode_t currentMode = WIFI_OFF;
  bool sleep = true;
  int reconnects = 0;
  unsigned long begunAt = 0;

  void persistent(bool on) { calls.push_back(on ? "persistent on" : "persistent off"); }
  bool setHostname(const char* n) { hostname = n; calls.push_back("hostname"); return true; }
  bool mode(wifi_mode_t m) {
    currentMode = m;
    calls.push_back(m == WIFI_STA ? "mode sta" : "mode ap");
    return true;
  }
  bool setSleep(bool on) { sleep = on; return true; }
  void begin(const char* s, const char* p) {
    ssid = s;
    pass = p;
    begunAt = board.now;
    calls.push_back("begin");
  }
  wl_status_t status() {
    bool joined = currentMode == WIFI_STA && networkUp && board.now - begunAt >= joinDelay;
    return joined ? WL_CONNECTED : WL_DISCONNECTED;
  }
  bool reconnect() { reconnects++; return true; }
  IPAddress localIP() { return {status() == WL_CONNECTED ? staIP : "0.0.0.0"}; }
  int RSSI() { return rssi; }
  void softAP(const char* s, const char* p) { apSsid = s; apPass = p; calls.push_back("softAP"); }
  IPAddress softAPIP() { return {apIP}; }
  int softAPgetStationNum() { return stations; }
};
inline WiFiStub WiFi;
