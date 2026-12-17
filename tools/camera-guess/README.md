# Camera guess

Shows the trained five-class waste model's top guess and confidence on a few frames from the
robot's phone camera, with a box around each item found on a frame, the model's guess for each
item, and the largest item picked. It is a tool for the robot work planned for the Final project and is not
part of the Midterm deliverable.

It reads only the camera's MJPEG stream (MJPEG: a series of JPEG pictures over one HTTP
connection, as the DroidCam phone app serves it). It never contacts the ESP32 robot board: it
refuses the board's hotspot address `192.168.4.1` and any `/cmd` motor route. It needs no
Internet once installed.

DroidCam sends a landscape picture. The tool turns each frame a quarter turn clockwise to
portrait before it looks for items and asks the model, and saves the frame that way. It always
turns, so a phone set to send portrait pictures would come out landscape.

## Install (while online)

Run with Python 3.12 from the repository root:

```
python tools/camera-guess/install.py --dest C:\Users\<you>\Desktop\HarveyRobotCameraGuess --launcher C:\Users\<you>\Desktop\HarveyRobot-camera-guess.cmd
```

This copies the tool, `src/vision/classifier.py` and the model files into the folder, creates a
Python environment there with TensorFlow, Pillow and OpenCV at the versions pinned in
`requirements.txt`, checks that the model loads, and writes a one-line launcher. Keep the folder
path at most 71 characters: with Windows long paths off, TensorFlow's longest files would not fit
otherwise. To install with no Internet, first run `pip download -c requirements.txt tensorflow
pillow opencv-python-headless -d <wheels>` while online, then add `--find-links <wheels>`.

Inside a clone with a `.venv` set up from `requirements.txt`, the tool also runs in place.

## Run

1. Join the laptop and the camera phone to the same Wi-Fi, such as a phone hotspot with mobile
   data off, or the robot's own HarveyRobot Wi-Fi.
2. Open DroidCam on the phone and close any other window showing the camera.
3. Double-click the launcher. It asks for the IP address DroidCam shows; Enter alone reuses the
   last address that gave pictures, or `10.131.59.191` (the camera phone's address on the
   group's phone hotspot) the first time.

It loads the model, reads 5 frames from `http://<address>:4747/video`, one per second, prints
each frame's picked item and guesses, and opens a page with each frame, its boxes and guesses. Run
without the launcher, `python tools/camera-guess/camera_guess.py` reads `--url` without asking.

<table>
<tr><th>Option</th><th>Default</th><th>Meaning</th></tr>
<tr><td><code>--url</code></td><td><code>http://10.131.59.191:4747/video</code></td><td>The camera's MJPEG stream</td></tr>
<tr><td><code>--ask</code></td><td>off (the launcher turns it on)</td><td>Ask for the camera's IP address first, offering the last one that worked, kept in <code>camera-address.txt</code></td></tr>
<tr><td><code>--frames</code></td><td>5</td><td>How many frames to keep</td></tr>
<tr><td><code>--every</code></td><td>1</td><td>Seconds between kept frames</td></tr>
<tr><td><code>--out</code></td><td><code>results</code> next to the script</td><td>Where each run's folder goes</td></tr>
<tr><td><code>--no-open</code></td><td>off</td><td>Write the page without opening it</td></tr>
</table>

The model always answers with one of its five classes, even when a frame shows none of them.

## Item boxes

`item_finder.py` is a copy of the item-finding part of `src/robot/sorting_vision.py`, from the
robot sorting code that is not merged yet; once it is, the tool should import it instead. It
marks as an item each patch that differs from the picture's typical (median) color, taken to be
the floor, and skips the bottom middle of the picture, where the robot's scoop shows. Patches
smaller than 0.8% or larger than 60% of the picture are not items.

On each frame the page draws every item's box, tagged with the model's guess for a square cut
around that item alone. The box with the largest area is the picked item, drawn in magenta; the
others are cyan. Below each frame it repeats the picked item's guess and gives the guess for the
whole frame. The finder works best when most of the picture is
plain floor: when something covers half the lens, the uncovered floor itself can show up as an
item.

## Results

Each run writes a folder named by its date and time under `results/`, which git ignores. It
always holds `run-log.txt`, the run's screen text plus the details of any failure; a run that
got pictures adds `frame-1.jpg` to `frame-5.jpg` and `guesses.html`. The frames show whatever the
camera saw, turned to portrait. The launcher sends TensorFlow's start-up notices to `results/last-run-messages.txt`
instead of the window, and every failure prints a line starting with `PROBLEM:`.

## Test

```
python -m unittest tests.tools.test_camera_guess
```

Serves real sample pictures as a stand-in camera stream on this computer and checks that each
frame arrives whole, that a typed camera address becomes its stream address with or without its
port, that any failure prints a PROBLEM line, that the robot board's motor route is refused, that
each frame is turned clockwise to portrait before items are found and guessed, and that the page
labels every box and colors the picked one apart. It needs OpenCV from `requirements.txt` but no
TensorFlow.
`python -m unittest tests.tools.test_item_finder` checks the item finder on a sample photo and
needs OpenCV from `requirements.txt`.
For a run by hand without the phone, start the stand-in with
`python -m tests.tools.standin_camera <folder of .jpg files> --port 4747` and run the tool with
`--url http://127.0.0.1:4747/video`.
