HarveyRobot loop, portable
==========================

This folder holds the robot loop, its page, Python 3.12.10, CPU PyTorch, Ultralytics and the
YOLO26n model. It needs no Internet, no install and no administrator rights, and it works from
any folder. It sends nothing to the robot until you run the live launcher and type arm.

1. Join this laptop to the same Wi-Fi as the robot and the camera phone.
2. Double-click HarveyRobot-watch.cmd in this folder. It reads the camera and sends nothing to
   the robot. Press Enter to skip the test id.
3. Open http://127.0.0.1:8765/ in a browser: it shows the camera picture and each move as
   "would send". If a phone or its address changed, use that page's "Swap a phone" link.
4. Type quit in the console window to stop.

HarveyRobot-live.cmd can move the wheels. Read tools\robot-loop\README.md first.

Each run's log and pictures stay in src\robot\logs. With Git for Windows installed, they are
also copied to the runs repository after each run.

The camera and robot addresses are in src\robot\profile.json. No password is stored here.
