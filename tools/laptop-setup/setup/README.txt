HarveyRobot laptop setup
========================

This folder sets up the robot loop, its page and the YOLO26n model on a 64-bit Windows laptop.
It needs the Internet during setup, and no administrator rights, Python or Git. It sends nothing
to the robot, flashes nothing and asks for no password.

1. Double-click Install-HarveyRobot.cmd in this folder. It downloads Python, PyTorch,
   Ultralytics and YOLO26n (about 250 MB) into a HarveyRobotLoop folder in your user folder and
   puts two launchers on the Desktop. One run took 17 minutes. If Windows says it protected your
   PC, press More info, then Run anyway.
2. Join this laptop to the same Wi-Fi as the robot and the camera phone.
3. Double-click HarveyRobot-watch.cmd on the Desktop. It reads the camera and sends nothing to
   the robot. Press Enter to skip the test id.
4. Open http://127.0.0.1:8765/ in a browser: it shows the camera picture and each move as
   "would send". If a phone or its address changed, use that page's "Swap a phone" link.
5. Type quit in the console window to stop.

HarveyRobot-live.cmd can move the wheels. Read tools\robot-loop\README.md first.

For a laptop with no Internet, use the portable zip instead. More in tools\laptop-setup\README.md.
