// Copy this file to secrets.h (same folder) and put the password of the robot's
// own hotspot in it. secrets.h is git-ignored and must never be committed.
// WPA2 needs at least 8 characters.
const char* AP_PASS = "change-me-8-chars-min";

// Optional: another name for the robot's own hotspot (default HarveyRobot).
// #define AP_SSID "HarveyRobot"

// The network the robot joins is not set here. Save it on the board over USB
// serial (115200 baud), so changing networks needs no new upload:
//   set network <name>        then the password alone on the next line
//   set robot name <name>     the robot answers at <name>.local
//   forget network
//   show settings
// That network must be 2.4 GHz WPA2-Personal with no sign-in page and must let
// its devices reach each other. Board: ESP32 Dev Module (esp32:esp32:esp32).
// README.md has the full list.
