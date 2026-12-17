# Robot control loop (camera in, guarded drive out)

This is shared software for the robot work planned for the Final project. It is not part of
the Midterm deliverable. It has been run on folders of still photos and against local stand-ins
only, never with HarveyRobot driving. It holds a Figure-8 line-following policy that has not
seen the course track, and no sorting behavior yet. Without `--policy` it only ever commands
stop.

<table>
  <tr><th>File</th><th>Holds</th></tr>
  <tr><td><code>camera.py</code></td><td>Keeps only the newest frame from an MJPEG stream, or loads a folder of recorded frames</td></tr>
  <tr><td><code>controller.py</code></td><td>The one authority over the drive output: arming, stop, faults</td></tr>
  <tr><td><code>drive.py</code></td><td>The <code>/cmd</code> adapter for the ESP32, and a no-motion output that only records</td></tr>
  <tr><td><code>events.py</code></td><td>The timestamped decision and event log</td></tr>
  <tr><td><code>run.py</code></td><td>The <code>replay</code>, <code>live</code> and <code>watch</code> commands</td></tr>
  <tr><td><code>dashboard.py</code></td><td>The page on this computer that shows the loop's camera, boxes, move and state, with a Stop button</td></tr>
  <tr><td><code>figure8.py</code></td><td>The Figure-8 line-following policy</td></tr>
  <tr><td><code>overlay.py</code></td><td>Draws each replayed command on the frame it came from</td></tr>
</table>

It needs Python 3.12. The shared loop uses only the standard library. The Figure-8 policy and
the overlays also need OpenCV and NumPy (`pip install -r requirements.txt`). The page needs Pillow unless `rotate` is 0.

## Replay recorded frames (no robot, no network)

```bash
python src/robot/run.py replay path/to/frames
```

The folder holds `.jpg` frames. An optional `frames.csv` with columns `file,t_s` gives each
frame's time, so a real gap in the recording is replayed as a gap. Without it, frames play at
`--fps` (10). A video can be split into frames with `ffmpeg -i clip.mp4 -r 10 frames/%05d.jpg`.

## Live run

<mark>A live run can move the motors.</mark> Keep a hand on the motor battery switch, and close
the robot's own control page on every device before arming.

1. Copy `profile.example.json` to `profile.json` (git ignores it).
2. Set `camera_url` to the phone app's video stream and `robot_address` to the robot's name or
   address.
3. Run `python src/robot/run.py live`, then type `arm`. Type `stop`, or just press Enter, to stop.

## Dashboard and watch

`live` and `watch` print `Page: http://127.0.0.1:8765/` and serve it on this computer only. The
page draws the loop's own camera connection (the phone app serves one viewer at a time, so
no second connection is opened), so it needs no second viewer.

```bash
python src/robot/run.py watch --policy module:function
```

`watch` runs the live camera and the policy with no robot: it needs only `camera_url`, opens no
connection to the robot, arms itself on the first picture, and shows each move as "would send".
Type `stop` to disarm and `arm` to start again.

The page shows the newest frame turned by `rotate` (degrees clockwise, 0, 90, 180 or 270;
default 90), the policy's boxes with label and confidence, the move with its reason and speed, the
state (and the fault reason), frames per second, the frame's age now and at the decision, the
policy time per frame, and the robot's reply time. It redraws at most 10 times a second in its own
thread, so it never delays a control step. Its Stop button stops the robot. There is no arm button:
arm stays typed in the console. It sends the robot nothing but that stop, and no LED request.

A policy shows boxes by putting `{"boxes": [{"label": "cup", "confidence": 0.77, "box": [left, top,
right, bottom]}]}` in `observed`, with the box in fractions (0 to 1) of the picture as turned by
`rotate`. Boxes from an older frame than the one shown are drawn dashed.

<table>
  <tr><th>Profile setting</th><th>Meaning</th></tr>
  <tr><td><code>rotate</code></td><td>Degrees clockwise the page turns the frame (default 90)</td></tr>
  <tr><td><code>dashboard_port</code></td><td>Port of the page on 127.0.0.1 (default 8765, 0 picks a free one)</td></tr>
</table>

The command log lines also carry `policy_ms`, the policy's time for that frame.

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

## Safety rules

<table>
  <tr><th>Rule</th><th>What happens</th></tr>
  <tr><td>Start</td><td>Disarmed. Nothing is sent until <code>arm</code>, <code>stop</code> or <code>quit</code>. (<code>watch</code> arms itself on the first picture but sends nothing to the robot.)</td></tr>
  <tr><td>Arm</td><td>Needs a fresh picture and a stop command the robot answers. A policy with a <code>reset()</code> method is reset.</td></tr>
  <tr><td>Lost, stale or frozen video</td><td>A dropped stream, no frame for <code>stale_ms</code>, or the same picture for <code>freeze_ms</code>, is a fault.</td></tr>
  <tr><td>Robot link</td><td>One request at a time. A late, wrong or missing reply is a fault. Nothing is retried or queued.</td></tr>
  <tr><td>Fault</td><td>One stop is sent and the state latches. Recovery is <code>stop</code>, then <code>arm</code>.</td></tr>
  <tr><td>Firmware watchdog</td><td>The ESP32 stops the motors after 600 ms without a command, whatever this computer does.</td></tr>
  <tr><td>Manual recovery</td><td>While disarmed or faulted, the robot's own control page drives it as before.</td></tr>
</table>

Two limits this software cannot remove:

- The firmware accepts commands from any device on its network. The laptop cannot lock out the
  control page, so closing it is the operator's step.
- The video stream carries no capture time. A steady delay inside the phone or network is not
  detected; only gaps and frozen pictures are.

## Writing a mission policy

A policy is a function that takes a `Frame` (`seq`, arrival time `t`, `jpeg` bytes) and returns
a `Decision(command, reason, speed=None, observed=None)`. `command` is `F`, `B`, `L`, `R` or `S`,
and `speed` may not exceed the profile's. `observed` is an optional dict of JSON values (such as a
line offset or a found object's box) written to the command's log line. Import from the repository
root:

```python
from src.robot.controller import Decision
```

Run it with `--policy module:function`.
