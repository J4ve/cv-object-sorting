# Robot loop on the laptop

Installs the robot loop (`src/robot/`) into a folder of its own, next to the camera guess tool, with
the Ultralytics and CPU PyTorch versions pinned in `requirements-detector.txt`. The loop reads the
phone camera, runs the go-to-item policy (YOLO26n), and drives the robot's wheels through its
guarded `/cmd` route. It is a tool for the robot work planned for the Final project and is not part
of the Midterm deliverable.

## Install (while online)

Run with Python 3.12 from the repository root:

```
python tools/robot-loop/install.py --dest C:\Users\<you>\Desktop\HarveyRobotLoop --launchers C:\Users\<you>\Desktop
```

This copies the loop, creates `.venv-detector` in the folder, installs the pinned versions, downloads
`yolo26n.pt` (about 5.5 MB) into `src/robot`, writes `src/robot/profile.json`, and writes two launchers
to the Desktop. Pass `--camera-url`, `--robot-address` and `--rotate` to change the profile values
(defaults: `http://10.131.59.191:4747/video`, `10.131.59.242`, 90). An existing profile is kept unless
`--force-profile` is passed. `--skip-weights` leaves the weights for the first run.

## Launchers

<table>
  <tr><th>Launcher</th><th>What it does</th><th>Can move the wheels?</th></tr>
  <tr><td><code>HarveyRobot-watch.cmd</code></td><td>Runs <code>watch</code> with the go-to-item policy. It opens the camera and the page on this computer, and shows each move as "would send".</td><td>No. It opens no connection to the robot.</td></tr>
  <tr><td><code>HarveyRobot-live.cmd</code></td><td>Prints the motor warning, waits for a key, then runs <code>live</code>. Nothing moves until you type <code>arm</code>.</td><td>Yes.</td></tr>
</table>

The page is at `http://127.0.0.1:8765/` while either runs. Type `stop`, or press Enter, in the console
to stop.
