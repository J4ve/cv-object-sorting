# HarveyRobot test tool v2

Checks whether a laptop can watch a camera stream and reach the ESP32 robot board at the same
time, and records which parts were in use. It is a tool for the robot work planned for the Final
project and is not part of the Midterm deliverable.

It runs on Windows 10 or 11 with Windows PowerShell 5.1, installs nothing and needs no Internet.
Test runs and checks send stop commands and no other drive command: their only requests to the
robot are `GET /cmd?d=S&s=0` (stop), `GET /` and `GET /health`, so nothing they send can move the
motors. The [wheels-up test](#wheels-up-test-the-wheels-spin) is the one mode that does.

## Start

1. Set the robot's motor battery switch to OFF.
2. Double-click `HarveyRobotTest-v2.cmd`.
3. The setup screen lists every saved value. Press the key in brackets to change one, or Enter to
   keep them.
4. Choose what to do:
   - **Check (C):** a 10-minute stage A or stage B log.
   - **Test run (T):** 30 s of stop commands alone, then 120 s of video plus stop commands, with a
     live view and a flashing window that the camera films.
   - **Wheels-up test (W):** spins the wheels. Read [its section](#wheels-up-test-the-wheels-spin)
     first.
   - **Robot Wi-Fi settings (R):** save the network the robot should join, over USB.
   - **Compare (M):** two test runs side by side, or all full-length runs grouped by network label.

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
<tr><td><code>robot.test_check</code></td><td>What a test run sends: <code>stop</code> (<code>GET /cmd?d=S&amp;s=0</code>, the default), <code>/</code> (the control page) or <code>/health</code> (a short status line)</td></tr>
</table>

Firmware that does not print a status line or serve `/health` can still be tested: use the
`typed` source. A setup file from an earlier version keeps its labels and addresses; its
`check_path` is ignored, so its test runs send stop commands.

### Repeated USB data

Some USB serial drivers repeat data. With the robot's CP2102 bridge, the first time the port
opens after sitting unopened a long while, the Silicon Labs driver can hand back the last USB
packet it got while the port was closed, over and over at USB speed, until the robot prints
something new. Everything in the tool that reads USB (Robot Wi-Fi
settings, the `usb` address source, stage B checks and a run's `usb.txt`) drops any burst that
arrives faster than 115200 baud can carry, so each line the robot prints shows once. A robot line
appears about half a second after it arrives, so that a repeat found a moment later can still
take it back. Other programs reading the same port may still show the repeats.

## Test run

Point the camera at the left half of the laptop screen. In the 120 s video window that half is
covered by a black window that turns white for 200 ms at random intervals of 0.8 to 1.2 s.
Windows is asked to keep the screen on while that window shows.
The light flashes about once a second for two minutes, so anyone sensitive to flashing light
should look away.

One request is sent every 100 ms, start to start, with `Connection: close` and 1.5 s in total
to be answered. A tick that comes while the last request is still running is skipped, never
queued. With `stop` this is the rate of the drive loop in `src/robot`.

### What a run reports

For the 120 s video window:

- requests sent, answered and lost;
- reply time p50, p95, p99 and max, and replies over 300 ms (where the drive loop faults);
- gaps over 600 ms (the firmware watchdog) between answered requests, and the longest gap,
  counting the wait for the first answer and the wait still open at the end;
- frames, frames per second after the first (frames divided by the time from the first frame
  to the end of the window), frame gap p95 and max (max includes the wait still open at the
  end), and when the first frame arrived;
- frame age p50 and p95, and flashes seen of flashes sent.

The 30 s of requests alone are reported apart.

Percentiles are linear interpolations between the two closest ranks (as Excel
`PERCENTILE.INC`). Reply percentiles are over answered requests; lost ones are counted apart.

**Frame age** is the time from a flash starting to the arrival of the first frame whose
brightness crosses halfway between the dark and bright levels, both read from the laptop's own
clock. It includes the screen's own delay. A flash with no such frame within 2 s is unseen.
Flashes come closer together than 2 s, so when delays are long the tool pairs flashes with
crossings, in order, so that the age changes least from one flash to the next. Brightness is
worked out after the window closes, so it cannot slow the reading of frames. If dark and bright
differ by less than 10 grey levels of 255, the camera did not see the screen and every flash is
unseen.

### Verdict

A run reads **measured, no verdict** unless `HarveyRobotTest-thresholds.json`, beside the
script, holds limits for the run's network label. The tool never writes that file. Its form is:

```json
{ "<network label>": { "reply_p95_ms": 0, "lost": 0, "longest_gap_ms": 0,
                       "frames_per_second": 0, "frame_age_p95_ms": 0 } }
```

The zeros are placeholders, not proposed limits. All five are needed for a verdict; any other
measure named in `run.json` may be limited too, except the two sent counts.
`frames_per_second`, `frames`, `answered` and `flashes_seen` are lowest allowed values, the
rest highest allowed values. Each limited measure is marked within or outside, and the run is
PASS only with all within, otherwise FAIL. A shortened run, or one that did not send stop
commands, gets no verdict.

An ESP32 restart seen on USB is noted in the summary (`/health` checks also show one).

### Laptop hotspot

A test run also works while the laptop itself hosts the network with Windows mobile hotspot.
Use the `typed` or `usb` address source, or `name` if the name resolves there. The run records
that the hotspot was on, the band it is set to (or `unknown` when Windows does not say) and the
laptop's own Wi-Fi connectivity, which shows whether it was sharing an Internet connection.
Stage A and B checks expect the laptop to be joined to a network, so they do not apply to this
setup.

## Wheels-up test (the wheels spin)

**Warning: this mode drives the motors.** Run it only with all four wheels raised clear of the
surface, someone's hand on the motor battery switch, and the robot's control page closed on every
device. Keep hands, cables and clothing away from the wheels. Switch the motor battery OFF when
the test ends.

The tool reads the robot's address as a test run does, warns that the wheels will spin, and asks
for a yes to each of these: all four wheels raised, a hand on the motor battery switch, the
control page closed everywhere, and the battery switch ON. Then you type `WHEELS UP`, in
capitals. Any other answer sends nothing. It then does this, once:

<table>
<tr><th>Step</th><th>What the tool sends</th><th>What the wheels should do</th></tr>
<tr><td>Ready check</td><td>One stop, which must be answered within 1.5 s, or the test ends</td><td>Stay still</td></tr>
<tr><td>Stop test</td><td>Forward (<code>GET /cmd?d=F&amp;s=150</code>) every 100 ms for 1 s, then a stop, then nothing for 3 s</td><td>Spin, then stop at once</td></tr>
<tr><td>Watchdog test</td><td>Forward every 100 ms for 1 s, then nothing for 3 s, then a stop as a backup</td><td>Spin, then stop by themselves within about 1 s, with the red LED blinking fast</td></tr>
</table>

**To stop early, press any key** in the tool's window. It sends a stop at once and ends the test.
Keep that window in front, because keys typed elsewhere do not reach it. The tool also sends a
stop when it ends for any other reason it can see, such as Ctrl+C, Ctrl+Break, closing the window
or an error. If the laptop loses power or the network drops, no stop can arrive: the firmware's
600 ms watchdog is then what stops the motors, and the battery switch is the backup.

Forward, the speed 150 and the durations cannot be changed. The mode needs a keyboard, so it
refuses to run with piped input. At the end it asks whether the wheels stopped as expected and
whether the motor battery is now OFF, and writes `results/wheels-up-<time>/`:
`summary.txt` (your answers, and each stop's send and reply time) and `commands.csv` (every
request, with its send and reply time in seconds from the start).

## Stage A and stage B checks

The laptop records its own Wi-Fi state every 5 s for 10 minutes, and makes one connect to the
camera per minute, closed at once. Stage B also asks the robot for `/health` once a minute and
reads its USB status line. A check passes with no disconnect event, the same network host
throughout, a local-only connection (no Internet) and every attempt answered. Stage B also needs
the robot joined with one address the whole time.

Windows may hide the Wi-Fi state from programs when location access is off. The check then fails
and says so.

## Results

Each test run, wheels-up test or check writes a folder under `results/`, which git ignores.

<table>
<tr><th>File</th><th>Holds</th></tr>
<tr><td><code>summary.txt</code></td><td>Verdict, reasons and counts, with part labels and no network names</td></tr>
<tr><td><code>run.json</code></td><td>Part labels, laptop model, Wi-Fi adapter, driver and power-saving values, JPEG quality, your yes or no answers, and the measured numbers</td></tr>
<tr><td><code>video-frames.csv</code></td><td>Each frame's arrival time, the wait before it, its size, which socket read completed it and its mean brightness</td></tr>
<tr><td><code>commands.csv</code></td><td>Wheels-up test: every request with its send and reply time</td></tr>
<tr><td><code>flashes.csv</code></td><td>Each flash's start on the same clock, and its frame age when seen</td></tr>
<tr><td><code>robot-replies.csv</code></td><td>Each request to the robot</td></tr>
<tr><td><code>sample-frames</code></td><td>Pictures from the stream. They show whatever the camera saw.</td></tr>
<tr><td><code>check-log.csv</code></td><td>Stage A or B samples</td></tr>
<tr><td><code>usb.txt</code></td><td>The robot's USB lines</td></tr>
</table>

A full test run also updates `HarveyRobotTest-parts.csv`, the record of which parts are
`verified` (passed a run), `works` (frames arrived and requests were answered), `failed` or
`untested`. A status only moves up.

## Self-check

```powershell
powershell -ExecutionPolicy Bypass -File HarveyRobotTest-v2.ps1 -SelfCheck
```

Re-scores every saved run under `results/` on what its files hold, and applies the thresholds
file when there is one. It contacts nothing. It also reads runs saved by earlier versions of
this tool, which hold no frame age; with one check a second their gaps are not counted.

The options `-RobotOnlySeconds`, `-VideoSeconds` and `-CheckMinutes` shorten a trial. A shortened
run gets no verdict and does not change the parts record. `-NoUsb` opens no serial port.

The tool's tests run it against stand-ins on this computer (Windows only; the flash window
appears while they run): `python -m unittest discover -s tests/tool`. They contact no robot.
