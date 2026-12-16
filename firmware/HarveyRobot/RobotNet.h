// USB serial line reading and the rules for saved settings. Pure logic with no
// Arduino calls.
#pragma once
#include <ctype.h>
#include <string.h>

const unsigned long JOIN_TIMEOUT_MS = 15000;
const unsigned long RETRY_MS        = 10000;  // between rejoin attempts after a drop
const unsigned long STATUS_MS       = 10000;  // between USB status lines
const size_t STATUS_LINE_MAX        = 128;    // including the ending zero

struct LineReader {
  enum Result { NONE, LINE, TOO_LONG };
  char buf[96];
  size_t len = 0;
  bool overflow = false;
  bool afterCR = false;

  // Takes one byte, so reading never waits for the rest of a line. A line ends at
  // CR, LF or CR LF. The CR LF pair must not count as a second, empty line,
  // because an empty line cancels a password prompt.
  Result feed(char c) {
    bool secondHalf = afterCR && c == '\n';
    afterCR = c == '\r';
    if (secondHalf) return NONE;
    if (c == '\r' || c == '\n') {
      buf[len] = 0;
      len = 0;
      if (!overflow) return LINE;
      overflow = false;
      return TOO_LONG;
    }
    if (len < sizeof(buf) - 1) buf[len++] = c;
    else overflow = true;
    return NONE;
  }
};

inline bool validNetworkName(const char* s) {
  size_t n = strlen(s);
  return n >= 1 && n <= 32;
}

// WPA2: an 8 to 63 character passphrase, or a 64 digit hex key.
inline bool validPassword(const char* s) {
  size_t n = strlen(s);
  if (n >= 8 && n <= 63) return true;
  if (n != 64) return false;
  for (size_t i = 0; i < n; i++)
    if (!isxdigit((unsigned char)s[i])) return false;
  return true;
}

// The name is also the hostname and <name>.local: letters, digits and inner
// hyphens, at most 31 characters (the ESP32 core cuts anything longer).
inline bool validRobotName(const char* s) {
  size_t n = strlen(s);
  if (n < 1 || n > 31 || s[0] == '-' || s[n - 1] == '-') return false;
  for (size_t i = 0; i < n; i++)
    if (!isalnum((unsigned char)s[i]) && s[i] != '-') return false;
  return true;
}
