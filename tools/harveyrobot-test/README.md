# HarveyRobot test tool v2

Checks whether a laptop can watch a camera stream and reach the ESP32 robot board at the same
time, and records which parts were in use. It is a tool for the robot work planned for the Final
project and is not part of the Midterm deliverable.

It runs on Windows 10 or 11 with Windows PowerShell 5.1, installs nothing and needs no Internet.
It sends no motor command: the only requests to the robot are `GET /` or `GET /health`.

## Start

1. Set the robot's motor battery switch to OFF.
2. Double-click `HarveyRobotTest-v2.cmd`.
3. The setup screen lists every saved value. Press the key in brackets to change one, or Enter to
   keep them.
4. Choose what to do:
   - **Check (C):** a 10-minute stage A or stage B log.
   - **Test run (T):** 30 s of ESP32 checks alone, then 120 s of video plus checks, with a live view.
   - **Robot Wi-Fi settings (R):** save the network the robot should join, over USB.
   - **Compare (M):** two test runs side by side.

A value the chosen action needs and does not have is asked for. See
[`SWAP-CHECKLIST.md`](SWAP-CHECKLIST.md) before changing a camera, network, laptop or board.

## Setup file

`HarveyRobotTest-setup.json` holds your own labels and addresses and never a password. The tool
rewrites it when you edit a value. The committed copy is an empty placeholder, so do not commit
your filled-in one.

<table>
<tr><th>Value</th><th>What to put there</th></tr>
<tr><td><code>parts.camera</code>, <code>parts.laptop</code>, <code>parts.robot_board</code></td><td>Your own name for each part</td></tr>
<tr><td><code>network.label</code>, <code>network.kind</code></td><td>A label (not the Wi-Fi name) and a kind, such as phone hotspot or router</td></tr>
<tr><td><code>camera_url</code></td><td>The full <code>http://</code> address of the MJPEG video stream (MJPEG: a series of JPEG pictures over one connection)</td></tr>
<tr><td><code>robot.address_source</code></td><td><code>usb</code> (read from the board's status line), <code>name</code> (<code>&lt;name&gt;.local</code>) or <code>typed</code></td></tr>
<tr><td><code>robot.address</code>, <code>robot.name</code></td><td>Used by the <code>typed</code> and <code>name</code> sources</td></tr>
<tr><td><code>robot.serial_port</code></td><td>Picked from the ports Windows lists</td></tr>
<tr><td><code>robot.check_path</code></td><td><code>/</code> (the control page) or <code>/health</code> (a short status line)</td></tr>
</table>

Firmware that does not print a status line or serve `/health` can still be tested: use the
`typed` source and the `/` check path.

## Test run pass rule

All of these, in the 120 s video window:

- 0 missed ESP32 checks. A check is sent on each 1 s tick (skipped while the last one is still
  running) and has 1.5 s in total to be answered.
- The first frame arrives within 5 s of starting to connect.
- Every wait between frames after the first one, and the wait still open at the end, is under
  1.00 s.

An ESP32 restart seen on USB or in `/health` is noted in the summary.

## Stage A and stage B checks

The laptop records its own Wi-Fi state every 5 s for 10 minutes, and makes one connect to the
camera per minute, closed at once. Stage B also asks the robot for `/health` once a minute and
reads its USB status line. A check passes with no disconnect event, the same network host
throughout, a local-only connection (no Internet) and every attempt answered. Stage B also needs
the robot joined with one address the whole time.

Windows may hide the Wi-Fi state from programs when location access is off. The check then fails
and says so.

## Results

Each test run or check writes a folder under `results/`, which git ignores.

<table>
<tr><th>File</th><th>Holds</th></tr>
<tr><td><code>summary.txt</code></td><td>Verdict, reasons and counts, with part labels and no network names</td></tr>
<tr><td><code>run.json</code></td><td>Part labels, laptop model, Wi-Fi adapter, driver and power-saving values, JPEG quality, your yes or no answers, and the measured numbers</td></tr>
<tr><td><code>video-frames.csv</code></td><td>Each frame's arrival time, the wait before it, its size and which socket read completed it</td></tr>
<tr><td><code>robot-replies.csv</code></td><td>Each ESP32 check</td></tr>
<tr><td><code>sample-frames</code></td><td>Pictures from the stream. They show whatever the camera saw.</td></tr>
<tr><td><code>check-log.csv</code></td><td>Stage A or B samples</td></tr>
<tr><td><code>usb.txt</code></td><td>The robot's USB lines</td></tr>
</table>

A full test run also updates `HarveyRobotTest-parts.csv`, the record of which parts are
`verified` (passed a run), `works` (ran, no pass), `failed` or `untested`. A status only moves up.

## Self-check

```powershell
powershell -ExecutionPolicy Bypass -File HarveyRobotTest-v2.ps1 -SelfCheck
```

Re-scores the frame times of every saved run under `results/` with the pass rule's wait
counting. It contacts nothing. It also reads runs saved by the first version of this tool.

The options `-RobotOnlySeconds`, `-VideoSeconds` and `-CheckMinutes` shorten a trial. A shortened
run can never pass and does not change the parts record.
