# Camera guess

Shows the trained five-class waste model's top guess and confidence on a few frames from the
robot's phone camera. It is a tool for the robot work planned for the Final project and is not
part of the Midterm deliverable.

It reads only the camera's MJPEG stream (MJPEG: a series of JPEG pictures over one HTTP
connection, as the DroidCam phone app serves it). It never contacts the ESP32 robot board: it
refuses the board's hotspot address `192.168.4.1` and any `/cmd` motor route. It needs no
Internet once installed.

## Install (while online)

Run with Python 3.12 from the repository root:

```
python tools/camera-guess/install.py --dest C:\Users\<you>\Desktop\HarveyRobotCameraGuess --launcher C:\Users\<you>\Desktop\HarveyRobot-camera-guess.cmd
```

This copies the tool, `src/vision/classifier.py` and the model files into the folder, creates a
Python environment there with TensorFlow and Pillow at the versions pinned in
`requirements.txt`, checks that the model loads, and writes a one-line launcher. Keep the folder
path at most 71 characters: with Windows long paths off, TensorFlow's longest files would not fit
otherwise. To install with no Internet, first run `pip download -c requirements.txt tensorflow
pillow -d <wheels>` while online, then add `--find-links <wheels>`.

Inside a clone with a `.venv` set up from `requirements.txt`, the tool also runs in place.

## Run

1. Join the laptop to the robot's Wi-Fi.
2. Open DroidCam on the phone and close any other window showing the camera.
3. Double-click the launcher, or run `python tools/camera-guess/camera_guess.py`.

It loads the model, reads 5 frames from `http://192.168.4.4:4747/video`, one per second, prints
each frame's top guess and confidence, and opens a page with each frame and its guess.

<table>
<tr><th>Option</th><th>Default</th><th>Meaning</th></tr>
<tr><td><code>--url</code></td><td><code>http://192.168.4.4:4747/video</code></td><td>The camera's MJPEG stream</td></tr>
<tr><td><code>--frames</code></td><td>5</td><td>How many frames to keep</td></tr>
<tr><td><code>--every</code></td><td>1</td><td>Seconds between kept frames</td></tr>
<tr><td><code>--out</code></td><td><code>results</code> next to the script</td><td>Where each run's folder goes</td></tr>
<tr><td><code>--no-open</code></td><td>off</td><td>Write the page without opening it</td></tr>
</table>

The model always answers with one of its five classes, even when a frame shows none of them.

## Results

Each run writes a folder named by its date and time under `results/`, which git ignores, holding
`frame-1.jpg` to `frame-5.jpg` and `guesses.html`. The frames show whatever the camera saw.

## Test

```
python -m unittest tests.tools.test_camera_guess
```

Serves real sample pictures as a stand-in camera stream on this computer and checks that each
frame arrives whole and that the robot board's motor route is refused. It needs no TensorFlow.
For a run by hand without the phone, start the stand-in with
`python -m tests.tools.standin_camera <folder of .jpg files> --port 4747` and run the tool with
`--url http://127.0.0.1:4747/video`.
