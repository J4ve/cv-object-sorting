// Stand-in for the board's saved settings: a map that outlives a simulated restart.
#pragma once
#include <map>
#include "Arduino.h"

inline std::map<std::string, std::string> savedSettings;

class Preferences {
 public:
  bool begin(const char*, bool) { return true; }
  bool isKey(const char* k) { return savedSettings.count(k) > 0; }
  String getString(const char* k) { return String(savedSettings[k].c_str()); }
  size_t putString(const char* k, const char* v) { savedSettings[k] = v; return savedSettings[k].size(); }
  size_t putString(const char* k, const String& v) { return putString(k, v.c_str()); }
  bool remove(const char* k) { return savedSettings.erase(k) > 0; }
};
