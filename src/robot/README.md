# Robot control loop (camera in, guarded drive out)

This is shared software for the robot work planned for the Final project. It is not part of
the Midterm deliverable. It holds a go-to-sign policy, which has driven HarveyRobot on the floor
once (to a printed sign in 11 short steps, Dec 18), a go-to-item policy and a Figure-8
line-following policy that has not seen the course track. The last two have been run on folders
of still photos and against local stand-ins only. The sort-by-class mission names the item in
the scooper with a five-class model and drives to that class's sign; it has run only in tests and
replays, not on the robot. Without `--policy` it only ever commands stop.

<table>
  <tr><th>File</th><th>Holds</th></tr>
  <tr><td><code>camera.py</code></td><td>Keeps only the newest frame from an MJPEG stream, or loads a folder of recorded frames</td></tr>
  <tr><td><code>controller.py</code></td><td>The one authority over the drive output: arming, stop, faults</td></tr>
  <tr><td><code>drive.py</code></td><td>The <code>/cmd</code> adapter for the ESP32, and a no-motion output that only records</td></tr>
  <tr><td><code>events.py</code></td><td>The timestamped decision and event log</td></tr>
  <tr><td><code>run.py</code></td><td>The <code>replay</code>, <code>live</code> and <code>watch</code> commands</td></tr>
  <tr><td><code>dashboard.py</code></td><td>The page on this computer that shows the loop's camera, boxes, move and state, with a Stop button, and the main dashboard that links to every page</td></tr>
  <tr><td><code>phones.py</code></td><td>The page's Swap a phone actions: find, check and save the robot's and the camera phone's addresses; and the main dashboard's device form</td></tr>
  <tr><td><code>figure8.py</code></td><td>The Figure-8 line-following policy</td></tr>
  <tr><td><code>goto_item.py</code></td><td>The go-to-item policy: YOLO26n finds a cup, bottle or sports ball and the rule turns toward it and drives up to it</td></tr>
  <tr><td><code>goto_sign.py</code></td><td>The go-to-sign policy: finds one printed station sign by its ArUco marker and approaches it in short steps, judging each step from a picture taken after the robot stopped</td></tr>
  <tr><td><code>sort_mission.py</code></td><td>The sort-by-class mission: the sorting mission's item leg, then the five-class model names the item in the scooper and the container leg goes to that class's sign</td></tr>
  <tr><td><code>item_class.py</code></td><td>Loads the five-class item model (Boards, Power, Tools, Devices, Cables) and names one picture</td></tr>
  <tr><td><code>overlay.py</code></td><td>Draws each replayed command on the frame it came from</td></tr>
  <tr><td><code>recorder.py</code></td><td>Saves each frame a <code>live</code> or <code>watch</code> run decided from, as the camera's own JPEG, so the run can be replayed</td></tr>
  <tr><td><code>pictures.py</code></td><td>Saves about one picture a second, and one on each change of move, of a <code>live</code> or <code>watch</code> run: the frame each move was decided from, with its boxes and move</td></tr>
</table>

It needs Python 3.12. The shared loop uses only the standard library. The Figure-8 policy and
the overlays also need OpenCV and NumPy (`pip install -r requirements.txt`). `live` and `watch`
also need Pillow, for the saved pictures and, unless `rotate` is 0, for the page.

## Replay recorded frames (no robot, no network)

```bash
python src/robot/run.py replay path/to/frames
```

The folder holds `.jpg` frames. An optional `frames.csv` with columns `file,t_s` gives each
frame's time, so a real gap in the recording is replayed as a gap: one longer than `stale_ms` faults
as it would live, and when frames return the run resumes within `resume_ms` or stays disarmed. Without it, frames play at
`--fps` (10). A video can be split into frames with `ffmpeg -i clip.mp4 -r 10 frames/%05d.jpg`.

A folder a `live` or `watch` run recorded (next section) also holds `run.json` and a `segment`
column. Replaying it is a SIMULATION: the log is named `replay-<time>-SIMULATION.jsonl`, its session
line says `"label": "SIMULATION"` with the source run and both sets of versions, and the console says
so. The profile, policy and policy settings come from `run.json`; `--profile` replaces the profile
and the settings, and `--policy` replaces the policy. The replay stops and arms again at each
segment, so the policy forgets as it did live, decides each recorded frame once at its own time (no
tick grid, so two frames closer than a tick are both decided), and writes `<replay log>-compare.csv`: for each
frame, the recorded move and the replayed move, `same`, and `after_first_change` (`yes` for the rows
of a segment after its first difference, once the replay is no longer on the path the robot took).
The compare file needs the recorded run's log beside the frames folder.

## Recorded frames (live and watch)

Both modes save each frame a command was decided from, byte for byte as the camera sent it, in
`<log stem>-frames/` beside the log: one `.jpg` named by the command's log line (`n`), `frames.csv`
(`file, t_s, frame_id, n, segment`; the segment goes up at each arm) and `run.json` (the profile
without `camera_url` and `robot_address`, the policy name and settings, versions, and how recording
ended). A frame decided from on several ticks is saved once. The control step only queues the frame:
when the queue (64 frames) is full the frame is dropped and counted in the log's `recording` line, and
no command waits. Recording stops, and the run goes on, after 20 minutes of frames (12,000 at the
default 100 ms tick; time spent disarmed or faulted does not count) or when the disk has under 2 GB free. Nothing is deleted. About 10 to 40 MB a minute (estimate). `--no-record` turns it off.
The frames never leave the laptop: `tools/robot-loop/copy_runs.py` does not copy them. See
`docs/decisions/ADR-run-recording.md`.

## Session and outcome lines

