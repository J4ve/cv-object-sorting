# Part swap checklist

## Parts and what each must do

<table>
<tr><th>Part</th><th>Must have</th><th>Where its setting lives</th></tr>
<tr><td>Camera</td><td>Serves MJPEG over HTTP at a URL the laptop can open, accepts other devices on the network, keeps streaming for 3 minutes in front</td><td><code>camera_url</code> in the setup file</td></tr>
<tr><td>Network</td><td>2.4 GHz (the ESP32 has no 5 GHz), WPA2-Personal with a password and no sign-in page, lets devices reach each other, hands out addresses, stays on with no Internet, room for 3 devices</td><td>Saved on the robot over USB; chosen in the Wi-Fi menu on the laptop and camera</td></tr>
<tr><td>Fallback network</td><td>The robot's own hotspot, used when the saved network is absent</td><td><code>firmware/HarveyRobot/secrets.h</code></td></tr>
<tr><td>Laptop</td><td>Windows 10 or 11 with PowerShell 5.1, a Wi-Fi adapter that joins 2.4 GHz WPA2, one USB port and the board's USB driver</td><td>Read from Windows on each run</td></tr>
<tr><td>Robot board</td><td>A classic ESP32 that builds as <code>esp32:esp32:esp32</code> with core 4.0.0, wired to the sketch's pins (motors 13, 26, 27, 32, 33, 25; lights 18, 19, 21, 22)</td><td><code>robot.serial_port</code> and <code>robot.name</code> in the setup file</td></tr>
<tr><td>Motor driver and chassis</td><td>Not swapped with this checklist. Another driver needs its own motor safety plan.</td><td>Sketch</td></tr>
</table>

`HarveyRobotTest-parts.csv` says which parts are verified, work, failed or are untested.

## What to rerun after a swap

<table>
<tr><th>Part swapped</th><th>Change settings</th><th>Stage A</th><th>Robot Wi-Fi</th><th>Stage B</th><th>Test run</th></tr>
<tr><td>Camera</td><td>Yes: URL and label</td><td>No</td><td>No</td><td>No</td><td>Yes</td></tr>
<tr><td>Network</td><td>Yes: label and kind</td><td>Yes</td><td>Yes</td><td>Yes</td><td>Yes</td></tr>
<tr><td>Laptop</td><td>Yes: label</td><td>Yes</td><td>No</td><td>Yes</td><td>Yes</td></tr>
<tr><td>Robot board</td><td>Yes: label and port</td><td>No</td><td>Yes</td><td>Yes</td><td>Yes</td></tr>
</table>

## Steps

1. Swap one part only. Keep every other part and its place as in the last run.
2. Check the part against its row above before powering anything.
3. Motor battery switch OFF, power bank ON, robot on USB. Checks and test runs send stop
   commands and no other drive command. Do not use the wheels-up test for a swap.
4. Camera swap: set the new camera URL and match the old resolution and quality.
5. Network swap: join the laptop and camera from their Wi-Fi menus, run stage A, save the network
   on the robot with the tool's robot Wi-Fi settings, then run stage B.
6. Laptop swap: get this folder from the repository, check the new adapter's power saving, then
   run stage A and stage B.
7. Robot board swap: upload the firmware only after the group agrees, confirm the pins, save the
   network over USB, then run stage B.
8. Do one test run with the camera facing the left half of the laptop screen, then compare it
   with the last run on the old part. The tool warns if more than one part differs.
9. Count the part as verified only if the run reads PASS, which needs a thresholds file with
   limits for the network label (see the README). A run that reads "measured, no verdict" leaves
   it "works" or "failed", with the run folder as evidence.
