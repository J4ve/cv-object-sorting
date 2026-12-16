# HarveyRobot firmware (prototype, ESP32)

Wi-Fi web controller for the robot's 4WD motor driver. It belongs to the robot work
planned for the Final project and is not part of the Midterm deliverable.

- `HarveyRobot.ino` serves the control page, `/cmd` with a 600 ms watchdog, `/blue` and `/health`.
- `StartBoost.h` drives full power for `BOOST_MS` when a motor starts from rest or changes
  direction, then the requested speed. The values are untested on the robot.
- `RobotNet.h` reads USB serial lines and checks the values to be saved.
- `secrets.h` is not committed. Copy `secrets.example.h` to `secrets.h` and set the password
  of the robot's own hotspot.

## Which network the robot uses

Joining a saved network is untested on the robot.

- With a saved network, the robot joins it and answers at `http://harveyrobot.local`
  (or `<robot name>.local`) and at its IP address.
- With nothing saved, or if joining takes more than 15 s, it starts its own `HarveyRobot`
  hotspot until the next restart.
- If the saved network drops after joining, the robot keeps retrying it and does not start the
  hotspot. The watchdog stops the motors, and only a new command moves them again.
- The green LED is solid while joined (or while a device is on the hotspot) and blinks otherwise.

## USB serial commands

115200 baud. Commands are lowercase, one per line, ending in newline, carriage return or both.

<table>
  <tr><th>Command</th><th>Effect</th></tr>
  <tr><td><code>set network &lt;name&gt;</code></td><td>The name may contain spaces. The robot then asks for the password: send it alone on the next line, or an empty line to cancel. Saves both and restarts.</td></tr>
  <tr><td><code>set robot name &lt;name&gt;</code></td><td>1 to 31 letters, digits or inner hyphens. Saves and restarts.</td></tr>
  <tr><td><code>forget network</code></td><td>Removes the saved network and password, keeps the robot name, and restarts.</td></tr>
  <tr><td><code>show settings</code></td><td>Prints the network name, whether a password is saved, and the robot name.</td></tr>
</table>

Replies never contain the password. It is stored unencrypted in the board's flash.
While joining a saved network (up to 15 s after power-on) commands wait until joining ends.

## Status line

Printed on USB serial at boot and every 10 s, and returned by `GET /health` as plain text:

    mode=client ip=192.168.1.23 joined=yes rssi=-52 uptime=130s
    mode=ap ip=192.168.4.1 joined=no stations=1 uptime=17s

`mode=ap` is the robot's own hotspot. `rssi` is the signal strength in dBm (`0` while not
joined) and `stations` is the number of devices on the hotspot. `/health` does not count as a
drive command: it leaves the watchdog and the motors alone.

## Requirements

<table>
  <tr><th>Part</th><th>Must have</th></tr>
  <tr><td>Network to join</td><td>2.4 GHz (the ESP32 has no 5 GHz radio), WPA2-Personal with a password and no sign-in page, gives out addresses, lets its devices reach each other, stays on without Internet, and has room for the robot, the computer and the camera. WPA3-only networks are untested.</td></tr>
  <tr><td>Robot board</td><td>A classic ESP32 that builds with core 4.0.0 as "ESP32 Dev Module" (<code>esp32:esp32:esp32</code>), wired to pins 13, 26, 27, 32, 33 and 25 for the motors and 18, 19, 21 and 22 for the LEDs. ESP32-S2, S3, C3 and C6 need another build target and a pin check.</td></tr>
</table>

Host tests (need only a C++17 compiler, no robot): `sh tests/firmware/run.sh`.