The log's session line carries `test_id` (`--test-id`, or the launchers' answer; letters, digits,
`-`, `_`, `.`) and `versions`: `model` (the policy's `describe()`: weights name, a 12-character
SHA-256 prefix, Ultralytics and PyTorch versions; none for Figure-8), `firmware` (`declared`, from
the profile's `firmware`, which `install.py --firmware` writes; in `live`, also `reported`, the `fw=`
token of the robot's `GET /health`, or `null`; `watch` never contacts the robot) and `code` (the
profile's `code_version`, written by `install.py --code-version`). After `quit` an interactive
console asks for an outcome (pass, fail or aborted) and a note; Enter skips each. The `outcome` line
logs both with the counts of arms, operator stops, faults by reason, whether the policy reported
`arrived`, and frames recorded.

A run that talks to the robot (`live`, or `watch --beep`) also logs `robot_status` lines from the
robot's `GET /health`: its uptime, Wi-Fi signal and how long the reply took, at the start and end of
the run, after each fault, and when the robot answers again after missed replies. After a fault or
missed replies it asks every 2 s, up to 30 times, until the robot answers. Each reading after the
first carries `expected_uptime_s` (the last uptime plus the time since) and `restarted`, true when
the uptime is more than 5 s short of it. The uptime keeps counting through a Wi-Fi gap and starts
again from 0 when the ESP32 restarts, as a brown-out from the motors would, so the line after
a silent stretch tells which one it was. `GET /health` only reads the status line; a read after
missed replies can come while the loop is sending commands.

## Live run

<mark>A live run can move the motors.</mark> Keep a hand on the motor battery switch. A press on the
robot's own control page takes over the wheels while held, and the loop drives again about 1 s
after release (see Safety rules).

1. Copy `profile.example.json` to `profile.json` (git ignores it).
2. Set `camera_url` to the phone app's video stream and `robot_address` to the robot's name or
   address.
3. Run `python src/robot/run.py live`, then type `arm`. Type `stop`, or just press Enter, to stop.

If the camera stream drops, the loop stops the robot and reconnects by itself. Once a fresh picture
is back, the fault clears to disarmed and the console prints `fault_cleared`; type `arm` to drive again.
With `resume_ms` in the profile (`profile.example.json` has 10000), a fresh picture back within that
time of the fault resumes the run instead: the loop sends a stop the robot must answer, prints
`resume`, and drives on with the policy as it was, so a mission keeps its place. A stop the robot
does not answer is sent again on each tick until `resume_ms` has passed. Later, the fault clears to
disarmed as above. `resume_ms` 0, the default for a profile without it, never resumes.

## Dashboard and watch

`live` and `watch` print `Page: http://127.0.0.1:8765/` and `Main dashboard:
http://harvs.localhost:8765/`, and serve both on this computer only. The page (the live view, also
at `/live`) draws the loop's own camera connection (the phone app serves one viewer at a time, so
no second connection is opened), so it needs no second viewer.

```bash
python src/robot/run.py watch --policy module:function
```

`watch` runs the live camera and the policy with no robot: it needs only `camera_url`, opens no
connection to the robot, arms itself on the first picture, and shows each move as "would send".
Type `stop` to disarm and `arm` to start again. After a camera drop it reconnects by itself and,
once a fresh picture is back, arms itself again, unless `stop` was typed.

The page shows the newest frame turned by `rotate` (degrees clockwise, 0, 90, 180 or 270;
default 90), the policy's boxes with label and confidence, the move with its reason and speed, the
state (and the fault reason), frames per second, the frame's age now and at the decision, the
policy time per frame, and the robot's reply time. Beside them it lists the policy's other
`observed` values as readings, and the latest decisions (newest first, a run of identical ones as
one, each with how long it lasted, and a strip of the last 30 s) with the loop's arm, stop, fault
and camera events between them. On a wide window the picture, the controls and these lists sit side
by side; on a narrow or tall one they stack. It redraws at most 10 times a second in its own
thread, so it never delays a control step. Its Stop button stops the robot, and its Start button
arms the loop for a fresh run: unlike `arm` in the console, which resumes a run with the item it
carries, the mission forgets that item and names whatever is in the scooper again. In live mode
the wheels then move, and the note beside it says so in red. Start is offered only while the loop is disarmed, so a run in progress is
stopped before it starts again. Apart from arming, the page sends the robot nothing but that stop,
and no LED request, apart from the `GET /health` of the Swap a phone page below.

A policy shows boxes by putting `{"boxes": [{"label": "cup", "confidence": 0.77, "box": [left, top,
right, bottom]}]}` in `observed`, with the box in fractions (0 to 1) of the picture as turned by
`rotate`. Boxes from an older frame than the one shown are drawn dashed. A box may also carry
`"kind": "held"` (an item carried in the scooper, drawn orange with its label alone) or
`"kind": "obstacle"` (an object in the robot's path, drawn red); any other kind is dropped.

<table>
  <tr><th>Profile setting</th><th>Meaning</th></tr>
  <tr><td><code>rotate</code></td><td>Degrees clockwise the page turns the frame (default 90)</td></tr>
  <tr><td><code>dashboard_port</code></td><td>Port of the page on 127.0.0.1 (default 8765, 0 picks a free one)</td></tr>
</table>

### Main dashboard

`http://harvs.localhost:8765/` (also `/hub` at any address the page answers) links to every page:
the live view, Swap a phone, the newest frame, the robot's own drive page and Wi-Fi setup page, and
the other tools on this laptop (training photos on 8767, sorting dashboard on 8766, container
tracking test on 8768, and the station signs and tools marker PDFs on 8769), each with whether it
answers now. Chromium-based browsers, Brave and Chrome among them, send every name under
`.localhost` to this computer by themselves, so the name needs no hosts file and no administrator.
`http://127.0.0.1:8765/` stays the live view.

Its device form saves the camera's address and DroidCam port, the robot's address and HTTP port,
and the clockwise rotation (`camera_url`, `robot_address`, `robot_port`, `rotate`) together into the
profile file the loop started with, or nothing if one of them is wrong. It contacts neither the
camera nor the robot. The running loop keeps what it started with: restart it to use them.

Each page has a tab icon of its own: a green lens for the live view, an amber phone for Swap a phone
and a blue grid for the main dashboard.

### Swap a phone

The page's Swap a phone link opens `/phones`, with numbered steps to replace the hotspot phone (the
Wi-Fi the robot, this computer and the camera phone all join) or the camera phone, and three buttons
for each address:

