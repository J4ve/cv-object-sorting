# HarveyRobot firmware (prototype, ESP32)

Wi-Fi web controller for the robot's 4WD motor driver. It belongs to the robot work
planned for the Final project and is not part of the Midterm deliverable.

- `HarveyRobot.ino` serves the control page and the `/cmd` endpoint, with a 600 ms watchdog.
- `StartBoost.h` drives full power for `BOOST_MS` when a motor starts from rest or changes
  direction, then the requested speed. The values are untested on the robot.
- `secrets.h` is not committed. Copy `secrets.example.h` to `secrets.h` and set the Wi-Fi password.

Host test (needs only a C++17 compiler, no robot): `sh tests/firmware/run.sh`.
Board for compiling: "ESP32 Dev Module" (`esp32:esp32:esp32`).
