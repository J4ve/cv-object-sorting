# HarveyRobot firmware (prototype, ESP32)

Wi-Fi web controller for the robot's 4WD motor driver. It belongs to the robot work
planned for the Final project and is not part of the Midterm deliverable.

- `HarveyRobot.ino` serves the control page, `/cmd` with a 600 ms watchdog and the page's takeover, `/blue`, `/beep`, `/health` and, on the hotspot only, the `/wifi` setup page.
- `StartBoost.h` drives full power for `BOOST_MS` when a motor starts from rest or changes
  direction, then the requested speed. The values are untested on the robot.
- `RobotNet.h` reads USB serial lines and checks the values to be saved.
- `secrets.h` is not committed. Copy `secrets.example.h` to `secrets.h` and set the password
  of the robot's own hotspot.

## Which network the robot uses

Joining a saved network was used on the robot with a phone hotspot, set over USB serial. The phone setup page below is new and untested on the robot.

- With a saved network, the robot joins it and answers at `http://harveyrobot.local`
  (or `<robot name>.local`) and at its IP address.
- With nothing saved, or if joining takes more than 15 s, it starts its own `HarveyRobot`
  hotspot until the next restart.
- If the saved network drops after joining, the robot keeps retrying it and does not start the
  hotspot. The watchdog stops the motors, and only a new command moves them again.
- The green LED is solid while joined (or while a device is on the hotspot) and blinks otherwise.

## Buzzer

A 2-pin buzzer on GPIO23 (D23) with a 220 ohm resistor in series, wired as in the wiring guide.
`GET /beep` sounds it without stopping the loop: a 2200 Hz tone for 180 ms, 70 ms of silence,
then the pin held HIGH for 180 ms, so a passive and an active buzzer both sound. It is not a drive
command and leaves the motors and the 600 ms watchdog alone. The page's BUZZER TEST (HORN)
button, the H key and gamepad Button 2 call it. Untested on the robot.

## The drive page takes over from the laptop's loop

The drive page adds `manual=1` to each `/cmd` it sends. The robot obeys such a press at once, from
a button, a key or the gamepad. Every other `/cmd`, such as the laptop's control loop, is answered
`OK` but ignored until 1 s after the page's last command. The page repeats a held press every
180 ms and sends one stop when it is let go, so a press takes over the wheels while held and the
loop drives again about 1 s after release.

- STOP and Space are presses too: they stop the wheels at once, and the loop drives again 1 s later.
  To end the loop's run, use its own Stop or type `stop` in its console.
- Ignored requests do not feed the 600 ms watchdog. If the page goes quiet in the middle of a press,
  the motors still stop 600 ms after its last command.
- An open page that nobody presses sends nothing, so it never pauses the loop.

Untested on the robot: checked with the host tests and in a browser against this sketch compiled
for a PC.

## Change the network from a phone

Works only while the robot runs its own `HarveyRobot` hotspot, which is when nothing is saved,
the saved network was not joined within 15 s, or after `forget network`. On a joined network
`/wifi` answers 404: first remove the saved network over USB, or switch the saved network off
by turning its hotspot or router off and restarting the robot.

1. Power the robot and wait about 20 s for the hotspot. The green LED is solid once a device is on it.
2. On the phone, join the `HarveyRobot` Wi-Fi network with the hotspot password from `secrets.h`.
   Phones may warn that it has no Internet: stay on it.
3. The setup page usually opens by itself. If not, open `http://192.168.4.1/wifi` in the browser.
4. Type the network name (1 to 32 characters) and its password (8 to 63 characters, or a 64 digit
   hex key), then press Save and restart. A page naming the network confirms the save.
5. The robot restarts about 1 s later and joins the saved network. The phone drops off the
   `HarveyRobot` hotspot by itself: join the same network it just saved and open
   `http://harveyrobot.local`. If the saved network is the phone's own hotspot, turn that hotspot
   on before the restart ends (2.4 GHz; on an iPhone, turn on Maximize Compatibility). If it was
   not on in time, turn it on and restart the robot.
6. If the robot does not join within 15 s (wrong name or password, or the network was off), it
   starts the `HarveyRobot` hotspot again. It never retries from the hotspot: fix the cause, then
   restart the robot, or repeat from step 2 to replace the saved values.

The page uses the same checks and saved keys as `set network`, and never shows or prints the
password. Any other address on the hotspot redirects to the setup page. The USB commands still work.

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
  <tr><td>Robot board</td><td>A classic ESP32 that builds with core 4.0.0 as "ESP32 Dev Module" (<code>esp32:esp32:esp32</code>), wired to pins 13, 26, 27, 32, 33 and 25 for the motors, 18, 19, 21 and 22 for the LEDs and 23 for the buzzer. ESP32-S2, S3, C3 and C6 need another build target and a pin check.</td></tr>
</table>

Host tests (need only a C++17 compiler, no robot): `sh tests/firmware/run.sh`.