<table>
  <tr><th>Button</th><th>What it does</th></tr>
  <tr><td>Find robot</td><td>Sends <code>GET /health</code> to every address of this computer's private /24 networks at once (about 6 s; at most 4 networks) and fills in the one whose reply is the robot's joined status line</td></tr>
  <tr><td>Test (robot)</td><td>Sends <code>GET /health</code> to the typed address and shows whether the robot has joined, its signal and its time on</td></tr>
  <tr><td>Test (camera)</td><td>Reads the typed DroidCam address (an IP address alone gets port 4747 and <code>/video</code>) and shows its first picture, or says it is busy or not answering. An address naming the robot's <code>/cmd</code> route or its hotspot address <code>192.168.4.1</code> is refused unsent</td></tr>
  <tr><td>Save</td><td>Writes <code>camera_url</code> or <code>robot_address</code> into the profile file the loop started with, and nothing else. The running loop keeps its addresses: restart it to use the saved ones</td></tr>
</table>

The new hotspot's name and password go into the robot's own setup page
(`firmware/HarveyRobot/README.md`, Change the network from a phone), which the steps link to. This
page never asks for, shows or saves a password. Nothing it sends moves a motor. Find was checked on
a phone hotspot against the robot; Test (camera) was checked only against a stand-in camera.

The command log lines also carry `policy_ms`, the policy's time for that frame.

## Saved pictures (live and watch)

`live` and `watch` save about one picture a second of what the loop decided, and one each time the
chosen move changes, in a folder named after the run's log: `logs/watch-20261217-150000-123456.jsonl` gets
`logs/watch-20261217-150000-123456-pictures/`. The console prints the folder at the start. A
picture is saved only for a command, so none is saved while disarmed. `replay` saves none.

Each picture is the frame the command was decided from (not the newest frame at the time it was
saved), turned by `rotate`. A change of move is pictured unless it comes within 0.2 seconds of the
last picture, so there are at most 5 a second; a quick flip such as `L` to `R` and back can still
fall between two pictures, but each of its moves has its own line in the log.

<table>
  <tr><th>Part</th><th>Shows</th></tr>
  <tr><td>Strip above the picture</td><td>The command and its speed, "sent" or "would send", the reason, the target's label, confidence, offset from the middle and bottom edge (when there is a target), the log line number <code>n</code>, the frame number and its time, the frame's age at the decision, the policy time, and the time in UTC</td></tr>
  <tr><td>Green boxes</td><td>Every box in the policy's <code>observed["boxes"]</code>, with its label and confidence</td></tr>
  <tr><td>Yellow box</td><td>The policy's <code>observed["target"]</code>, when it names one</td></tr>
</table>

A file is named by its command's log line number and the command, such as `000123-F.jpg`, so line
`n` 123 of the log holds everything the policy reported for it. Pictures are scaled so their longest
side is 640 pixels and saved at JPEG quality 70. A run keeps at most 600 pictures (10 minutes at one a second, less when the move changes often); after
that it saves no more. When the run ends, the log gets a `pictures` line with the folder, the number
saved, how many of those were taken on a change of move, whether the cap was reached and the first
error, if any.

The control step only hands the frame and its log line to the saver. A thread of the saver's own
draws and writes the picture, and a newer picture replaces one still waiting, so a slow disk never
delays a command and nothing queues up. On an AMD Ryzen 7 5700G desktop (CPU only) that other work
kept 85 to 100% busy, drawing and encoding one picture took a median of 20 to 38 ms, and pictures
were 15 to 45 kB. The laptop's times have not been measured.

## Figure-8 line following

```bash
python src/robot/run.py replay path/to/frames --policy src.robot.figure8:policy --log run.jsonl
python src/robot/overlay.py run.jsonl path/to/frames path/to/overlays
python src/robot/run.py live --policy src.robot.figure8:policy
```

Each frame is read on its own, plus the line's last position and direction. The policy traces
the line from the bottom of the picture away from the robot, then turns toward the middle of
the near and far offsets. There is no map and no timed move.

<table>
  <tr><th>What it sees</th><th>Command</th></tr>
  <tr><td>A line ahead, or off to one side</td><td>Forward, or a left or right pivot</td></tr>
  <tr><td>A crossing</td><td>Keeps the direction it arrived with, at the slow speed</td></tr>
  <tr><td>Two equally likely branches far off</td><td>Slow speed</td></tr>
  <tr><td>Two equally likely branches close up, or two lines equally close</td><td>Stop</td></tr>
  <tr><td>No line at the bottom of the view, or too short a stretch</td><td>Stop, then move only after <code>acquire_frames</code> good frames. After a stop, the line is looked for only near where it was last seen: a line elsewhere needs <code>stop</code>, then <code>arm</code></td></tr>
  <tr><td>The configured number of crossings passed (each counts once it has left the view; after the first, it must have been seen ahead before it came close)</td><td>Stop until the next <code>arm</code></td></tr>
</table>

### Track and finish settings

Copy `figure8.example.json` to `figure8.json` (git ignores it) and set it to the course track.
The course's line color, width, start and finish rule are not known yet, so the defaults are
guesses: a white line, and a finish after two crossings (one lap, passing the middle twice).

<table>
  <tr><th>Setting</th><th>Meaning</th></tr>
  <tr><td><code>line</code></td><td><code>white</code> (lighter than the floor) or <code>black</code></td></tr>
  <tr><td><code>rotate</code></td><td>Degrees clockwise (0, 90, 180, 270) that put "ahead" at the top of the picture</td></tr>
  <tr><td><code>contrast</code></td><td>How much the line must differ from the floor around it, 1 to 255</td></tr>
  <tr><td><code>min_width_px</code>, <code>max_width_px</code></td><td>Line width in a picture scaled to 320 pixels wide</td></tr>
  <tr><td><code>near_row</code>, <code>far_row</code></td><td>Heights, as a fraction from the top, where the line is read. Keep <code>near_row</code> above any part of the robot in view, and at least 0.3 below <code>far_row</code> in the picture (<code>near_row</code> minus <code>far_row</code>). Crossings are counted between these two rows.</td></tr>
  <tr><td><code>turn_on</code>, <code>turn_off</code></td><td>Steering error (0 to 1) that starts and ends a pivot</td></tr>
  <tr><td><code>slow_speed</code></td><td>Speed at crossings and forks. It must not exceed the profile's <code>speed</code>, or the controller faults. Whether the motors turn at 130 is untested.</td></tr>
  <tr><td><code>acquire_frames</code></td><td>Good frames in a row before moving</td></tr>
  <tr><td><code>finish_crossings</code></td><td>Crossings passed before stopping. 0 never stops by itself.</td></tr>
