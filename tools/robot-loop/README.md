# Robot loop on the laptop

Installs the robot loop (`src/robot/`) into a folder of its own, next to the camera guess tool, with
the Ultralytics and CPU PyTorch versions pinned in `requirements-detector.txt`. The loop reads the
phone camera, runs the sort-by-class mission (it goes to an item found by YOLO26n, names the item in
the scooper with the five-class model, and goes to that class's sign), and drives the robot's wheels
through its guarded `/cmd` route. It is a tool for the robot work planned for the Final project and is not part
of the Midterm deliverable.

## Run it from the repository: HarveyRobot.cmd

`HarveyRobot.cmd`, at the top of the repository, runs the loop from the repository's own files, with
no copy elsewhere. Double-click it, or a Desktop shortcut to it (right-click the file, then Send to,
Desktop (create shortcut)).

<table>
  <tr><th>When</th><th>What it does</th></tr>
  <tr><td>First run on a computer</td><td>Runs <code>install.py</code> with the repository itself as <code>--dest</code>, so nothing is copied: it creates <code>.venv-detector</code> in the repository, installs the pinned versions, downloads <code>yolo26n.pt</code> into <code>src/robot</code>, checks that the five-class model runs, and writes <code>src/robot/profile.json</code> and <code>src/robot/runs.json</code>, keeping either if it exists. It needs Python 3.12 (<code>py -3.12</code>, or <code>python</code> at 3.12) and the Internet once. It runs again while <code>.venv-detector</code> or the profile is missing, so a setup cut short starts over.</td></tr>
  <tr><td>Every run</td><td>Shows the commit it runs from and asks for the mode. Enter starts watch, which sends the robot nothing. Typing <code>live</code> starts live, which can move the wheels, after the motor warning. Anything else starts watch. It then runs <code>HarveyRobot-watch.cmd</code> or <code>HarveyRobot-live.cmd</code> below, from this folder.</td></tr>
</table>

On the live view, Start starts a fresh run and Stop stops it; in the console, `arm`, `stop` and `quit`
do the same as in the launchers below. A new profile has install.py's default camera and robot
addresses: when the page shows no picture, set the phones' addresses with Swap a phone on the main
dashboard. The mission's own settings, `src/robot/mission.json` and `src/robot/sorting.json`, are read
when they exist, and git ignores both.

## Install (while online)

On a laptop with no Python, use [`tools/laptop-setup`](../laptop-setup/README.md) instead: one
double-click fetches Python 3.12 and runs this installer.

Run with Python 3.12 from the repository root:

```
python tools/robot-loop/install.py --dest C:\Users\<you>\Desktop\HarveyRobotLoop --launchers C:\Users\<you>\Desktop
```

This copies the loop and the five-class item model (`models/five_class`, about 16 MB), creates
`.venv-detector` in the folder, installs the pinned versions, downloads `yolo26n.pt` (about 5.5 MB) into
`src/robot`, checks that the five-class model runs, writes `src/robot/profile.json` and
`src/robot/runs.json`, and writes two launchers to the Desktop. Pass `--camera-url`, `--robot-address` and `--rotate` to change
the profile values (defaults: `http://10.131.59.191:4747/video`, `10.131.59.242`, 90), and `--runs-remote`
and `--runs-branch` to change where runs are copied (defaults: the private repository
`https://github.com/J4ve/harveyrobot-runs.git`, branch `main`). An existing profile or `runs.json` is
kept unless `--force-profile` is passed. A new profile takes `speed` 160 and `stale_ms` 1000 from
`src/robot/profile.example.json`, the values floor test 6 ran with, and `resume_ms` 10000, which
resumes a run when the camera's picture returns within 10 s of a pause stopping it (see `src/robot/README.md`). A profile from an earlier install
keeps its own (150 and 500 before them) until a reinstall with `--force-profile`; a mission whose
forward step is 160 refuses to start under a speed of 150. `--skip-weights` leaves the weights for the first run.
`--firmware <commit>` writes the firmware version the robot was flashed with to the profile, and
`--code-version` writes the commit this install is made from (with `+` if `src` or `tools` have
uncommitted edits; from a ZIP download, the commit git stamped into `code-version.txt`); both go to
every run's log, and a reinstall that keeps the profile still refreshes them. Without Git on the
laptop, the installer says so: runs then stay on the laptop.

## Launchers

<table>
  <tr><th>Launcher</th><th>What it does</th><th>Can move the wheels?</th></tr>
  <tr><td><code>HarveyRobot-watch.cmd</code></td><td>Runs <code>watch</code> with the sort-by-class mission. It opens the camera and the page on this computer, opens the page in the browser, and shows each move as "would send".</td><td>No. It opens no connection to the robot.</td></tr>
  <tr><td><code>HarveyRobot-live.cmd</code></td><td>Prints the motor warning, waits for a key, then runs <code>live</code> with the sort-by-class mission and opens the page in the browser. Nothing moves until you type <code>arm</code> or press Start on the page.</td><td>Yes.</td></tr>
</table>

The portable zip (see [`tools/laptop-setup`](../laptop-setup/README.md)) has no `.venv-detector`: its
own launchers call these two with `HARVEYROBOT_PY` naming the Python inside the zip.

The mission reads `src/robot/mission.json` and `src/robot/sorting.json` in the loop's folder when they
exist, and its defaults otherwise (see the sort-by-class mission in `src/robot/README.md`). The install
writes neither.

The page is at `http://127.0.0.1:8765/` while either runs, and the main dashboard, which links to
every page and tool, at `http://harvs.localhost:8765/` (in Brave or Chrome). Its Swap a phone link walks through
replacing the hotspot phone or the camera phone and saves their new addresses to
`src/robot/profile.json` for the next start. Type `stop`, or press Enter, in the console
to stop. Each launcher first asks for a test id (letters, digits, `-`, `_`, `.`; Enter skips), and after `quit` the
console asks for the run's outcome (pass, fail or aborted) and a note. Either run also records every frame
it decided from in `<log>-frames` (turn that off by adding `--no-record` to the launcher's `run.py` line).
Either run saves about one picture a second of what it decided next to its log in
`src/robot/logs` (see `src/robot/README.md`).

## Test photos and video

After each run, either launcher also runs `make_photos.py --latest`, which makes a folder for that run in
"HarveyRobot test photos" on this computer's desktop, named by test id and start time (laptop clock):

<table>
  <tr><th>File</th><th>What it holds</th></tr>
  <tr><td><code>video.mp4</code></td><td>Every frame the loop decided from, upright, with its boxes and move drawn as in the run's pictures, at the pace the frames came (10 frames a second). A pause longer than 1 s, such as the camera off or the loop disarmed, shows for 1 s.</td></tr>
  <tr><td><code>NN &lt;moment&gt;.jpg</code></td><td>The frame of each key moment the run reached, numbered in run order: item found, item reached, item in the scooper (orange box), sign found, each object steered around, named by its red box (such as bottle in the way or bottle hiding sign 20), sign reached, item taken out. Moments first reached in the same frame share one picture.</td></tr>
  <tr><td><code>moments.csv</code></td><td>Each moment's picture, log line and time.</td></tr>
</table>

For an earlier run, give its log: `python tools/robot-loop/make_photos.py src/robot/logs/<test id>.jsonl`
(`--out` picks another folder). It needs the run's `-frames` folder, so a run started with `--no-record`
gets none. The folder is never copied off this computer: it holds camera frames.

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

## Floor tests

Three tools for testing HarveyRobot on the floor, run from the repository with the loop's
`.venv-detector` Python. Each moves the motors only when started, so say so to whoever is beside
the robot first, and keep the motor battery switch within reach.

<table>
  <tr><th>Tool</th><th>What it does</th></tr>
  <tr><td><code>floor_pulses.py</code></td><td>Sends a few short timed pulses (<code>--plan F:100:0.30,L:105:0.1</code>: command, speed up to 160, seconds up to 0.5) with a pause between them, and saves a camera picture before and after each. It needs a running watch on 127.0.0.1 for the camera, checks before every pulse that the robot answers <code>/health</code> within 180 ms and the watch is armed with a picture under 300 ms old, and stops at once when the watch page's Stop is pressed. Every pulse ends with a stop, retried up to three times.</td></tr>
  <tr><td><code>pulse_shift.py</code></td><td>Reads a <code>floor_pulses.py</code> log and its pictures, and prints how far each pulse slid the scene in the picture (needs OpenCV). Only points above the bottom third count: the scooper at the bottom moves with the camera.</td></tr>
  <tr><td><code>timed_live.py</code></td><td>Runs <code>run.py live</code> with the arguments after <code>--</code>, arms once when the first picture is in, and types <code>stop</code> and <code>quit</code> after <code>--max-s</code> (at most 120 s). It never types <code>arm</code> again after a Stop or a fault; with <code>resume_ms</code> in the profile, the loop itself resumes after a camera pause shorter than it. With <code>--beep-on-arrival</code> it asks the robot to beep once when the policy first reports arrival.</td></tr>
</table>

The logs go to `src/robot/logs` beside the run logs, so `copy_runs.py` copies them; the pictures go
to a `-frames` folder, which it never copies.
