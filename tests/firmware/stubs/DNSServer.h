// Stand-in for the core's DNSServer: records what it was told to answer.
#pragma once
#include "WiFi.h"

struct DNSServer {
  bool started = false;
  int port = 0;
  std::string domain;  // "*" answers every name
  std::string answer;  // the address every name resolves to
  int polls = 0;
  bool start(int p, const String& d, const IPAddress& ip) {
    started = true; port = p; domain = d.c_str(); answer = ip.text;
    return true;
  }
  void processNextRequest() { polls++; }
};