</table>

### What has and has not been checked

Curves, crossings, a fork and line loss were checked on views cut from photos of other line
tracks (`tests/robot/frames/`). It has not seen the course track or driven the robot, so it is
not a claim that the robot can complete the course. Known limits:

- Any thin, straight, high-contrast shape can pass for a line. Keep the floor around the track
  clear, and check a filmed lap with the overlays before arming.
- Something of the line's shade touching a faint line can pull the path onto it.
- A corner sharper than 75 degrees is not followed.

## Go to an item (YOLO26n)

```bash
python -m venv .venv-detector
.venv-detector/Scripts/pip install --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple -r requirements-detector.txt
.venv-detector/Scripts/python src/robot/run.py replay path/to/frames --policy src.robot.goto_item:policy
.venv-detector/Scripts/python src/robot/run.py watch --policy src.robot.goto_item:policy
```

`requirements-detector.txt` holds the Ultralytics and CPU PyTorch pins; keep them out of the
environment that holds TensorFlow. The first run downloads `yolo26n.pt` (5.5 MB, ignored by git)
next to `goto_item.py`, so that computer needs internet once. Credit: YOLO26 is by Ultralytics
(AGPL-3.0) and is pretrained on COCO. It has names for objects, not materials.

Each frame is turned by the profile's `rotate`, then YOLO26n runs on the processor at 640 pixels.
The target is the largest box of a wanted class at the settings' confidence or more. The model loads
before the loop starts, so loading never makes the first frame stale.

<table>
  <tr><th>What it sees</th><th>Command</th></tr>
  <tr><td>No target, or two targets within 10% of each other in area</td><td>Stop</td></tr>
  <tr><td>Target's center more than 0.08 of the width from the middle (once turning, more than 0.05)</td><td>Pivot <code>L</code> if it is left of the middle, else <code>R</code></td></tr>
  <tr><td>Centered, bottom edge above 0.75 of the height</td><td>Forward</td></tr>
  <tr><td>Centered, bottom edge at or past 0.75</td><td>Stop and hold until the next <code>arm</code>, or until the target has been missing, tied or above 0.70 of the height for 1 s</td></tr>
</table>

A move (and the hold) is sent only after 3 frames in a row agree. A target whose center moves more
than 0.25 of the picture between frames stops the robot and restarts the count. Frames that wait for
agreement send stop. A move already being sent is kept through up to 2 frames with no target; the
third stops. A turn starts past 0.08 off center and ends inside 0.05, so noise around one line
does not flip the move. The 0.05, 2 frames and 1 s come from one watch log
(replayed, nothing sent); the other numbers come from the plan, and none has been tuned by a drive.

Copy `goto_item.example.json` to `goto_item.json` beside the profile (git ignores it) to change
`classes` (default cup, bottle, sports ball) or `confidence` (default 0.5).

Each command's `observed` carries every box above 0.25 with its label and confidence, the target
(or `null`), the target's `offset` (its center's distance from the middle, as a fraction of the
width, negative to the left) and `bottom` (its bottom edge, as a fraction of the height), the two
numbers the rule compares with 0.08 and 0.05 and with 0.75 and 0.70 (both `null` with no target),
whether two targets tied, the agreeing-frame count, `detector_ms` and `total_ms` (turning the
frame, the detector and the rule). The budget is 100 ms a frame: the firmware's 600 ms
watchdog minus the 100 ms tick and one 200 ms command allowance. A decision or reply slower than that lets the robot's own stop timer run out first, which only stops the motors until the next command lands. Measured on an AMD Ryzen 7 5700G desktop (CPU only)
over 11 frames: detector plus decision a median of 41 ms and at slowest 84 ms (the first frame),
the detector alone a median of 37 ms and at slowest 67 ms. On the laptop that drives HarveyRobot
(AMD Ryzen 5 PRO 5650U, CPU only), the detector alone took a median of 111 ms and at slowest
165 ms over 30 frames from a floor run, with nothing else running. With another camera watch
running YOLO26n on the same processor, it took 563 to 1257 ms a frame, past the 500 ms stale
limit, so close other watches before a live run.

What it has and has not seen: tests replay five real phone-camera frames of paper and cardboard
(`tests/robot/frames/items/`) with no robot. None holds a cup, bottle or ball, so no test checks
where a target sits. It has not driven the robot. In an earlier detector comparison YOLO26n found
no box in a motion-blurred frame and gave two wrong names (suitcase, sink). It also missed a spray
can in a dark frame where a hand held it. A drink can is untested.

## Go to a sign (ArUco, short steps)

```bash
python src/robot/run.py live --policy src.robot.goto_sign:policy
```

A station sign carries an ArUco marker (4x4, dictionary `DICT_4X4_50`, ids 20 to 24). Each frame is
turned by the profile's `rotate` and searched for the marker named by `marker_id`. It needs OpenCV
with its ArUco module and NumPy, which the go-to-item environment already holds.

The policy moves in steps: one short move, a stop, then a look at a picture taken after the robot
came to rest. A move is resent every tick until its time is up, so the firmware's 600 ms watchdog
never ends it early. After the stop, the policy sends stop and judges no picture that arrived within
`settle_s`. A turn held until the sign looks centered would overshoot on HarveyRobot: one 0.25 s
pivot at 105 turned the view by about half its width, and the picture arrives late.

