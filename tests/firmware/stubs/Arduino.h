// Minimal host stand-ins for the Arduino core, enough to compile HarveyRobot.ino
// unchanged and watch what it writes to each pin and to USB serial.
#pragma once
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <deque>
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
  int toneHz[64] = {}; // frequency now playing per pin, 0 when none
};
inline SimBoard board;

inline unsigned long millis() { return board.now; }
inline void delay(unsigned long ms) { board.now += ms; }
inline void pinMode(int, int) {}
inline void digitalWrite(int pin, int v) { board.level[pin] = v; }
inline void analogWrite(int pin, int v) { board.duty[pin] = v; }
inline void tone(int pin, unsigned int hz) { board.toneHz[pin] = hz; }
inline void noTone(int pin) { board.toneHz[pin] = 0; }

class String {
 public:
  String() {}
  String(const char* s) : s_(s) {}
  char charAt(unsigned i) const { return i < s_.size() ? s_[i] : 0; }
  int toInt() const { return atoi(s_.c_str()); }
  unsigned length() const { return s_.size(); }
  const char* c_str() const { return s_.c_str(); }
  String operator+(const String& o) const { return String((s_ + o.s_).c_str()); }
  String operator+(const char* o) const { return String((s_ + o).c_str()); }
 private:
  std::string s_;
};

struct SerialStub {
  std::deque<char> in;  // bytes typed on the computer, not yet read by the sketch
  std::string out;      // everything the sketch printed
  void begin(long) {}
  int available() { return in.size(); }
  int read() {
    if (in.empty()) return -1;
    char c = in.front();
    in.pop_front();
    return (unsigned char)c;
  }
  void flush() {}
  void print(const char* s) { out += s; }
  void print(const String& s) { out += s.c_str(); }
  template <class T> void println(const T& v) { print(v); out += "\r\n"; }
};
inline SerialStub Serial;

struct EspStub {
  int restarts = 0;
  int dutyAtRestart = 0;  // summed PWM of every pin when restart() was called
  void restart() {
    restarts++;
    dutyAtRestart = 0;
    for (int d : board.duty) dutyAtRestart += d;
  }
};
inline EspStub ESP;
