#pragma once
#include "Arduino.h"

struct WiFiStub {
  void softAP(const char*, const char*) {}
  const char* softAPIP() { return "192.168.4.1"; }
  int softAPgetStationNum() { return 1; }
};
inline WiFiStub WiFi;