<table>
  <tr><th>What it sees (after the settle)</th><th>Command</th></tr>
  <tr><td>Sign not in view, or the sign seen twice</td><td>Stop (with <code>scan</code> set to <code>L</code> or <code>R</code>, one turn step that way instead of a stop when the sign is not in view)</td></tr>
  <tr><td>Sign at least <code>arrive_width</code> of the picture's width wide</td><td>Stop with the reason <code>arrived</code>, and hold until the next <code>arm</code></td></tr>
  <tr><td>Sign center more than <code>center</code> of the width from the middle</td><td>One turn step: <code>L</code> if it is left of the middle, else <code>R</code>, at <code>turn_speed</code> for <code>turn_s</code></td></tr>
  <tr><td>Otherwise</td><td>One forward step at <code>forward_speed</code> for <code>forward_s</code></td></tr>
</table>

Copy the keys to change into `goto_sign.json` beside the profile (git ignores it). The defaults come
from floor test 1c, measured from the Boards sign about 1.5 m ahead (log
`pulses-20261218-223129-floor-1c`, firmware with the 0.15 s full-power start):

<table>
  <tr><th>Key</th><th>Default</th><th>Why</th></tr>
  <tr><td><code>marker_id</code></td><td>20</td><td>The Boards sign</td></tr>
  <tr><td><code>turn_speed</code>, <code>turn_s</code></td><td>105, 0.1 s</td><td>Moved the sign 0.19 to 0.20 of the width each way; 0.15 s moved it 0.42 to 0.44</td></tr>
  <tr><td><code>forward_speed</code>, <code>forward_s</code></td><td>160, 0.3 s</td><td>Made the sign 8% wider; at 130 only 4%</td></tr>
  <tr><td><code>settle_s</code></td><td>0.5 s</td><td>Not measured: long enough for the camera's picture to show the robot at rest</td></tr>
  <tr><td><code>center</code></td><td>0.10</td><td>Half a turn step, so a sign just past it lands inside after one step</td></tr>
  <tr><td><code>arrive_width</code></td><td>0.36</td><td>Not measured on the floor: an estimate of about 40 cm from a printed sign</td></tr>
  <tr><td><code>scan</code></td><td><code>none</code></td><td>Waits rather than turning blind</td></tr>
  <tr><td><code>beep_max_s</code></td><td>60 s</td><td>After arriving, beep at most this long; 0 beeps until the item is out</td></tr>
  <tr><td><code>scooper_box</code></td><td>[0.10, 0.845, 0.77, 0.995]</td><td>Where the scooper sits in the upright picture (left, top, right, bottom). Not yet measured: taken from an earlier sorting preview</td></tr>
  <tr><td><code>avoid</code></td><td>false</td><td>Steer around objects in the path (see the sorting mission below). Needs an obstacle finder, which only the mission gives</td></tr>
</table>

### Beep until the item is out of the scooper

Once it arrives, the robot holds still and the policy asks for a beep (`observed` `"beep": true`)
until the camera shows the item gone, or for `beep_max_s`. It learns how the scooper looks from the
5 pictures after arriving. The item counts as out once at least 14% of the scooper's pixels differ
from that by more than 35 levels and the scooper has held still (a mean change under 6 levels from
picture to picture) for 1 s, so the hand that took it is away. A hand that leaves the item behind
brings the picture back, and the beeping goes on.

`run.py`'s beeper turns those requests into one `/beep` about every second, in `live` always and in
`watch` only with `--beep`, which sends nothing else to the robot:

```bash
python src/robot/run.py watch --beep --policy src.robot.goto_sign:policy
```

Known limits: any lasting change ends the beeping, so an item put into an empty scooper after
arriving ends it too. The thresholds come from an earlier sorting preview and one motors-off check
with the robot at the sign, not yet from a recording of items going in and out.

