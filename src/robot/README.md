# Robot control loop (camera in, guarded drive out)

This is shared software for the robot work planned for the Final project. It is not part of
the Midterm deliverable. It has been run on folders of still photos and against local stand-ins
only, never with the phone camera or HarveyRobot. No line-following or sorting behavior is
in it yet: without `--policy` it only ever commands stop.

<table>
  <tr><th>File</th><th>Holds</th></tr>
  <tr><td><code>camera.py</code></td><td>Keeps only the newest frame from an MJPEG stream, or loads a folder of recorded frames</td></tr>
  <tr><td><code>controller.py</code></td><td>The one authority over the drive output: arming, stop, faults</td></tr>
  <tr><td><code>drive.py</code></td><td>The <code>/cmd</code> adapter for the ESP32, and a no-motion output that only records</td></tr>
  <tr><td><code>events.py</code></td><td>The timestamped decision and event log</td></tr>
  <tr><td><code>run.py</code></td><td>The <code>replay</code> and <code>live</code> commands</td></tr>
</table>

It needs Python 3.12 and nothing beyond the standard library.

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

## Safety rules

<table>
  <tr><th>Rule</th><th>What happens</th></tr>
  <tr><td>Start</td><td>Disarmed. Nothing is sent until <code>arm</code>, <code>stop</code> or <code>quit</code>.</td></tr>
  <tr><td>Arm</td><td>Needs a fresh picture and a stop command the robot answers.</td></tr>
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
