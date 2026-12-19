# Set up the robot loop on another laptop

One double-click sets up the robot loop (`src/robot/`), its page on `http://127.0.0.1:8765/`, the
YOLO26n model and the five-class item model on a Windows laptop that has no Python, so HarveyRobot can be run from a different
laptop. It is a tool for the robot work planned for the Final project and is not part of the
Midterm deliverable.

It sends nothing to the robot, flashes nothing and asks for no password.

There are two ways to get it onto a laptop:

<table>
  <tr><th></th><th>Installer (this page)</th><th>Portable zip (<a href="#portable-zip-no-internet-on-the-laptop">below</a>)</th></tr>
  <tr><td>What to download</td><td>The setup zip from a release, 15 MB, or the repository's ZIP from GitHub, 62 MB</td><td><code>HarveyRobotLoop-portable-&lt;commit&gt;.zip</code>, 240 MB</td></tr>
  <tr><td>Internet on the laptop</td><td>Needed during setup: it downloads about 250 MB more</td><td>Not needed</td></tr>
  <tr><td>Where it ends up</td><td><code>C:\Users\&lt;you&gt;\HarveyRobotLoop</code>, launchers on the Desktop</td><td>Any folder you extract it to</td></tr>
  <tr><td>After a code change</td><td>Download the ZIP again and rerun the setup</td><td>Rebuild the zip with <code>build_portable.py</code></td></tr>
</table>

<table>
  <tr>
    <td align="center"><b>1. Download</b><br>the setup zip<br>and extract it</td>
    <td align="center">&rarr;</td>
    <td align="center"><b>2. Double-click</b><br><code>Install-HarveyRobot.cmd</code><br>in the extracted folder</td>
    <td align="center">&rarr;</td>
    <td align="center"><b>Step 1 of 2</b><br>Python 3.12.10 into<br><code>HarveyRobotLoop\python</code></td>
    <td align="center">&rarr;</td>
    <td align="center"><b>Step 2 of 2</b><br>the loop, its models, PyTorch<br>and Ultralytics</td>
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

1. On the laptop, open `https://github.com/J4ve/cv-object-sorting/releases`, and under the newest
   release's **Assets** download `HarveyRobot-setup-<commit>.zip`. No sign-in is needed.
2. In Downloads, right-click it, choose **Extract All**, then **Extract**. Do not run the setup from
   inside the zip without extracting it: it then stops with `PROBLEM: ...install.py is missing`.
3. Open the extracted folder, then `HarveyRobot-setup`, and double-click `Install-HarveyRobot.cmd`.
   - Without a release, the repository's ZIP works the same way: on the repository's page press
     **Code**, then **Download ZIP**, extract it, and double-click `Install-HarveyRobot.cmd` in
     `cv-object-sorting-main\tools\laptop-setup`.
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
  <tr><td>The five-class item model</td><td><code>models\five_class</code></td><td>Copied from the extracted folder, about 16 MB; checked by running it once</td></tr>
  <tr><td>CPU PyTorch, torchvision and Ultralytics</td><td><code>.venv-detector</code></td><td>At the versions pinned in <code>requirements-detector.txt</code></td></tr>
  <tr><td>YOLO26n</td><td><code>src\robot\yolo26n.pt</code></td><td>Downloaded once; checked by loading it</td></tr>
  <tr><td>Profile and runs settings</td><td><code>src\robot\profile.json</code>, <code>src\robot\runs.json</code></td><td>The robot loop's defaults: camera <code>http://10.131.59.191:4747/video</code>, robot <code>10.131.59.242</code>. The profile also names the commit it was installed from, which every run's log carries.</td></tr>
</table>

Before the Python download runs, the setup checks its SHA-256, a fingerprint of the file's exact
bytes: `0EB85C2DFCCCCF1B17352DE4C397F69194035B7D37149EACC16F1147D93DE3B8`. A damaged or altered
download has a different fingerprint, so it is deleted unopened and the setup stops.

Anything after the file name goes to `tools/robot-loop/install.py`, such as `--robot-address`,
`--camera-url` or `--firmware` (see [its README](../robot-loop/README.md)). To use another folder,
set `HARVEYROBOT_LOOP_DIR` first. From a Command Prompt in the extracted `HarveyRobot-setup` folder:

```
set HARVEYROBOT_LOOP_DIR=D:\HarveyRobotLoop
Install-HarveyRobot.cmd --robot-address 10.131.59.242
```

Keep that folder's path under 90 characters. Unless Windows long paths are turned on, a file's
full path is limited to 260 characters, and the deepest file PyTorch installs sits 163 characters
below the folder.

