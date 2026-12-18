#pragma once
#include <functional>
#include <map>
#include "Arduino.h"

enum HTTPMethod { HTTP_ANY, HTTP_GET, HTTP_POST };

// Runs the sketch's registered handlers directly, standing in for HTTP.
class WebServer {
 public:
  int code = 0;           // of the last response
  std::string type, body;
  std::map<std::string, std::string> headers;  // of the last response

  WebServer(int) {}
  void on(const char* path, std::function<void()> fn) { on(path, HTTP_ANY, fn); }
  void on(const char* path, HTTPMethod m, std::function<void()> fn) { routes[{path, m}] = fn; }
  void onNotFound(std::function<void()> fn) { notFound = fn; }
  void begin() {}
  void handleClient() {}
  bool hasArg(const char* k) { return args.count(k) > 0; }
  String arg(const char* k) { return String(args[k].c_str()); }
  void sendHeader(const char* k, const String& v) { pending[k] = v.c_str(); }
  void send(int c, const char* t, const char* b) {
    code = c; type = t; body = b; headers = pending; pending.clear();
  }
  void send(int c, const char* t, const String& b) { send(c, t, b.c_str()); }

  // Like the real server, a path registered for one method is not found for another.
  void request(const std::string& path, std::map<std::string, std::string> a = {},
               HTTPMethod method = HTTP_GET) {
    args = a;
    auto it = routes.find({path, method});
    if (it == routes.end()) it = routes.find({path, HTTP_ANY});
    if (it != routes.end()) it->second(); else notFound();
  }
 private:
  std::map<std::pair<std::string, HTTPMethod>, std::function<void()>> routes;
  std::function<void()> notFound;
  std::map<std::string, std::string> args, pending;
};
