"""Run the robot's control loop, live or on recorded frames. See README.md beside this file.

    python src/robot/run.py replay FRAMES_FOLDER [--policy module:function]
    python src/robot/run.py live [--profile profile.json] [--policy module:function]
"""
import argparse
import datetime
import importlib
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.robot.camera import LatestFrame, MjpegReader, load_recording  # noqa: E402
from src.robot.controller import FAULT, Controller, hold_still  # noqa: E402
from src.robot.drive import WATCHDOG_MS, DriveError, Esp32Drive, NoMotionDrive  # noqa: E402
from src.robot.events import EventLog  # noqa: E402

HERE = Path(__file__).resolve().parent
# Provisional: the site logs set the real camera-age and stop-time budgets.
DEFAULTS = {"robot_port": 80, "speed": 150, "stale_ms": 500, "freeze_ms": 1000,
            "command_timeout_ms": 300, "tick_ms": 100}


def load_profile(path, need_addresses):
    profile = dict(DEFAULTS)
    if path:
        profile.update(json.loads(Path(path).read_text(encoding="utf-8-sig")))
    for key, low, high in (("speed", 0, 255), ("stale_ms", 1, 1000), ("freeze_ms", 1, 5000),
                           ("tick_ms", 20, 300), ("command_timeout_ms", 20, 500), ("robot_port", 1, 65535)):
        if type(profile[key]) is not int or not low <= profile[key] <= high:
            raise ValueError("profile %s must be a whole number from %d to %d" % (key, low, high))
    # A healthy loop must resend before the firmware's watchdog runs out.
    if profile["tick_ms"] + profile["command_timeout_ms"] >= WATCHDOG_MS:
        raise ValueError("profile tick_ms plus command_timeout_ms must stay under %d" % WATCHDOG_MS)
    if need_addresses:
        for key in ("camera_url", "robot_address"):
            if not profile.get(key) or "<" in profile[key]:
                raise ValueError("profile needs %s" % key)
    return profile


def load_policy(name):
    if not name:
        return hold_still
    module, _, function = name.partition(":")
    sys.path.insert(0, os.getcwd())
    return getattr(importlib.import_module(module), function)


def make_controller(camera, drive, policy, log, clock, profile):
    return Controller(camera, drive, policy, log, clock, profile["speed"],
                      profile["stale_ms"] / 1000, profile["freeze_ms"] / 1000)


def replay(recording, policy, stream, profile):
    """Drives the controller through the recording on the recording's own clock.

    No connection is opened. It arms once; a fault stays latched to the end.
    Returns the controller and the commands that would have been sent.
    """
    now = [recording[0][0]]
    clock = lambda: now[0]
    camera, drive = LatestFrame(), NoMotionDrive()
    log = EventLog(stream, clock, "recording")
    controller = make_controller(camera, drive, policy, log, clock, profile)
    tick = profile["tick_ms"] / 1000
    log.write("session", controller.state, mode="replay", frames=len(recording))
    index, armed, step = 0, False, 0
    while index < len(recording):
        while index < len(recording) and recording[index][0] <= now[0] + 1e-9:
            camera.put(recording[index][1], recording[index][0])
            index += 1
        if not armed:
            armed, _ = controller.arm()
        controller.step()
        step += 1
        now[0] = recording[0][0] + step * tick
    if controller.state != FAULT:
        controller.stop("recording ended")
    return controller, drive.sent


def live(profile, policy, stream, commands=sys.stdin, out=sys.stdout):
    clock = time.monotonic

    def show(line):
        if line["event"] != "command":
            print("%s [%s] %s %s" % (line["event"], line["state"], line.get("reason", ""),
                                     line.get("result", "")), file=out, flush=True)

    log = EventLog(stream, clock, "laptop_monotonic", show)
    camera = LatestFrame()
    drive = Esp32Drive(profile["robot_address"], profile["robot_port"], profile["command_timeout_ms"] / 1000)
    controller = make_controller(camera, drive, policy, log, clock, profile)

    def on_link(up, why):
        log.write("camera_up" if up else "camera_lost", controller.state, reason=why)
        if not up:
            controller.fault("camera lost")

    reader = MjpegReader(profile["camera_url"], camera, clock, on_link)
    quitting = threading.Event()

    def loop():
        tick = profile["tick_ms"] / 1000
        wait = tick
        while not quitting.wait(wait):
            began = clock()
            try:
                controller.step()
            except Exception as error:  # a dead loop would leave "armed" on screen with nothing driving
                controller.fault("control loop failed: %s" % type(error).__name__)
            # Ticks are paced start to start: the step's own time must not add to the gap
            # between commands, or a healthy loop could outlast the firmware's watchdog.
            wait = max(0.0, tick - (clock() - began))

    log.write("session", controller.state, mode="live")
    reader.start()
    worker = threading.Thread(target=loop, daemon=True)
    worker.start()
    print("Disarmed. Type arm to start, stop (or just Enter) to stop, quit to leave.", file=out, flush=True)
    try:
        for line in commands:
            word = line.strip().lower()
            if word == "arm":
                controller.arm()
            elif word in ("", "stop"):
                controller.stop()
            elif word == "quit":
                break
            else:
                print("Commands: arm, stop, quit", file=out, flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        quitting.set()
        worker.join()
        controller.stop("leaving")
        reader.stop()
        reader.join(5)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("replay", "live"):
        sub = modes.add_parser(mode)
        sub.add_argument("--policy", help="module:function taking a Frame and returning a Decision")
        sub.add_argument("--profile", default=str(HERE / "profile.json") if mode == "live" else None)
        sub.add_argument("--log", help="event log file (default: a new file in src/robot/logs)")
    modes.choices["replay"].add_argument("frames", help="folder of .jpg frames, optionally with frames.csv")
    modes.choices["replay"].add_argument("--fps", type=float, default=10.0, help="frame rate without frames.csv")
    args = parser.parse_args(argv)
    try:
        profile = load_profile(args.profile, args.mode == "live")
        policy = load_policy(args.policy)
        recording = load_recording(args.frames, args.fps) if args.mode == "replay" else None
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        path = Path(args.log) if args.log else HERE / "logs" / ("%s-%s.jsonl" % (args.mode, stamp))
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "x", encoding="utf-8") as stream:
            if args.mode == "live":
                live(profile, policy, stream)
                return 0
            controller, sent = replay(recording, policy, stream, profile)
    except (OSError, ValueError, KeyError, ImportError, AttributeError, DriveError) as error:
        print("Error: %s" % error, file=sys.stderr)
        return 2
    moving = sum(command != "S" for command, _ in sent)
    print("Replayed %d frames. Nothing was sent to a robot. Commands: %d moving, %d stop."
          % (len(recording), moving, len(sent) - moving))
    print("Fault: %s" % controller.fault_reason if controller.fault_reason else "No fault.")
    print("Log: %s" % path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
