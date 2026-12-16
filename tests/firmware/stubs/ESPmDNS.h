#pragma once
#include "Arduino.h"

struct MdnsStub {
  std::string name;  // empty until started
  bool begin(const char* n) { name = n; return true; }
};
inline MdnsStub MDNS;
