#include <WiFi.h>
#include <WebServer.h>
#include <Preferences.h>
#include <ESPmDNS.h>
#include <DNSServer.h>
#include "StartBoost.h"
#include "RobotNet.h"

#include "secrets.h"  // defines AP_PASS; copy secrets.example.h to secrets.h

// Name of the robot's own hotspot. secrets.h may define another.
#ifndef AP_SSID
#define AP_SSID "HarveyRobot"
#endif

// Confirmed Left & Right L298N Pins
const int LEFT_EN   = 13;  // White  - ENB
const int LEFT_IN1  = 26;  // Blue   - IN3
const int LEFT_IN2  = 27;  // Purple - IN4

const int RIGHT_EN  = 32;  // Orange - ENA
const int RIGHT_IN1 = 33;  // Yellow - IN1
const int RIGHT_IN2 = 25;  // Maroon - IN2

// Status LED Pins (Right Side of ESP32)
const int LED_GREEN  = 18; // Ready / Wi-Fi connected
const int LED_YELLOW = 19; // Driving
const int LED_RED    = 21; // Stopped / Watchdog alert
const int LED_BLUE   = 22; // Toggleable Mode / Sorting indicator

// 2-pin buzzer on D23, through a 220 ohm resistor (see the wiring guide).
const int BUZZER_PIN = 23;

WebServer server(80);
unsigned long lastCmdTime = 0;
const unsigned long WATCHDOG_MS = 600;

// A press on the drive page (/cmd with manual=1) takes over from any other sender, such
// as the laptop's loop, while it is held: the page repeats a held press every 180 ms and
// sends a stop on release, and every other /cmd is answered OK but ignored until
// MANUAL_HOLD_MS after the page's last command. Ignored requests do not feed the
// watchdog, so a page that goes quiet mid-press is still stopped after WATCHDOG_MS.
const unsigned long MANUAL_HOLD_MS = 1000;
bool manualSeen = false;          // false until the first press, so a fresh boot holds nothing
unsigned long lastManualMs = 0;

bool isMoving = false;
StartBoost boost;
bool watchdogTripped = false;
bool blueLedOn = false;

// A beep is a tone for passive buzzers, then a steady HIGH for active ones, so one
// button works with either kind. Stepped by updateBuzzer() so the loop never blocks.
const unsigned int  BEEP_TONE_HZ = 2200;
const unsigned long BEEP_TONE_MS = 180;
const unsigned long BEEP_GAP_MS  = 70;
const unsigned long BEEP_HIGH_MS = 180;
int buzzerStage = 0;  // 0 idle, 1 tone, 2 gap, 3 steady HIGH
unsigned long buzzerTimer = 0;

// Saved on the board over USB serial or the hotspot's /wifi page, never in source.
Preferences prefs;
String netName;                  // empty: no saved network
String netPass;
String robotName;
bool clientMode = false;         // joined a saved network at boot
LineReader serialLine;
String pendingName;              // set network is waiting for its password
unsigned long lastRetryMs = 0;
unsigned long lastStatusMs = 0;
DNSServer dns;                   // hotspot only: every name points at the robot
unsigned long restartAtMs = 0;   // a setup page save restarts after its reply is sent; 0 means none