A step's size is not proportional to its time: the firmware's 0.15 s full-power start does most of a
short move. Each command's `observed` carries every marker seen as a box, the target, its `offset`
(its center's distance from the middle, as a fraction of the width, negative to the left) and its
`width` (as a fraction of the width).

## Sorting mission (item, scooper, sign)

```bash
python src/robot/run.py watch --beep --policy src.robot.mission:policy
python src/robot/run.py live --policy src.robot.mission:policy
```

The mission joins the two policies above in the go-to-sign short steps (a move, a stop, a look):

1. The item. YOLO26n finds the largest wanted box, the robot turns toward it and steps up until the
   box's bottom edge reaches `arrive_bottom`, then stops and beeps until the scooper changes and
   holds still for 3 s: the item is in and the hand is away.
2. The container. The robot looks for the sign `marker_id`, steps up to it, stops and beeps until
   the scooper changes again: the item has been taken out.

Settings go in `mission.json` beside the profile (git ignores it). It takes every go-to-sign key,
shared by both legs, and these for the item. A `turn_speed` or `forward_speed` above the profile's
`speed` stops the start with a message naming both: the loop caps every move at `speed`, so such a
step would fault as an invalid decision on its first move.

<table>
  <tr><th>Key</th><th>Default</th><th>Meaning</th></tr>
  <tr><td><code>classes</code></td><td>cup, bottle, sports ball</td><td>Detector classes that count as the item. <code>["any"]</code> takes the largest box of any class that reaches below the middle of the picture and is not the scooper by the rule in Steering around objects (the detector boxes the scooper itself as a bowl or a sink)</td></tr>
  <tr><td><code>confidence</code></td><td>0.5</td><td>Lowest confidence for the item, from 0.25</td></tr>
  <tr><td><code>arrive_bottom</code></td><td>0.75</td><td>Stop line: the item's bottom edge as a fraction of the picture height</td></tr>
  <tr><td><code>name</code></td><td>none</td><td>What the page calls the item, at most 40 characters, for an item the detector has no class for (such as a circuit board)</td></tr>
  <tr><td><code>find_item</code></td><td>true</td><td>false skips the item search: with the scooper empty the robot holds still, "waiting for an item in the scooper", until an item is put in and held still for 3 s (this needs the saved empty scooper photo), then goes to its sign</td></tr>
</table>

What the page shows, besides the go-to-sign boxes:

<table>
  <tr><th>Box</th><th>When</th></tr>
  <tr><td>Green, with label and confidence</td><td>Everything the detector sees, while the robot stands still (the detector runs about 0.14 s a picture on the laptop, longer than a tick, so it never runs on a tick that starts or runs a move). A box older than 1 s is not shown</td></tr>
  <tr><td>Orange, "<i>item</i> in scooper"</td><td>From loading until unloading: where the scooper changed when the item went in, measured once, since the scooper rides with the camera</td></tr>
  <tr><td>Red, "<i>object</i> in the way" or "<i>object</i> hiding sign <i>N</i>"</td><td>With <code>avoid</code>: the nearest object in the path to the sign, or the one the sign vanished behind. It replaces that object's green box, so the two labels never cover each other</td></tr>
</table>

Rules that come from floor test 5's camera-only checks:

- Loading waits for 3 s of stillness. With 1 s, a hand reaching in slowly at the scooper's end was
  taken for the item 2 s before the item went in.
- On the way to the sign, a scooper that looks empty again (5% or fewer of its pixels changed) for
  1 s has lost the item: the orange box clears and the mission starts again from the item.

While the scooper is loaded, no other object becomes the target. An arm then (`watch` arms itself
again after each camera pause) keeps the carry and starts only the way to the sign again, and the
green boxes keep the detector's own class names. Once the item is out at the sign, an arm starts
again from the item.

A start with the item already in the scooper skips the item. On the first picture of a fresh start
that shows the scooper, the mission measures how much detail the scooper strip (`scooper_box`) shows:
the share of its pixels that lie on an edge. At 0.03 or more the scooper holds something, so the
mission goes straight to the sign, where with `avoid` every object in the path is an obstacle, never
the item. The orange box then covers the whole scooper strip and is labeled with `name` (or "item").
On the way, a strip under 0.015 for 1 s has lost the item, and the mission starts again from the
item. A strip with a mean gray under 40 is too dark to show the scooper and counts as neither loaded
nor empty, and a start holds still until a picture shows the scooper. The camera's first picture in
both runs of test 1 was that dark, and in the second run the detector still boxed an object in it,
which the item search turned toward.

A saved picture of the empty scooper replaces those measures. With the scooper empty, in the light
the robot runs in, run `python src/robot/save_empty_scooper.py --profile profile.json` while the loop
runs (or add `--from` and a recorded frame); it saves `scooper_empty.png` beside the profile, and the
loop reads it at the next arm. Every scooper check then compares against it: 14% or more of the
strip's pixels changed holds an item, 5% or fewer is empty. That covers the start, the arrival at an
item, the way to the sign and the naming, and while the robot looks for an item, one put in the
scooper and held still for 3 s counts as a start with the item in. The orange box then outlines where
the scooper differs from its empty look, and the five-class model reads that outline, raised to at
least 0.75 of its width so an item standing above the scooper is read whole. Detector boxes on the
scooper are not drawn. In the camera-only check of Dec 19 (`watch-20261219-mvp-items`) the look
learned at arrival held the USB cable already in the scooper, so the cable's label stayed through
every later item; against a saved empty look the strip read 0.000 to 0.013 empty, and 0.19 (a 9V
battery) to 1.0 (a mouse) with an item in.

<table>
  <tr><th>Scooper strip</th><th>Share of edge pixels</th><th>Recorded in</th></tr>
  <tr><td>Empty</td><td>0.006 to 0.010 (up to 0.015 on 27 pictures of floor test 6)</td><td>Floor tests 5 and 6</td></tr>
  <tr><td>The Arduino in it</td><td>0.04 to 0.08</td><td>Floor test 6 and both runs of test 1</td></tr>
  <tr><td>Dark picture (mean gray under 30; all others are over 45)</td><td>0 to 0.012</td><td>33 pictures in floor tests 5 and 6 and test 1</td></tr>
</table>

Known limit: the two limits come from the Arduino only. An item that shows little detail, such as a
plain box, may read as an empty scooper; the mission then looks for an item on the floor as before.

### Steering around objects (`avoid`)

With `"avoid": true`, before each forward step to the sign the mission runs the item detector on the
picture. A box is in the way when its bottom edge reaches below the middle of the picture (an object
standing on the floor ahead; the wall and the signs end higher up), it overlaps the middle 0.3 to 0.7
of the width, less than half of it lies in the scooper, its bottom edge does not reach past the
scooper's middle (the scooper hides the floor below its top edge, so such a box is the scooper, its
load or something at the camera), it does not hold a whole sign the camera reads (that is the sign's
paper or wall: in a camera-only check the detector boxed sign paper as a refrigerator), and it does
not overlap the sign, unless it stands in front of the sign: its bottom edge lower than the sign's by
more than half the sign's height.

<table>
  <tr><th>What it sees</th><th>Command</th></tr>
  <tr><td>An object in the way</td><td>One turn step away from it: <code>R</code> if its center is left of the middle, else <code>L</code></td></tr>
  <tr><td>Still in the way after the turn</td><td>Another turn step the same way, at most 6, then stop and hold</td></tr>
  <tr><td>Path clear</td><td>Two forward steps past it, then a scan toward the other side until the sign is in view again</td></tr>
</table>

When the sign vanishes for 3 pictures in a row and a box stands in front of where it was last seen
(that spot widened by 0.2 of the width on each side), the sign is hidden behind that object. The
robot goes around it the same way: turn steps away from it, two steps past, then a look for the sign.
A sign still hidden behind an object of the same class in the middle of the path starts another
round, at most 3; after that the robot scans as when the sign is simply out of view.

