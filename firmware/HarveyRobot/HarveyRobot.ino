#include <WiFi.h>
#include <WebServer.h>
#include "StartBoost.h"

// Wi-Fi Hotspot Credentials
const char* AP_SSID = "HarveyRobot";
#include "secrets.h"  // defines AP_PASS; copy secrets.example.h to secrets.h

// Confirmed Left & Right L298N Pins
const int LEFT_EN   = 13;  // White  - ENB
const int LEFT_IN1  = 26;  // Blue   - IN3
const int LEFT_IN2  = 27;  // Purple - IN4

const int RIGHT_EN  = 32;  // Orange - ENA
const int RIGHT_IN1 = 33;  // Yellow - IN1
const int RIGHT_IN2 = 25;  // Green  - IN2

// Status LED Pins (Right Side of ESP32)
const int LED_GREEN  = 18; // Ready / Wi-Fi connected
const int LED_YELLOW = 19; // Driving
const int LED_RED    = 21; // Stopped / Watchdog alert
const int LED_BLUE   = 22; // Toggleable Mode / Sorting indicator

WebServer server(80);
unsigned long lastCmdTime = 0;
const unsigned long WATCHDOG_MS = 600;

bool isMoving = false;
StartBoost boost;
bool watchdogTripped = false;
bool blueLedOn = false;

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
  button { height: 64px; font-size: 18px; font-weight: bold; border: none; border-radius: 10px; background: #3a3a3a; color: #fff; cursor: pointer; touch-action: none; }
  button:active { background: #1e88e5; }
  .stop { background: #c62828; }
  .blue-btn { width: 80%; height: 46px; font-size: 15px; margin-top: 6px; background: #263238; border: 2px solid #1e88e5; }
  .blue-btn.on { background: #1565c0; }
  input[type=range] { width: 80%; }
  .hint { font-size: 12px; color: #aaa; margin-top: 12px; line-height: 1.5; }
</style>
</head>
<body>
<div class="box">
  <h2>Harvey Robot Wi-Fi Control</h2>
  <div id="gpStatus" class="status">Plug in USB gamepad &amp; press any button to wake it.</div>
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
  <div class="hint">
    Gamepad: Left stick or D-pad to drive | Button 1 toggles Blue LED.<br>
    Keyboard: W/A/S/D or Arrows | Space = Stop | T = Blue LED.
  </div>
</div>
<script>
let btn = 'S', keyDir = 'S', lastDir = 'S', lastSent = 0, busy = false;
let prevGpBlue = false;
const keys = { ArrowUp:'F', KeyW:'F', ArrowDown:'B', KeyS:'B', ArrowLeft:'L', KeyA:'L', ArrowRight:'R', KeyD:'R' };

window.addEventListener('keydown', e => {
  if (keys[e.code]) { keyDir = keys[e.code]; e.preventDefault(); }
  else if (e.code === 'Space') { btn = 'S'; keyDir = 'S'; sendCmd('S', true); e.preventDefault(); }
  else if (e.code === 'KeyT' && !e.repeat) { toggleBlue(); }
});
window.addEventListener('keyup', e => { if (keys[e.code] === keyDir) keyDir = 'S'; });
window.addEventListener('blur', () => { btn = 'S'; keyDir = 'S'; sendCmd('S', true); });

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

function sendCmd(dir, force) {
  const now = Date.now();
  if (!force && busy && dir === lastDir) return;
  if (!force && dir === lastDir && (dir === 'S' || now - lastSent < 180)) return;
  lastDir = dir; lastSent = now; busy = true;
  document.getElementById('cmdOut').textContent = ({F:'FORWARD',B:'BACKWARD',L:'LEFT',R:'RIGHT',S:'STOP'})[dir];
  fetch('/cmd?d=' + dir + '&s=' + document.getElementById('spd').value)
    .catch(() => {})
    .finally(() => { busy = false; });
}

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

void ledStartupSweep() {
  const int leds[4] = { LED_GREEN, LED_YELLOW, LED_RED, LED_BLUE };
  for (int i = 0; i < 4; i++) {
    digitalWrite(leds[i], HIGH);
    delay(220);
    digitalWrite(leds[i], LOW);
  }
  for (int i = 0; i < 4; i++) digitalWrite(leds[i], HIGH);
  delay(350);
  for (int i = 0; i < 4; i++) digitalWrite(leds[i], LOW);
}

void updateStatusLEDs() {
  unsigned long now = millis();

  // Green: solid ON when a client is connected to HarveyRobot, slow blink while waiting
  if (WiFi.softAPgetStationNum() > 0) {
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

void setup() {
  Serial.begin(115200);

  pinMode(LEFT_EN, OUTPUT);  pinMode(LEFT_IN1, OUTPUT);  pinMode(LEFT_IN2, OUTPUT);
  pinMode(RIGHT_EN, OUTPUT); pinMode(RIGHT_IN1, OUTPUT); pinMode(RIGHT_IN2, OUTPUT);
  stopMotors();

  pinMode(LED_GREEN, OUTPUT);
  pinMode(LED_YELLOW, OUTPUT);
  pinMode(LED_RED, OUTPUT);
  pinMode(LED_BLUE, OUTPUT);

  ledStartupSweep();

  WiFi.softAP(AP_SSID, AP_PASS);
  Serial.print("Hotspot ready! Connect to HarveyRobot and open: http://");
  Serial.println(WiFi.softAPIP());

  server.on("/", []() {
    server.send(200, "text/html", INDEX_HTML);
  });

  server.on("/cmd", []() {
    String d = server.hasArg("d") ? server.arg("d") : "S";
    int spd = server.hasArg("s") ? server.arg("s").toInt() : 220;
    lastCmdTime = millis();
    driveRobot(d.charAt(0), spd);
    server.send(200, "text/plain", "OK");
  });

  server.on("/blue", []() {
    blueLedOn = !blueLedOn;
    digitalWrite(LED_BLUE, blueLedOn ? HIGH : LOW);
    server.send(200, "text/plain", blueLedOn ? "ON" : "OFF");
  });

  server.begin();
}

void loop() {
  server.handleClient();

  if (isMoving && (millis() - lastCmdTime > WATCHDOG_MS)) {
    stopMotors();
    watchdogTripped = true;
  }

  if (isMoving && boost.tick(millis())) {
    analogWrite(LEFT_EN, boost.speed);
    analogWrite(RIGHT_EN, boost.speed);
  }

  updateStatusLEDs();
}