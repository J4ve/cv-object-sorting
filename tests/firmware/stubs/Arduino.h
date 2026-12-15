// Minimal host stand-ins for the Arduino core, enough to compile HarveyRobot.ino
// unchanged and watch what it writes to each pin.
#pragma once
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <string>

#define PROGMEM
#define HIGH 1
#define LOW 0
#define OUTPUT 1
#define constrain(x, lo, hi) ((x) < (lo) ? (lo) : ((x) > (hi) ? (hi) : (x)))

struct SimBoard {
  unsigned long now = 0;
  int level[64] = {};  // last digitalWrite per pin
  int duty[64] = {};   // last analogWrite per pin
};
inline SimBoard board;

inline unsigned long millis() { return board.now; }
inline void delay(unsigned long ms) { board.now += ms; }
inline void pinMode(int, int) {}
inline void digitalWrite(int pin, int v) { board.level[pin] = v; }
inline void analogWrite(int pin, int v) { board.duty[pin] = v; }

class String {
 public:
  String() {}
  String(const char* s) : s_(s) {}
  char charAt(unsigned i) const { return i < s_.size() ? s_[i] : 0; }
  int toInt() const { return atoi(s_.c_str()); }
 private:
  std::string s_;
};

struct SerialStub {
  void begin(long) {}
  template <class T> void print(const T&) {}
  template <class T> void println(const T&) {}
};
inline SerialStub Serial;
