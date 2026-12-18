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
`yolo26n.pt` (about 5.5 MB) into `src/robot`, writes `src/robot/profile.json` and `src/robot/runs.json`,
and writes two launchers to the Desktop. Pass `--camera-url`, `--robot-address` and `--rotate` to change
the profile values (defaults: `http://10.131.59.191:4747/video`, `10.131.59.242`, 90), and `--runs-remote`
and `--runs-branch` to change where runs are copied (defaults: the private repository
`https://github.com/J4ve/harveyrobot-runs.git`, branch `main`). An existing profile or `runs.json` is
kept unless `--force-profile` is passed. `--skip-weights` leaves the weights for the first run.
`--firmware <commit>` writes the firmware version the robot was flashed with to the profile, and
`--code-version` writes the commit this install is made from (with `+` if `src` or `tools` have
uncommitted edits); both go to every run's log, and a reinstall that keeps the profile still refreshes them.

## Launchers

<table>
  <tr><th>Launcher</th><th>What it does</th><th>Can move the wheels?</th></tr>
  <tr><td><code>HarveyRobot-watch.cmd</code></td><td>Runs <code>watch</code> with the go-to-item policy. It opens the camera and the page on this computer, and shows each move as "would send".</td><td>No. It opens no connection to the robot.</td></tr>
  <tr><td><code>HarveyRobot-live.cmd</code></td><td>Prints the motor warning, waits for a key, then runs <code>live</code>. Nothing moves until you type <code>arm</code>.</td><td>Yes.</td></tr>
</table>

The page is at `http://127.0.0.1:8765/` while either runs. Its Swap a phone link walks through
replacing the hotspot phone or the camera phone and saves their new addresses to
`src/robot/profile.json` for the next start. Type `stop`, or press Enter, in the console
to stop. Each launcher first asks for a test id (letters, digits, `-`, `_`, `.`; Enter skips), and after `quit` the
console asks for the run's outcome (pass, fail or aborted) and a note. Either run also records every frame
it decided from in `<log>-frames` (turn that off by adding `--no-record` to the launcher's `run.py` line).
Either run saves about one picture a second of what it decided next to its log in
`src/robot/logs` (see `src/robot/README.md`).

## Copying runs off this computer

When a run ends, either launcher runs `copy_runs.py`, which pushes every run's log (`.jsonl`) and its
pictures (`.jpg`) to the git repository named in `src/robot/runs.json`, under `runs/`. Only those two
kinds of file are copied, so the recorded frames (`-frames` folders, which can reach hundreds of
megabytes) stay on the laptop, and nothing else in the folder (the profile, a firmware file, a password) can
leave this computer. It keeps its clone in `runs-repo` in the loop's folder and deletes nothing from
`src/robot/logs`.

<table>
  <tr><th>Situation</th><th>What happens</th></tr>
  <tr><td>Online</td><td>The console ends with "Runs copied off" and the repository and branch.</td></tr>
  <tr><td>No internet, or the push fails</td><td>The run is committed in <code>runs-repo</code> and the console says "not copied off yet". The next run's copy pushes it too.</td></tr>
  <tr><td>First push on a computer</td><td>Git may open a GitHub sign-in window once. Sign in with an account that can push to the repository.</td></tr>
  <tr><td>The window is closed during a run</td><td>That run is not copied then; the next run's copy includes it.</td></tr>
</table>

To copy by hand, run `.venv-detector\Scripts\python.exe tools\robot-loop\copy_runs.py` from the
loop's folder.
