# cv-object-sorting: Harvs Rover, a Visual Object Sorting Robot

Computer Vision course group project for the **Object Sorting** specialization (Group
Specialization 8). This repository is the group's **Final** submission: a five-class image
classifier for small electronic and workshop items (Boards, Power, Tools, Devices and Cables)
and Harvs Rover, a camera-guided 4WD robot that names the item in its scoop and drives it to
the container sign for that category. The classifier the group built for the Midterm, on the
RealWaste material classes, stays in the repository and is described under
[Midterm work](#midterm-work).

The full write-up is the Final report:
[`docs/Final - Computer Vision Project Report.pdf`](<docs/Final - Computer Vision Project Report.pdf>)
(and its `.docx`). Every result below is taken from it, and it names the file or run log each
result comes from.

## Project Title

Harvs Rover: a Visual Object Sorting Robot (Computer Vision Final Project)

## Group Members

BS Computer Science, Section 4A

- Alba, John Raymond S.
- Bacsain, Jave A.
- Bagaporo, John Louie B.
- Nonato, Francis Gabriel F.
- Palacios, Harvey Lloyd V.
- Prestado, Marc Justin N.

## Assigned Group Project Specialization

**Specialization 8, Visual Object Sorting Robot.** The robot must identify objects from camera
images and route each to the correct category. The Final asks for at least 150 images per class.
The group's dataset has five classes and 5,969 images, at least 192 in every class.

## Project Description

A phone on the robot streams video over Wi-Fi to a laptop. The laptop finds the item and the
container signs in each picture and decides one move at a time, and the robot's ESP32 controller
drives the wheels and sounds a buzzer. The robot drives up to an item, beeps so that a person
places the item in its front scoop, names the item's category with the five-class model, and
drives to the container sign for that category, where it beeps until the item is taken out. The
robot has no arm: a person loads and unloads the scoop.

## System Overview

- **Problem type:** multi-class image classification of the item in the scoop (one item per
  picture). Two detectors support it: YOLO26n (COCO classes) finds objects on the floor and in
  the robot's path, and OpenCV's ArUco detector finds the container signs (markers 20 to 24).
- **Approach:** EfficientNet-B0 pretrained on ImageNet as a fixed feature extractor, followed
  by a five-class linear layer trained on the group's dataset.
- **Robot loop:** SEE -> DECIDE -> ACT on the laptop every 0.1 s. SEE takes the newest picture
  from the phone; DECIDE chooses one command (left, right, forward or stop) with a written
  reason; ACT sends it to the ESP32, which stops the wheels by itself 0.6 s after the last
  command.

## Hardware Used

| Component | Specification / Model | Purpose |
|---|---|---|
| Robot camera | Smartphone running DroidCam, facing forward over the front scoop | Streams video over Wi-Fi to the laptop |
| Processing computer | Laptop with an AMD Ryzen 5 PRO 5650U processor; no graphics card used | Runs the detectors, the five-class model and the decisions; trained the five-class model |
| Robot controller | ESP32 board | Receives the laptop's Wi-Fi commands, drives the motor driver, buzzer and lights, and stops the motors after 0.6 s without a command |
| Motor driver | L298N | Drives the left and right wheel pairs |
| Chassis | 4WD chassis with a front scoop | Carries the camera phone and the item |
| Signals | Buzzer on GPIO23; green, yellow, red and blue lights | Call a person and show the robot's state |
| Power source | Motor battery with a switch | Powers the motors; the switch cuts them by hand |
| Containers | Printed signs with ArUco markers 20 to 24 | Mark the container of each category |
| Network | Shared Wi-Fi network | Connects the phone, the laptop and the ESP32 |

## Software / Tools Used

| Software / Tool | Version | Purpose |
|---|---|---|
| Python | 3.12 | Data preparation, training, evaluation and the robot loop |
| PyTorch | 2.16.0 (processor build) | Image features, training the five-class layer, running the model and the detector |
| torchvision | 0.29.2 | EfficientNet-B0 with ImageNet weights, and the augmentation transforms |
| Ultralytics (YOLO26n) | 8.4.244 | The YOLO26n detector for objects on the floor and in the robot's path |
| OpenCV | 5.1.0 (as recorded in the run logs) | ArUco sign markers (DICT_4X4_50) and the scoop's empty-look check |
| DroidCam | Phone app | Streams the phone's camera to the laptop as MJPEG over Wi-Fi |
| Arduino C++ on the ESP32 | `firmware/HarveyRobot` | Wi-Fi commands, motors, buzzer, lights and the 0.6 s stop |

The PyTorch, torchvision and Ultralytics versions are pinned in `requirements-detector.txt`.

## Computer Vision Methodology

1. Collect the five classes' images from the E-Tadweer Image Dataset, Open Images and Wikimedia
   Commons, index each image by its SHA-256 and a difference hash, and drop exact copies.
2. Group near copies, then split each class's groups about 70/15/15 into training, validation
   and test sets before any augmentation, so no test image has a near copy in training.
3. Resize every image to 224 x 224, convert it to RGB and normalize it with the ImageNet mean
   and standard deviation.
4. Make two changed copies of each training image (random crops, flips, turns, color changes
   and blur).
5. Turn each image into 1,280 features with EfficientNet-B0 (ImageNet weights, kept fixed).
6. Train a five-class linear layer with L-BFGS and class-balanced cross-entropy, choosing the
   weight decay by the mean per-class accuracy on validation (0.01 was chosen).
7. Score the untouched test set once: accuracy, per-class precision, recall and F1, and a
   confusion matrix.
8. On the robot, cut the scoop region out of each new picture, apply the same preprocessing and
   accept a class when it scores at least 0.6 on three pictures in a row.

## Dataset Overview

Full documentation in [`dataset/five-classes/README.md`](dataset/five-classes/README.md). The
photos are not committed; two manifests credit every file with its source page, author and
license. Summary: 5,969 images after exact copies were dropped, from the E-Tadweer Image Dataset
v1 (5,055 images, CC BY 4.0), Open Images V5 (794 tool photos, CC BY 2.0) and Wikimedia Commons
(120 images, per-image open licenses).

| Class | Training | Validation | Test |
|---|---|---|---|
| Boards | 856 | 184 | 184 |
| Power | 1,016 | 218 | 218 |
| Tools | 562 | 121 | 121 |
| Devices | 1,607 | 345 | 345 |
| Cables | 134 | 29 | 29 |
| **Total** | **4,175** | **897** | **897** |

## Model / Algorithm Used

EfficientNet-B0 transfer learning with a five-class linear layer, trained by
`src/training/train_five_class.py` on the laptop's processor in about 3 minutes. The weights
(about 16 MB) and their class order are in `models/five_class/`; see
[`models/five_class/README.md`](models/five_class/README.md).

## System Architecture / Workflow

```
Phone camera (DroidCam, MJPEG over Wi-Fi)
  -> Laptop: newest picture, turned upright
  -> SEE: YOLO26n (objects on the floor and in the path), ArUco (container signs),
          five-class model (the item in the scoop)
  -> DECIDE: one command (L, R, F or S) with a speed and a reason, written to the run log
  -> ACT: Wi-Fi command to the ESP32 -> L298N motor driver -> wheels; buzzer and lights
```

A sorting run has three phases: approach (steer toward the item and beep when close), load (hold
still while a person puts the item in the scoop, then name it) and deliver (drive to the matching
sign, going around objects in the path, and beep until the item is taken out). The Final report's
Figures 1 and 2 draw the architecture and the phases.

## Installation and Setup Instructions

The robot loop and the five-class model use their own virtual environment, kept apart from the
Midterm's TensorFlow environment. With Python 3.12, from the repository root:

```bash
python -m venv .venv-detector
.venv-detector/Scripts/python -m pip install --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple -r requirements-detector.txt
```

(On Linux or macOS the interpreter is `.venv-detector/bin/python`.)
`tools/robot-loop/install.py` sets up the same loop in a folder of its own with desktop
launchers; see [`tools/robot-loop/README.md`](tools/robot-loop/README.md). The ESP32 firmware and
its wiring are in [`firmware/HarveyRobot/README.md`](firmware/HarveyRobot/README.md).

## Instructions for Running the System

1. Copy `src/robot/profile.example.json` to `src/robot/profile.json` and set `camera_url` to the
   phone's video stream and `robot_address` to the robot's address.
2. Check the camera and the decisions with no robot connected:

   ```bash
   .venv-detector/Scripts/python src/robot/run.py watch --policy src.robot.sort_mission:policy
   ```

3. Run on the robot. **This moves the motors:** keep a hand on the motor battery switch.

   ```bash
   .venv-detector/Scripts/python src/robot/run.py live --policy src.robot.sort_mission:policy
   ```

   Open the page the command prints (http://127.0.0.1:8765/) to see the live view with the
   robot's boxes, command and reason, and press Start; Stop stops the robot.

4. To train the five-class model again, put the photos listed in the manifests under
   `data/five-classes/` and run `python src/training/train_five_class.py` in the same
   environment.

Every run writes a log with one line per decision. [`src/robot/README.md`](src/robot/README.md)
covers replaying recorded runs, the profile settings and the safety rules.

## Sample Results

**Five-class model, held-out test set (897 images):** 97.55% accuracy (875 correct), macro F1
0.957, mean per-class accuracy 96.00%. Full numbers are in `results/five_class/results.json`.

| Class | Precision | Recall | F1 |
|---|---|---|---|
| Boards | 0.9944 | 0.9674 | 0.9807 |
| Power | 0.9770 | 0.9725 | 0.9747 |
| Tools | 0.9833 | 0.9752 | 0.9793 |
| Devices | 0.9743 | 0.9884 | 0.9813 |
| Cables | 0.8387 | 0.8966 | 0.8667 |

**Harvs Rover, sixteen logged floor trials on December 18 and 19, 2026** (Final report,
Sections 6.7 and 7.4):

| Measure | Result |
|---|---|
| Reached the target sign | 12 of 14 trials |
| Time from Start to the sign | median 14.5 s (9.7 to 63.9 s) |
| Passed an object in the path | 4 of 4 |
| Named the item in the scoop; named it right | 8 of 8; 7 of 8 |
| Time from Start to the name | 0.7 to 1.4 s (13.7 s in one trial) |
| Approach steered to the intended item | 0 of 2 |
| Found a sign lying flat on the floor | 0 of 1 |

The five-class model names a picture in a median of 62 ms on the laptop's processor, and in the
sort trials the robot's replies over Wi-Fi took a median of 16 ms. Not yet shown on the floor:
the complete sort starting from a loose item, and Test 1 (Figure-8 line tracking), which has a
line-following policy (`src/robot/figure8.py`) that has not been run on the course track.

## Midterm work

For the Midterm the group trained a waste-material classifier on five RealWaste classes
(Cardboard, Glass, Metal, Paper and Plastic) with MobileNetV2 transfer learning. It reached
87.93% test accuracy (408 of 464). Its notebook is
`src/training/Midterm_Object_Sorting_RealWaste.ipynb`
([Colab copy](https://colab.research.google.com/drive/1Uunfl1tFrYVt09Iig5-hYnvL3mn288m5?usp=sharing)),
its model and dataset are documented in [`models/README.md`](models/README.md) and
[`dataset/README.md`](dataset/README.md), and its report is
[`docs/Midterm - Computer Vision Project Report.pdf`](<docs/Midterm - Computer Vision Project Report.pdf>).

Its live demo still runs (TensorFlow, `requirements.txt`):

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python src/vision/app.py
```

Then open http://127.0.0.1:7860. On Windows, clone into a short folder such as
`C:\dev\cv-object-sorting`: the TensorFlow install has very long file paths and fails under a
long folder path. [`src/vision/README.md`](src/vision/README.md) has the details, and
[`docs/remote-demo.md`](docs/remote-demo.md) describes how the Midterm demo was presented over
Google Meet.

## Links to Required Project Materials

- Final report:
  [`docs/Final - Computer Vision Project Report.pdf`](<docs/Final - Computer Vision Project Report.pdf>),
  `docs/Final - Computer Vision Project Report.docx`.
- Midterm report:
  [`docs/Midterm - Computer Vision Project Report.pdf`](<docs/Midterm - Computer Vision Project Report.pdf>),
  `docs/Midterm - Computer Vision Project Report.docx`.
- Datasets: [E-Tadweer Image Dataset v1](https://data.mendeley.com/datasets/bndsgcspbx/1)
  (CC BY 4.0), Open Images V5 (CC BY 2.0) and Wikimedia Commons, credited file by file in
  `dataset/five-classes/`; the Midterm's [RealWaste](https://doi.org/10.24432/C5SS4G) (CC BY 4.0).
- Training: `src/training/train_five_class.py` (Final), and the Midterm notebook above.
- Model documentation: `models/five_class/README.md` (Final), `models/README.md` (Midterm).
- Results: `results/five_class/` (Final), `results/` (Midterm).
- Robot software: `src/robot/` (laptop loop), `firmware/HarveyRobot/` (ESP32).
- Demonstration evidence: [`demonstration/README.md`](demonstration/README.md).
- Demonstration videos (unlisted on YouTube, anyone with the link can watch):
  [Computer vision project: live demo](https://youtu.be/ZUrCctIHvA4), the real-life video of the
  robot on the floor (Figure 6), and
  [Computer vision project: demo 12/19/26](https://youtu.be/ugO6IyqlW0A), the screen recording of
  the laptop's live view (Figure 5).
