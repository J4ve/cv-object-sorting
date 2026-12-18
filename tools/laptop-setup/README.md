# Set up the robot loop on another laptop

One double-click sets up the robot loop (`src/robot/`), its page on `http://127.0.0.1:8765/` and the
YOLO26n model on a Windows laptop that has no Python, so HarveyRobot can be run from a different
laptop. It is a tool for the robot work planned for the Final project and is not part of the
Midterm deliverable.

It sends nothing to the robot, flashes nothing and asks for no password.

<table>
  <tr>
    <td align="center"><b>1. Download</b><br>the repository as a ZIP<br>and extract it</td>
    <td align="center">&rarr;</td>
    <td align="center"><b>2. Double-click</b><br><code>Install-HarveyRobot.cmd</code><br>in <code>tools\laptop-setup</code></td>
    <td align="center">&rarr;</td>
    <td align="center"><b>Step 1 of 2</b><br>Python 3.12.10 into<br><code>HarveyRobotLoop\python</code></td>
    <td align="center">&rarr;</td>
    <td align="center"><b>Step 2 of 2</b><br>the loop, PyTorch, Ultralytics<br>and YOLO26n</td>
    <td align="center">&rarr;</td>
    <td align="center"><b>Done</b><br>watch and live launchers<br>on the Desktop</td>
  </tr>
</table>

## What it needs

- A 64-bit Windows 10 or 11 laptop with an Intel or AMD processor.
- The Internet during setup: it downloads about 250 MB and uses about 1.3 GB of disk (1.0 GB in
  the install folder, the rest in pip's download cache).
- No administrator rights, no Python and no Git.

## Try it

1. On the laptop, open `https://github.com/J4ve/cv-object-sorting`, press **Code**, then
   **Download ZIP**. No sign-in is needed. A sign-in page or a "404" page means the address was
   typed wrong.
2. In Downloads, right-click `cv-object-sorting-main.zip`, choose **Extract All**, then **Extract**.
   Do not run the setup from inside the ZIP without extracting it: it then stops with
   `PROBLEM: ...install.py is missing`.
3. In the extracted folder, open `cv-object-sorting-main`, then `tools`, then `laptop-setup`, and
   double-click `Install-HarveyRobot.cmd`.
   - A blue "Windows protected your PC" box can appear because the file came from the Internet and
     is not signed. Press **More info**, then **Run anyway**.
4. Wait. One run took 17 minutes on a Windows 11 desktop that was busy with other work. The
   window shows `Step 1 of 2: Python`, then `Step 2 of 2`, and ends with
   `Set up. Next:`. A line starting with `PROBLEM:` means it stopped and says why; run the file
   again to retry, and finished parts are kept.
5. Check it with no robot contact: join the laptop to the same Wi-Fi as the camera phone, open
   DroidCam on the phone, and double-click `HarveyRobot-watch.cmd` on the Desktop. Press Enter to
   skip the test id. Open `http://127.0.0.1:8765/` in a browser: it shows the camera picture and
   each move as "would send". If a phone or its address changed, use the page's
   **Swap a phone** link. Type `quit` in the console to stop.

`HarveyRobot-live.cmd` can move the wheels; read [the robot loop's README](../robot-loop/README.md)
before using it.

## What it installs

Everything goes into one folder, `C:\Users\<you>\HarveyRobotLoop`, and two launchers go on the
Desktop. The folder is not on the Desktop because many new laptops sync the Desktop to OneDrive,
which would upload the whole Python environment.

<table>
  <tr><th>What</th><th>Where, in the folder</th><th>Notes</th></tr>
  <tr><td>Python 3.12.10</td><td><code>python</code></td><td>The Python Software Foundation's own build for computers without a Python install, from nuget.org. It adds nothing to the registry, the PATH or the Start menu.</td></tr>
  <tr><td>The robot loop</td><td><code>src\robot</code>, <code>tools\robot-loop</code></td><td>Copied from the extracted folder by <code>tools/robot-loop/install.py</code>, the same files that installer copies on any laptop</td></tr>
  <tr><td>CPU PyTorch and Ultralytics</td><td><code>.venv-detector</code></td><td>At the versions pinned in <code>requirements-detector.txt</code></td></tr>
  <tr><td>YOLO26n</td><td><code>src\robot\yolo26n.pt</code></td><td>Downloaded once; checked by loading it</td></tr>
  <tr><td>Profile and runs settings</td><td><code>src\robot\profile.json</code>, <code>src\robot\runs.json</code></td><td>The robot loop's defaults: camera <code>http://10.131.59.191:4747/video</code>, robot <code>10.131.59.242</code>. The profile also names the commit it was installed from, which every run's log carries.</td></tr>
</table>

Before the Python download runs, the setup checks its SHA-256, a fingerprint of the file's exact
bytes: `0EB85C2DFCCCCF1B17352DE4C397F69194035B7D37149EACC16F1147D93DE3B8`. A damaged or altered
download has a different fingerprint, so it is deleted unopened and the setup stops.

Anything after the file name goes to `tools/robot-loop/install.py`, such as `--robot-address`,
`--camera-url` or `--firmware` (see [its README](../robot-loop/README.md)). To use another folder,
set `HARVEYROBOT_LOOP_DIR` first. From a Command Prompt in the extracted folder:

```
set HARVEYROBOT_LOOP_DIR=D:\HarveyRobotLoop
tools\laptop-setup\Install-HarveyRobot.cmd --robot-address 10.131.59.242
```

Keep that folder's path under 90 characters. Unless Windows long paths are turned on, a file's
full path is limited to 260 characters, and the deepest file PyTorch installs sits 163 characters
below the folder.

To update, download the newest ZIP and run the setup again: it keeps `profile.json`, `runs.json`
and the Python already there. To remove it, delete the folder and the two launchers. Outside the
folder, pip keeps its download cache in `%LOCALAPPDATA%\pip` and Ultralytics its settings in
`%APPDATA%\Ultralytics`.

## What it leaves out

<table>
  <tr><th>Not set up</th><th>What that means</th></tr>
  <tr><td>Git</td><td>Without it, each run's log and pictures stay on the laptop in <code>HarveyRobotLoop\src\robot\logs</code>, and the console says the runs were not copied off. Install Git for Windows to copy them off; the first copy asks for a GitHub sign-in that can push to the runs repository.</td></tr>
  <tr><td>Robot firmware tools</td><td>The setup never flashes the robot and installs nothing to do so.</td></tr>
  <tr><td>The camera guess tool</td><td>It has its own installer: <a href="../camera-guess/README.md"><code>tools/camera-guess</code></a>.</td></tr>
  <tr><td>The test tool v2</td><td>It needs no install: run <code>tools\harveyrobot-test\HarveyRobotTest-v2.cmd</code> from the extracted folder.</td></tr>
  <tr><td>Passwords</td><td>The robot's Wi-Fi and hotspot passwords are never stored here or asked for.</td></tr>
</table>

## Test

```
python -m unittest tests.tools.test_laptop_setup
```

Two tests serve a stand-in download on this computer and check that a file other than the pinned
Python is deleted unopened and that an unreachable download stops the setup with a `PROBLEM:` line.
With `HARVEYROBOT_SETUP_E2E=1` a third test installs from `git archive HEAD` (what Download ZIP
gives) into a fresh folder with a scratch user profile and only Windows' own folders on the PATH,
then runs the Desktop watch launcher against a stand-in camera and reads the page on port 8765. It
downloads about 250 MB and takes about 20 minutes. It has been run on a Windows 11 desktop;
the setup has not yet been run on a second laptop.