To update, download the newest setup zip and run the setup again: it keeps `profile.json`, `runs.json`
and the Python already there. To remove it, delete the folder and the two launchers. Outside the
folder, pip keeps its download cache in `%LOCALAPPDATA%\pip` and Ultralytics its settings in
`%APPDATA%\Ultralytics`.

To make the setup zip after a code change, commit, then run this from the repository root with Git
(any Python 3.10 or newer; it needs no Internet and takes a few seconds):

```
python tools/laptop-setup/build_setup.py --out <folder>
```

Like the portable build below, it builds from the commit and checks for files that must not be
shared. It takes the list of files to include from that commit's `tools/robot-loop/install.py`, and
adds `Install-HarveyRobot.cmd` and `README.txt` on top.

## Portable zip (no Internet on the laptop)

The portable zip holds everything the installer would download: Python 3.12.10, CPU PyTorch,
torchvision, Ultralytics, YOLO26n, the five-class item model and the loop. The zip of one commit,
before torchvision and the five-class model were added, was 240 MB and unpacked to 835 MB in 18,694
files. It holds the loop only: the camera guess tool, the test tool v2
and firmware tools are not in it.

<table>
  <tr>
    <td align="center"><b>1. Copy</b><br>the zip to the laptop<br>(USB stick or download)</td>
    <td align="center">&rarr;</td>
    <td align="center"><b>2. Extract All</b><br>into any folder</td>
    <td align="center">&rarr;</td>
    <td align="center"><b>3. Double-click</b><br><code>HarveyRobot-watch.cmd</code><br>in the extracted <code>HarveyRobotLoop</code></td>
  </tr>
</table>

Try it:

1. Copy `HarveyRobotLoop-portable-<commit>.zip` to the laptop, for example into Downloads.
2. Right-click it, choose **Extract All**, then **Extract**. Extracting 18,694 files takes a few
   minutes. A "path too long" or "file name too long" message means the folder you extract into
   has a long path: extract into a folder whose path is under 85 characters, such as
   `C:\HarveyRobot`. The deepest file sits 171 characters below that folder, and Windows limits a
   full path to 260 characters.
3. Open the extracted folder, then `HarveyRobotLoop`, and double-click `HarveyRobot-watch.cmd`.
   - A blue "Windows protected your PC" box can appear, as for the installer: press **More info**,
     then **Run anyway**.
   - The first start takes longer because Python prepares the packages once. On the busy test
     desktop the first decision came 37 seconds after the double-click; loading the packages took
     14 seconds the first time and 7.5 seconds after that.
4. Open `http://127.0.0.1:8765/` and check the camera picture, as in step 5 of the installer.

The folder can be moved or renamed afterwards: its launchers find its Python next to them, and it
has no Desktop launchers. `README.txt` in the folder repeats these steps. To remove it, delete the
folder.

To make the zip after a code change, commit, then run this from the repository root on a 64-bit
Windows computer with Git and the Internet (any Python 3.10 or newer):

```
python tools/laptop-setup/build_portable.py --out <folder>
```

It builds from the commit (`--ref` names another one), so uncommitted and git-ignored files never
reach the zip, and writes the zip and its SHA-256 next to it. Before zipping, it checks the folder
for the robot's `secrets.h`, `.env` files, firmware `.bin` images, `lsdata`, run logs, camera frames,
AI instruction files such as `AGENTS.md` and the building computer's folder names (which hold its
user name), and makes no zip if one is there. One build took
25 minutes on a Windows 11 desktop that was busy with other work.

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
python -m unittest tests.tools.test_laptop_setup tests.tools.test_portable_zip
```

Two tests serve a stand-in download on this computer and check that a file other than the pinned
Python is deleted unopened and that an unreachable download stops the setup with a `PROBLEM:` line.
A third builds the setup zip from the committed `HEAD` and checks that `install.py`'s copy step,
run from the unzipped folder, finds every file it copies, and that the zip holds nothing else.
With `HARVEYROBOT_SETUP_E2E=1` a fourth test runs that setup zip from a fresh folder with a scratch
user profile and only Windows' own folders on the PATH,
then runs the Desktop watch launcher against a stand-in camera and reads the page on port 8765. It
downloads about 250 MB and takes about 20 minutes. It has been run on a Windows 11 desktop;
the setup has not yet been run on a second laptop.

For the portable zip, two tests check that the build's content check lets the loop and its packages
through and stops on each file that must not be shared. With `HARVEYROBOT_PORTABLE_E2E=1` a third
test builds the zip (or takes the one `HARVEYROBOT_PORTABLE_ZIP` names), unzips it into a fresh
folder named like a second download (`... (1)`), refuses every network call of the zip's Python to
anything but this computer, and runs the zip's own watch launcher against a stand-in camera. That is
offline as far as Python can tell; the zip has not yet been tried on a laptop with no network at all.
