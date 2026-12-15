#pragma once
#include <functional>
#include <map>
#include "Arduino.h"

// Runs the sketch's registered handlers directly, standing in for HTTP.
class WebServer {
 public:
  WebServer(int) {}
  void on(const char* path, std::function<void()> fn) { routes[path] = fn; }
  void begin() {}
  void handleClient() {}
  bool hasArg(const char* k) { return args.count(k) > 0; }
  String arg(const char* k) { return String(args[k].c_str()); }
  void send(int, const char*, const char*) {}

  void request(const std::string& path, std::map<std::string, std::string> a = {}) {
    args = a;
    routes.at(path)();
  }
 private:
  std::map<std::string, std::function<void()>> routes;
  std::map<std::string, std::string> args;
};