Known limits: only objects the detector boxes count, so a flat or unnamed object is driven into. The
check runs only before a forward step to the sign, not on the way to the item. An object counts only
once its bottom edge passes the middle of the picture, which with the floor test 6 camera phone is
roughly 25 to 35 cm in front of the scooper (estimated from a bottle's size, not measured). The 6
turns and 2 steps are not yet measured on the floor.

### Floor test results

All on the laptop that drives HarveyRobot, with the robot's wheels not moving unless a row says so.

<table>
  <tr><th>Check</th><th>Result</th></tr>
  <tr><td>Robot status after a stop (60 s, one check every 0.5 s, camera stream open)</td><td>120 of 120 answered; median 0.125 s, slowest 0.563 s, 85 under 0.2 s</td></tr>
  <tr><td>Stop line: item 10 cm in front of the scooper</td><td>Bottom edge at 0.76 of the height: the robot stops at a 0.70 or 0.75 line</td></tr>
  <tr><td>Camera drop (the phone left the network, watch mode)</td><td>The loop faulted on the lost camera in the same tick, which in a live run sends one stop</td></tr>
  <tr><td>Bottle ahead in the path, Arduino in the scooper (floor test 6, watch mode)</td><td>Bottom edge at 0.42 of the height: not in the way, forward steps. Moved closer, at 0.62: red box, turning right, still in the way, and after 6 turns holding</td></tr>
  <tr><td>Bottle moved in front of the sign (the same check's recorded frames, replayed on the laptop with the hidden-sign rule)</td><td>After 3 pictures without the sign: hidden behind bottle, going around it (1 of 3), turning right, then two steps past it and round 2</td></tr>
  <tr><td>Scooper boxed as a sink at bottom 1.00 (the same check, before the scooper rule for the item)</td><td>The item leg had taken it for the Arduino; replayed with the rule, the leg kept looking for the item</td></tr>
</table>

The settings floor test 6 ran with are kept in `src/robot/examples/floor-test-6/`: its
`profile.json` (speed 160, `stale_ms` 1000, and the camera and robot addresses the phone hotspot gave
on the test day) and `mission.json` (any object named arduino, confidence 0.25, stop line 0.70, sign
20, `avoid` on). Run with `--profile src/robot/examples/floor-test-6/profile.json`, which reads the
`mission.json` beside it. Check both addresses first: a hotspot can give new ones, and Swap a phone
saves them into the profile the loop was started with.

Floor test 5 ran its profiles with `stale_ms` at 1000: at 500, a watch on the laptop faulted on stale
video five times in 44 s while the phone's frame rate varied between 7 and 30 a second.
`profile.example.json`, which a new install starts from, carries both floor-tested values: `speed`
160 and `stale_ms` 1000. It also sets `resume_ms` to 10000: of the 168 camera pauses logged in the loop's
test runs up to test 1's fourth run, 155 lasted 10 s or less, and test 1's third run stopped
beeping for the unload on one of 6.8 s.

## Sort-by-class mission (five-class model picks the sign)

```bash
.venv-detector/Scripts/python src/robot/run.py watch --policy src.robot.sort_mission:policy
.venv-detector/Scripts/python src/robot/run.py live --policy src.robot.sort_mission:policy
```

The Desktop launchers (`tools/robot-loop`) run this mission. It runs the sorting mission above
(`mission.py`) up to loading, unchanged.
Once the scooper shows the item put in and the hand away, the robot holds still and names the item
before the container leg starts:

<table>
  <tr><th>Step</th><th>What happens</th></tr>
  <tr><td>1. Cut out</td><td>Each new upright picture's <code>item_box</code> (the scooper alone) is cut out. A picture the loop hands over twice counts once.</td></tr>
  <tr><td>2. Name</td><td>The five-class model (<code>item_class.py</code>, files in <code>models/five_class/</code>) gives a probability for Boards, Power, Tools, Devices and Cables. A class below <code>min_confidence</code> counts as no answer.</td></tr>
  <tr><td>3. Agree</td><td><code>agree_frames</code> pictures in a row with the same class choose it. Until then the robot is sent stop.</td></tr>
  <tr><td>4. Go</td><td>The container leg drives to the chosen class's sign (<code>markers</code>), in the go-to-sign steps, and beeps there until the item is taken out.</td></tr>
  <tr><td>No class in time</td><td>The robot stays stopped and keeps naming the item until the pictures agree; after <code>identify_s</code> the reason says it is still trying. It never drives to a guessed sign.</td></tr>
  <tr><td>Arm while carrying</td><td>As the sorting mission keeps the carried item through an arm, it keeps the chosen class and its sign too: the item is not named again.</td></tr>
  <tr><td>Item lost on the way</td><td>When the sorting mission starts again from the item (the scooper looked empty on the way to the sign), the next item is named again before any sign is chosen.</td></tr>
  <tr><td>Scooper changed on the way</td><td>With the empty scooper's look saved, a scooper that changes by 0.14 or more and holds still for 3 s (a change of light, or another item swapped in) is named again while the robot stands between steps, without stopping it. <code>agree_frames</code> pictures of the same class keep the sign; 5 pictures in a row of another class change it. The sign changes this way at most once per item, so an item the model reads two ways cannot turn the robot from sign to sign.</td></tr>
</table>

### Several items from one Start

With the empty scooper's look saved (`save_empty_scooper.py`), a scooper holding two or more items
lying apart delivers them one at a time:

<table>
  <tr><th>Step</th><th>What happens</th></tr>
  <tr><td>1. Split</td><td>Where the scooper differs from its empty look is split into separate patches, one per item. Patches up to 6 of the scooper's 160 columns apart count as one item; a patch under 0.05 of the scooper is no item.</td></tr>
  <tr><td>2. Pick</td><td>The model names each patch. The surest reading picks the item; the class picked in the picture before keeps the pick while an item still reads it at <code>min_confidence</code>. The reason reads, for example, "item named Boards (0.90), 1 of 2 items in the scooper: container is sign 20". The orange box sits on the picked item; the others show as "next: Cables" boxes while it is named.</td></tr>
  <tr><td>3. Deliver</td><td>The container leg drives to the picked item's sign and beeps there. The beeping ends once that item's own place has matched the empty look for 1 s; taking out another item instead keeps it beeping.</td></tr>
  <tr><td>4. Next</td><td>The robot holds still without beeping until the scooper, with items left, holds still for 3 s (the hand is away). It then names the next item and looks for its sign, turning as <code>scan</code> in <code>mission.json</code> says (with <code>"none"</code> it waits until the sign is in view).</td></tr>
  <tr><td>5. End</td><td>The last item's unload ends the run as for one item. A scooper that matches its empty look for 1 s at step 4 ends it too ("every item is delivered"). Either way the robot holds still until the next Start or arm.</td></tr>
</table>

Two items touching, or closer than the join distance, read as one item, so the model names them
together. A hand held still over the scooper for 3 s at step 4 is named like an item. The split, the
6-column join and the 0.05 floor were set on test pictures with sample photos pasted into the
scooper, not on the robot's camera; check them in `watch` with two real items first.

Copy the keys to change into `sorting.json` beside the profile (git ignores it). The legs still read
`mission.json`; its `marker_id` is replaced by the chosen class's sign.

<table>
  <tr><th>Key</th><th>Default</th><th>Why</th></tr>
  <tr><td><code>markers</code></td><td>Boards 20, Power 21, Tools 22, Devices 23, Cables 24</td><td>The marker printed on each station sign</td></tr>
  <tr><td><code>item_box</code></td><td>[0.10, 0.845, 0.77, 0.995]</td><td>The scooper alone, as the go-to-sign steps' <code>scooper_box</code>. On a recorded watch run with an Arduino in the scooper, the area up to 0.55 named it Tools (0.70), because the floor above the scooper reads as Tools even with the scooper empty; the scooper alone named it Boards (0.84). An item standing taller than the scooper is cut, unless the empty scooper's look is saved: then the model reads the item's outline instead</td></tr>
  <tr><td><code>min_confidence</code></td><td>0.6</td><td>Not tuned: a class must be clearly ahead of the other four</td></tr>
  <tr><td><code>agree_frames</code></td><td>3</td><td>As the go-to-item policy, so one odd picture cannot choose the sign</td></tr>
  <tr><td><code>identify_s</code></td><td>10 s</td><td>Not tuned: after this long the reason says the item is not named yet</td></tr>
</table>

While naming, each command's `observed` carries `item` (the class, its probability, how many pictures
in a row agree, and every class's probability), and the mission's orange box for the item in the
scooper gives the class the model reads (for example "cup in scooper, naming: Tools 0.84"). After the
class is chosen, `observed["item_class"]` names it on every command and the orange box reads "Tools in scooper"
(or the chosen class). As for the sorting mission, the profile's `speed` must be at least the
go-to-sign steps' own speeds (`forward_speed` is 160 by default, as is a new install's `speed`; a
profile from an earlier install keeps 150 until a reinstall with `--force-profile`), or the start stops
with a message naming both.

On a laptop with an AMD Ryzen 5 PRO 5650U (processor only, 6 threads), the model took a median of
62 ms per picture and at most 262 ms over 897 test photos (`models/five_class/README.md`). The
robot is stopped while it names.

What it has and has not seen: the model was trained and tested on dataset photos only
(`models/five_class/README.md`). How well it names an item in the scooper through the robot's
camera has not been measured. Check it in `watch` first, which sends nothing to the robot.

## Safety rules

<table>
  <tr><th>Rule</th><th>What happens</th></tr>
  <tr><td>Start</td><td>Disarmed. Nothing is sent until <code>arm</code>, <code>stop</code> or <code>quit</code>. (<code>watch</code> arms itself on the first picture, and again when a camera drop's fault clears, but sends nothing to the robot.)</td></tr>
  <tr><td>Arm</td><td>Needs a fresh picture and a stop command the robot answers. A policy with a <code>reset()</code> method is reset.</td></tr>
  <tr><td>Lost, stale or frozen video</td><td>A dropped stream, no frame for <code>stale_ms</code>, or the same picture for <code>freeze_ms</code>, is a fault.</td></tr>
  <tr><td>Robot link</td><td>One request at a time. A late or missing reply is never a fault, however many come in a row: the loop logs a <code>reply_missed</code> event (with the count in a row), sends the newest decision on the next tick, never the missed command, and logs <code>reply_back</code> when a reply arrives. The dashboard shows the count as "Robot link". Only a wrong reply (not HTTP 200 OK) is a fault. Nothing is retried or queued. There is no limit on a long outage: the firmware's stop timer is the safety net.</td></tr>
  <tr><td>Fault</td><td>One stop is sent and the state latches. A fault from lost or stale video ends once a fresh picture is back: within <code>resume_ms</code> of the fault, after a stop the robot answers, the run resumes where it was (logged as <code>resume</code>); later, it clears to disarmed. Any other fault, a frozen picture included, needs <code>stop</code>. From disarmed no move is sent until the next <code>arm</code>, and a <code>stop</code> typed during a pause is never undone.</td></tr>
  <tr><td>Firmware watchdog</td><td>The ESP32 stops the motors after 600 ms without a command, whatever this computer does.</td></tr>
  <tr><td>Drive page</td><td>While disarmed or faulted, the robot's own control page drives it as before. While armed, a press on it (a button, a key or the gamepad) takes over the wheels while held: the firmware answers the loop's commands <code>OK</code> but ignores them until 1 s after the page's last command, so the loop drives again about 1 s after release. Meanwhile the loop keeps deciding and logs its commands as sent. The page's STOP stops the wheels the same way, and the loop drives again 1 s later. A <code>stop</code> on this computer while a press is held disarms the loop at once, and the wheels stop when the press is let go.</td></tr>
</table>

Two limits this software cannot remove:

- The firmware accepts commands from any device on its network. A request carrying `manual=1`
  takes over as a press on the control page does, from any device; every other one counts as the
  loop's.
- The video stream carries no capture time. A steady delay inside the phone or network is not
  detected; only gaps and frozen pictures are.

## Writing a mission policy

A policy may also have a `prepare(profile, folder)` method. `main()` calls it once before a
`replay`, `live` or `watch` loop starts, with the loaded profile and the profile's folder, so a policy can
load settings or a model before any frame waits on it. Code that calls `replay()` or `serve()` directly
does not get that call. A policy is a function that takes a `Frame` (`seq`, arrival time `t`, `jpeg` bytes) and returns
a `Decision(command, reason, speed=None, observed=None)`. `command` is `F`, `B`, `L`, `R` or `S`,
and `speed` may not exceed the profile's. `observed` is an optional dict of JSON values (such as a
line offset or a found object's box) written to the command's log line. Import from the repository
root:

```python
from src.robot.controller import Decision
```

Run it with `--policy module:function`.