// Served only on the robot's own hotspot. POST, so the password is never in a URL.
const char SETUP_HTML[] PROGMEM = R"rawliteral(<!DOCTYPE html><html><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>HarveyRobot Wi-Fi</title>
<style>body{font-family:Arial,sans-serif;background:#111;color:#eee;margin:20px}
.box{max-width:420px;margin:auto;padding:16px;background:#1e1e1e;border-radius:12px}
input,button{width:100%;box-sizing:border-box;font-size:18px;margin:6px 0;padding:10px;border-radius:8px;border:none}
button{background:#1e88e5;color:#fff;font-weight:bold}</style></head><body><div class="box">
<h2>Robot Wi-Fi</h2><p>The robot joins this network after it restarts.</p>
<form method="POST" action="/wifi"><label>Network name<input name="ssid" maxlength="32" autocapitalize="none" autocorrect="off" spellcheck="false" required></label>
<label>Password<input name="pass" type="password" minlength="8" maxlength="64" required></label>
<button>Save and restart</button></form><p><a href="/" style="color:#90caf9">Drive page</a></p></div></body></html>)rawliteral";

const char INDEX_HTML[] PROGMEM = R"rawliteral(
<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Harvey Robot Controller</title>
<style>
  body { font-family: Arial, sans-serif; text-align: center; background: #111; color: #eee; margin: 20px; }
  .box { max-width: 420px; margin: auto; padding: 16px; background: #1e1e1e; border-radius: 12px; }
  .status { padding: 10px; border-radius: 8px; background: #2a2a2a; margin: 12px 0; font-size: 14px; }
  .grid { display: grid; grid-template-columns: repeat(3, 84px); gap: 10px; justify-content: center; margin: 16px 0; }
  button { height: 64px; font-size: 18px; font-weight: bold; border: none; border-radius: 10px; background: #3a3a3a; color: #fff; cursor: pointer; touch-action: none; -webkit-user-select: none; user-select: none; -webkit-touch-callout: none; }
  button:active { background: #1e88e5; }
  .stop { background: #c62828; }
  .blue-btn, .beep-btn { width: 82%; height: 46px; font-size: 15px; margin-top: 8px; }
  .blue-btn { background: #263238; border: 2px solid #1e88e5; }
  .blue-btn.on { background: #1565c0; }
  .beep-btn { background: #3e2723; border: 2px solid #ff9800; }
  .beep-btn.active { background: #ef6c00; }
  input[type=range] { width: 80%; }
  .hint { font-size: 12px; color: #aaa; margin-top: 12px; line-height: 1.5; }
</style>
</head>
<body>
<div class="box">
  <h2>Harvey Robot Wi-Fi Control</h2>
  <div id="gpStatus" class="status">Plug in USB gamepad &amp; press any button to wake it.</div>
  <div>Robot: <b id="ready">waiting...</b></div>
  <div>Command: <b id="cmdOut">STOP</b> | Speed: <b id="spdOut">220</b></div>
  <input id="spd" type="range" min="150" max="255" value="220" oninput="spdOut.textContent=this.value">
  <div class="grid">
    <div></div><button onpointerdown="btn='F'" onpointerup="btn='S'" onpointerleave="btn='S'">FWD</button><div></div>
    <button onpointerdown="btn='L'" onpointerup="btn='S'" onpointerleave="btn='S'">LEFT</button>
    <button class="stop" onclick="btn='S';sendCmd('S',true)">STOP</button>
    <button onpointerdown="btn='R'" onpointerup="btn='S'" onpointerleave="btn='S'">RIGHT</button>
    <div></div><button onpointerdown="btn='B'" onpointerup="btn='S'" onpointerleave="btn='S'">REV</button><div></div>
  </div>
  <button id="blueBtn" class="blue-btn" onclick="toggleBlue()">BLUE LED (MODE): OFF</button>
  <button id="beepBtn" class="beep-btn" onclick="testBuzzer()">BUZZER TEST (HORN)</button>
  <div class="hint">
    Gamepad: Left stick or D-pad to drive | Button 1 = Blue LED | Button 2 = Buzzer.<br>
    Keyboard: W/A/S/D or Arrows | Space = Stop | T = Blue LED | H = Buzzer.
  </div>
</div>
<script>
let btn = 'S', keyDir = 'S', lastDir = 'S', lastSent = 0, busy = false;
let prevGpBlue = false, prevGpBeep = false;
const keys = { ArrowUp:'F', KeyW:'F', ArrowDown:'B', KeyS:'B', ArrowLeft:'L', KeyA:'L', ArrowRight:'R', KeyD:'R' };

window.addEventListener('keydown', e => {
  if (keys[e.code]) { keyDir = keys[e.code]; e.preventDefault(); }
  else if (e.code === 'Space') { btn = 'S'; keyDir = 'S'; sendCmd('S', true); e.preventDefault(); }
  else if (e.code === 'KeyT' && !e.repeat) { toggleBlue(); }
  else if (e.code === 'KeyH' && !e.repeat) { testBuzzer(); }
});
window.addEventListener('keyup', e => { if (keys[e.code] === keyDir) keyDir = 'S'; });
// Only a press is released: a stop from an idle page would pause the laptop's loop.
window.addEventListener('blur', () => { btn = 'S'; keyDir = 'S'; if (lastDir !== 'S') sendCmd('S', true); });

function toggleBlue() {
  fetch('/blue')
    .then(r => r.text())
    .then(state => {
      const el = document.getElementById('blueBtn');
      const isOn = state.trim() === 'ON';
      el.textContent = 'BLUE LED (MODE): ' + (isOn ? 'ON' : 'OFF');
      el.classList.toggle('on', isOn);
    })
    .catch(() => {});
}

function testBuzzer() {
  const el = document.getElementById('beepBtn');
  el.classList.add('active');
  fetch('/beep')
    .catch(() => {})
    .finally(() => { setTimeout(() => el.classList.remove('active'), 450); });
}

function sendCmd(dir, force) {
  const now = Date.now();
  if (!force && busy && dir === lastDir) return;
  if (!force && dir === lastDir && (dir === 'S' || now - lastSent < 180)) return;
  lastDir = dir; lastSent = now; busy = true;
  document.getElementById('cmdOut').textContent = ({F:'FORWARD',B:'BACKWARD',L:'LEFT',R:'RIGHT',S:'STOP'})[dir];
  // manual=1 makes the robot ignore the laptop's loop until 1 s after this page's last command.
  fetch('/cmd?d=' + dir + '&s=' + document.getElementById('spd').value + '&manual=1', { signal: AbortSignal.timeout(400) })
    .catch(() => {})
    .finally(() => { busy = false; });
}

function checkReady() {
  fetch('/health', { signal: AbortSignal.timeout(1500) })
    .then(r => { ready.textContent = r.ok ? 'Robot ready' : 'waiting...'; })
    .catch(() => { ready.textContent = 'waiting...'; });
}
checkReady(); setInterval(checkReady, 1000);

function readGamepad() {
  const statusEl = document.getElementById('gpStatus');
  if (!navigator.getGamepads) {
    statusEl.textContent = 'Gamepad API blocked on HTTP. Launch Chrome with the insecure-origin flag.';
    return 'S';
  }
  let pads;
  try { pads = navigator.getGamepads(); }
  catch (e) {
    statusEl.textContent = 'Gamepad blocked on HTTP. Launch Chrome with the insecure-origin flag.';
    return 'S';
  }
  const gp = Array.from(pads || []).find(p => p && p.connected);
  if (!gp) {
    statusEl.textContent = 'No gamepad active yet - plug in USB & press any button (1-4 or START).';
    prevGpBlue = false;
    prevGpBeep = false;
    return 'S';
  }

  const x = gp.axes[0] || 0;
  const y = gp.axes[1] || 0;
  const b = gp.buttons || [];
  statusEl.textContent = 'Connected: ' + gp.id.slice(0, 32) + ' | X:' + x.toFixed(1) + ' Y:' + y.toFixed(1);

  // Toggle Blue LED on Button 1 (index 0) press
  const bluePressed = !!(b[0] && b[0].pressed);
  if (bluePressed && !prevGpBlue) toggleBlue();
  prevGpBlue = bluePressed;

  // Sound the buzzer on Button 2 (index 1) press
  const beepPressed = !!(b[1] && b[1].pressed);
  if (beepPressed && !prevGpBeep) testBuzzer();
  prevGpBeep = beepPressed;

  if (y < -0.45 || (b[12] && b[12].pressed)) return 'F';
  if (y >  0.45 || (b[13] && b[13].pressed)) return 'B';
  if (x < -0.45 || (b[14] && b[14].pressed)) return 'L';
  if (x >  0.45 || (b[15] && b[15].pressed)) return 'R';
  return 'S';
}

function loop() {
  const gpDir = readGamepad();
  const dir = gpDir !== 'S' ? gpDir : (btn !== 'S' ? btn : keyDir);
  sendCmd(dir, false);
  requestAnimationFrame(loop);
}
requestAnimationFrame(loop);
</script>
</body>
</html>
)rawliteral";

void startBuzzerTest() {
  buzzerStage = 1;
  buzzerTimer = millis();
  tone(BUZZER_PIN, BEEP_TONE_HZ);
}

void updateBuzzer() {
  if (buzzerStage == 0) return;
  unsigned long elapsed = millis() - buzzerTimer;
  if (buzzerStage == 1 && elapsed >= BEEP_TONE_MS) {
    noTone(BUZZER_PIN);
    // noTone() leaves the pin to the LEDC peripheral; take it back as a plain output.
    pinMode(BUZZER_PIN, OUTPUT);
    digitalWrite(BUZZER_PIN, LOW);
    buzzerStage = 2;
    buzzerTimer = millis();
  } else if (buzzerStage == 2 && elapsed >= BEEP_GAP_MS) {
    digitalWrite(BUZZER_PIN, HIGH);
    buzzerStage = 3;
    buzzerTimer = millis();
  } else if (buzzerStage == 3 && elapsed >= BEEP_HIGH_MS) {
    digitalWrite(BUZZER_PIN, LOW);
    buzzerStage = 0;
  }
}

void ledStartupSweep() {
  const int leds[4] = { LED_GREEN, LED_YELLOW, LED_RED, LED_BLUE };
  for (int i = 0; i < 4; i++) {
    digitalWrite(leds[i], HIGH);
    delay(200);
    digitalWrite(leds[i], LOW);
  }
  for (int i = 0; i < 4; i++) digitalWrite(leds[i], HIGH);
  delay(300);
  for (int i = 0; i < 4; i++) digitalWrite(leds[i], LOW);
}

void updateStatusLEDs() {
  unsigned long now = millis();

  // Green: solid ON when joined to the saved network, or when a device is on the
  // robot's hotspot; slow blink while waiting
  bool linked = clientMode ? WiFi.status() == WL_CONNECTED
                           : WiFi.softAPgetStationNum() > 0;
  if (linked) {
    digitalWrite(LED_GREEN, HIGH);
  } else {
    digitalWrite(LED_GREEN, (now / 600) % 2 == 0 ? HIGH : LOW);
  }

  // Yellow: ON while driving
  digitalWrite(LED_YELLOW, isMoving ? HIGH : LOW);

  // Red: OFF while moving, fast blink if watchdog stopped motors, solid ON on normal stop
  if (isMoving) {
    digitalWrite(LED_RED, LOW);
  } else if (watchdogTripped) {
    digitalWrite(LED_RED, (now / 150) % 2 == 0 ? HIGH : LOW);
  } else {
    digitalWrite(LED_RED, HIGH);
  }

  // Blue: tracks manual/mode toggle state
  digitalWrite(LED_BLUE, blueLedOn ? HIGH : LOW);
}

void stopMotors() {
  digitalWrite(LEFT_IN1, LOW);
  digitalWrite(LEFT_IN2, LOW);
  digitalWrite(RIGHT_IN1, LOW);
  digitalWrite(RIGHT_IN2, LOW);
  analogWrite(LEFT_EN, 0);
  analogWrite(RIGHT_EN, 0);
  boost.reset();
  isMoving = false;
}

void driveRobot(char cmd, int spd) {
  spd = constrain(spd, 0, 255);
  watchdogTripped = false;
  int pwm = boost.command(cmd, spd, millis());

  if (cmd == 'F') {
    digitalWrite(LEFT_IN1, HIGH);  digitalWrite(LEFT_IN2, LOW);
    digitalWrite(RIGHT_IN1, HIGH); digitalWrite(RIGHT_IN2, LOW);
    analogWrite(LEFT_EN, pwm);     analogWrite(RIGHT_EN, pwm);
    isMoving = true;
  } else if (cmd == 'B') {
    digitalWrite(LEFT_IN1, LOW);   digitalWrite(LEFT_IN2, HIGH);
    digitalWrite(RIGHT_IN1, LOW);  digitalWrite(RIGHT_IN2, HIGH);
    analogWrite(LEFT_EN, pwm);     analogWrite(RIGHT_EN, pwm);
    isMoving = true;
  } else if (cmd == 'L') {
    digitalWrite(LEFT_IN1, LOW);   digitalWrite(LEFT_IN2, HIGH);
    digitalWrite(RIGHT_IN1, HIGH); digitalWrite(RIGHT_IN2, LOW);
    analogWrite(LEFT_EN, pwm);     analogWrite(RIGHT_EN, pwm);
    isMoving = true;
  } else if (cmd == 'R') {
    digitalWrite(LEFT_IN1, HIGH);  digitalWrite(LEFT_IN2, LOW);
    digitalWrite(RIGHT_IN1, LOW);  digitalWrite(RIGHT_IN2, HIGH);
    analogWrite(LEFT_EN, pwm);     analogWrite(RIGHT_EN, pwm);
    isMoving = true;
  } else {
    stopMotors();
  }
}

// The one status line, shared by USB serial and GET /health. Never the password.
void statusLine(char* out, size_t size) {
  unsigned long up = millis() / 1000;
  if (clientMode) {
    bool joined = WiFi.status() == WL_CONNECTED;
    snprintf(out, size, "mode=client ip=%s joined=%s rssi=%d uptime=%lus",
             WiFi.localIP().toString().c_str(), joined ? "yes" : "no",
             joined ? (int)WiFi.RSSI() : 0, up);
  } else {
    snprintf(out, size, "mode=ap ip=%s joined=no stations=%d uptime=%lus",
             WiFi.softAPIP().toString().c_str(), (int)WiFi.softAPgetStationNum(), up);
  }
}

void printStatus() {
  char line[STATUS_LINE_MAX];
  statusLine(line, sizeof(line));
  Serial.println(line);
  lastStatusMs = millis();
}

// Joins the saved network, or starts the robot's own hotspot when nothing is
// saved or the join takes too long. The choice holds until the next restart.
void startNetwork() {
  WiFi.persistent(false);  // Preferences holds the only saved copy, so forget means forget
  clientMode = netName.length() > 0;
  if (clientMode) {
    WiFi.setHostname(robotName.c_str());  // the core applies it only if set before mode()
    WiFi.mode(WIFI_STA);
    WiFi.setSleep(false);  // modem sleep delays incoming commands
    WiFi.begin(netName.c_str(), netPass.c_str());
    unsigned long start = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - start < JOIN_TIMEOUT_MS) {
      updateStatusLEDs();
      delay(20);
    }
    if (WiFi.status() == WL_CONNECTED) {
      lastRetryMs = millis();
      if (MDNS.begin(robotName.c_str())) {
        Serial.print("Joined. Open: http://");
        Serial.print(robotName);
        Serial.println(".local");
      } else {
        Serial.println("Joined, but the .local name did not start. Use the IP address.");
      }
      return;
    }
    clientMode = false;
    Serial.println("Saved network not joined.");
  }
  WiFi.mode(WIFI_AP);
  WiFi.softAP(AP_SSID, AP_PASS);
  dns.start(53, "*", WiFi.softAPIP());  // phones then open the setup page by themselves
  Serial.print("Hotspot ready! Connect to ");
  Serial.print(AP_SSID);
  Serial.print(" and open: http://");
  Serial.println(WiFi.softAPIP());
}

// Never switches to the hotspot: the laptop and camera stay on the saved network,
// so the robot has to come back to it. Motors stay stopped until a new /cmd.
void keepJoined() {
  if (!clientMode) return;
  if (WiFi.status() == WL_CONNECTED) {
    lastRetryMs = millis();
  } else if (millis() - lastRetryMs >= RETRY_MS) {
    // The core's own auto-reconnect gives up on some disconnect reasons.
    lastRetryMs = millis();
    WiFi.reconnect();
  }
}

void restartBoard() {
  stopMotors();
  Serial.println("Done. Restarting.");
  Serial.flush();
  ESP.restart();
}

void handleLine(const char* line) {
  if (pendingName.length() > 0) {
    // This whole line is the password. It is never printed.
    String name = pendingName;
    pendingName = "";
    if (line[0] == 0) {
      Serial.println("Cancelled. Nothing changed.");
    } else if (!validPassword(line)) {
      Serial.println("Error: the password needs 8 to 63 characters. Nothing changed.");
    } else if (prefs.putString("ssid", name) == 0 || prefs.putString("pass", line) == 0) {
      Serial.println("Error: could not save.");
    } else {
      restartBoard();
    }
  } else if (strncmp(line, "set network ", 12) == 0) {
    if (!validNetworkName(line + 12)) {
      Serial.println("Error: the network name needs 1 to 32 bytes.");
    } else {
      pendingName = line + 12;
      Serial.println("Send the password as the next line, or an empty line to cancel.");
    }
  } else if (strncmp(line, "set robot name ", 15) == 0) {
    if (!validRobotName(line + 15)) {
      Serial.println("Error: use 1 to 31 letters, digits or inner hyphens.");
    } else if (prefs.putString("name", line + 15) == 0) {
      Serial.println("Error: could not save.");
    } else {
      restartBoard();
    }
  } else if (strcmp(line, "forget network") == 0) {
    prefs.remove("ssid");
    prefs.remove("pass");
    restartBoard();
  } else if (strcmp(line, "show settings") == 0) {
    Serial.print("network: ");
    Serial.println(netName.length() > 0 ? netName.c_str() : "(none)");
    Serial.print("password: ");
    Serial.println(netPass.length() > 0 ? "saved" : "(none)");
    Serial.print("robot name: ");
    Serial.println(robotName);
  } else if (line[0] != 0) {
    // The line is not repeated back: it could be a password sent at the wrong moment.
    Serial.println("Unknown command. Use: set network <name>, set robot name <name>, forget network, show settings");
  }
}

void readSerial() {
  while (Serial.available() > 0) {
    LineReader::Result r = serialLine.feed((char)Serial.read());
    if (r == LineReader::LINE) {
      handleLine(serialLine.buf);
    } else if (r == LineReader::TOO_LONG) {
      pendingName = "";
      Serial.println("Error: line too long. Nothing changed.");
    }
  }
}

void loadSettings() {
  prefs.begin("harvey", false);
  netName = prefs.isKey("ssid") ? prefs.getString("ssid") : String("");
  netPass = prefs.isKey("pass") ? prefs.getString("pass") : String("");
  robotName = prefs.isKey("name") ? prefs.getString("name") : String("harveyrobot");
}

void setup() {
  Serial.begin(115200);

  pinMode(LEFT_EN, OUTPUT);  pinMode(LEFT_IN1, OUTPUT);  pinMode(LEFT_IN2, OUTPUT);
  pinMode(RIGHT_EN, OUTPUT); pinMode(RIGHT_IN1, OUTPUT); pinMode(RIGHT_IN2, OUTPUT);
  stopMotors();

  pinMode(LED_GREEN, OUTPUT);
  pinMode(LED_YELLOW, OUTPUT);
  pinMode(LED_RED, OUTPUT);
  pinMode(LED_BLUE, OUTPUT);

  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, LOW);

  ledStartupSweep();

  loadSettings();
  startNetwork();

  server.on("/", []() {
    server.send(200, "text/html", INDEX_HTML);
  });

  server.on("/cmd", []() {
    String d = server.hasArg("d") ? server.arg("d") : "S";
    int spd = server.hasArg("s") ? server.arg("s").toInt() : 220;
    bool manual = server.hasArg("manual") && server.arg("manual").charAt(0) == '1';
    if (manual) {
      manualSeen = true;
      lastManualMs = millis();
    } else if (manualSeen && millis() - lastManualMs < MANUAL_HOLD_MS) {
      // Same reply as an obeyed command, so the laptop's loop neither faults nor stops.
      server.send(200, "text/plain", "OK");
      return;
    }
    lastCmdTime = millis();
    driveRobot(d.charAt(0), spd);
    server.send(200, "text/plain", "OK");
  });

  server.on("/blue", []() {
    blueLedOn = !blueLedOn;
    digitalWrite(LED_BLUE, blueLedOn ? HIGH : LOW);
    server.send(200, "text/plain", blueLedOn ? "ON" : "OFF");
  });

  // Not a drive command: it leaves the watchdog and the motors alone.
  server.on("/beep", []() {
    startBuzzerTest();
    server.send(200, "text/plain", "OK");
  });

  // Only on the robot's own hotspot, where a device already knows its password.
  server.on("/wifi", HTTP_GET, []() {
    if (clientMode) { server.send(404, "text/plain; charset=utf-8", "Setup is on the HarveyRobot hotspot."); return; }
    server.send(200, "text/html; charset=utf-8", SETUP_HTML);
  });

  server.on("/wifi", HTTP_POST, []() {
    if (clientMode) { server.send(404, "text/plain; charset=utf-8", "Setup is on the HarveyRobot hotspot."); return; }
    // The page declares UTF-8, so the bytes saved match what the USB tool saves.
    String name = server.arg("ssid");
    String pass = server.arg("pass");
    // Same checks and keys as the USB set network command. Replies never hold the password.
    if (!validNetworkName(name.c_str()) || !validPassword(pass.c_str())) {
      server.send(400, "text/plain; charset=utf-8", "Name 1 to 32 bytes, password 8 to 63 characters. Nothing changed.");
    } else if (prefs.putString("ssid", name) == 0 || prefs.putString("pass", pass) == 0) {
      server.send(500, "text/plain; charset=utf-8", "Could not save. Nothing changed.");
    } else {
      server.send(200, "text/plain; charset=utf-8", String("Saved. The robot restarts and joins ") + name +
                  ". Move this phone to that network and open http://" + robotName + ".local");
      restartAtMs = millis() | 1;
    }
  });

  server.onNotFound([]() {
    if (clientMode) { server.send(404, "text/plain; charset=utf-8", "Not found"); return; }
    server.sendHeader("Location", String("http://") + WiFi.softAPIP().toString() + "/wifi");
    server.send(302, "text/plain; charset=utf-8", "");
  });

  server.on("/health", []() {
    char line[STATUS_LINE_MAX];
    statusLine(line, sizeof(line));
    server.send(200, "text/plain", line);
  });

  server.begin();
  printStatus();
}

void loop() {
  server.handleClient();
  if (!clientMode) dns.processNextRequest();
  if (restartAtMs && millis() - restartAtMs > 1000) {
    restartAtMs = 0;
    restartBoard();
  }

  if (isMoving && (millis() - lastCmdTime > WATCHDOG_MS)) {
    stopMotors();
    watchdogTripped = true;
  }

  if (isMoving && boost.tick(millis())) {
    analogWrite(LEFT_EN, boost.speed);
    analogWrite(RIGHT_EN, boost.speed);
  }

  readSerial();
  keepJoined();
  if (millis() - lastStatusMs >= STATUS_MS) printStatus();

  updateStatusLEDs();
  updateBuzzer();
}