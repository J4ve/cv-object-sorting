"""Run the robot's control loop, live or on recorded frames. See README.md beside this file.

    python src/robot/run.py replay FRAMES_FOLDER [--policy module:function] [--profile profile.json]
    python src/robot/run.py live [--profile profile.json] [--policy module:function] [--test-id ID] [--no-record] [--open]
    python src/robot/run.py watch [--profile profile.json] [--policy module:function] [--test-id ID] [--no-record] [--beep] [--open]

live and watch serve a page on 127.0.0.1 (profile dashboard_port), with --open open it in this
computer's browser once it serves, save about one picture a
second of what was decided, and one on each change of move, in a folder beside the log, and record
each frame decided from as the camera's own JPEG in another (unless --no-record). watch sends
nothing to the robot, except /beep with --beep. replay runs a recorded folder again as a
SIMULATION and sends nothing. While a policy's newest command asks for a beep (observed "beep"
true), live, and watch with --beep, ask the robot to beep about once a second. Restart on the
page's main dashboard ends the run and starts a new one in the same window, with a new log, from
the profile as saved then.
"""
import argparse
import csv
import datetime
import http.client
import importlib
import json
import os
import queue
import re
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.robot.camera import LatestFrame, MjpegReader, load_recording  # noqa: E402
from src.robot.controller import CAMERA_LOST, DISARMED, FAULT, Controller, hold_still  # noqa: E402
from src.robot.dashboard import NAMED_HOST, ROTATIONS, Dashboard  # noqa: E402
from src.robot.drive import DriveError, Esp32Drive, NoMotionDrive, SwitchDrive  # noqa: E402
from src.robot.events import EventLog  # noqa: E402
from src.robot.phones import PhoneSwap  # noqa: E402
from src.robot.pictures import PictureSaver  # noqa: E402
from src.robot.recorder import RUN_JSON, FrameRecorder  # noqa: E402
from src.robot.uptime import RobotUptime  # noqa: E402

HERE = Path(__file__).resolve().parent
# Provisional: the site logs set the real camera-age and stop-time budgets.
DEFAULTS = {"robot_port": 80, "speed": 150, "stale_ms": 500, "freeze_ms": 1000,
            "command_timeout_ms": 200, "tick_ms": 100, "rotate": 90, "dashboard_port": 8765, "resume_ms": 0}


def load_profile(path, need_addresses):
    profile = dict(DEFAULTS)
    if path:
        profile.update(json.loads(Path(path).read_text(encoding="utf-8-sig")))
    return check_profile(profile, need_addresses)


def check_profile(profile, need_addresses):
    for key, low, high in (("speed", 0, 255), ("stale_ms", 1, 1000), ("freeze_ms", 1, 5000), ("resume_ms", 0, 30000),
                           ("tick_ms", 20, 300), ("command_timeout_ms", 20, 500), ("robot_port", 1, 65535),
                           ("dashboard_port", 0, 65535)):
        if type(profile[key]) is not int or not low <= profile[key] <= high:
            raise ValueError("profile %s must be a whole number from %d to %d" % (key, low, high))
    if type(profile["rotate"]) is not int or profile["rotate"] not in ROTATIONS:
        raise ValueError("profile rotate must be one of %s" % ", ".join(map(str, ROTATIONS)))
    # True asks for both addresses; watch passes just the camera's, as it never reaches the robot.
    keys = ("camera_url", "robot_address") if need_addresses is True else need_addresses or ()
    for key in keys:
        if not profile.get(key) or "<" in profile[key]:
            raise ValueError("profile needs %s" % key)
    return profile


def load_policy(name):
    if not name:
        return hold_still
    module, _, function = name.partition(":")
    sys.path.insert(0, os.getcwd())
    return getattr(importlib.import_module(module), function)


TEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
OUTCOMES = ("pass", "fail", "aborted")
FIRMWARE_TOKEN = re.compile(r"\bfw=([A-Za-z0-9._-]{1,40})")
HEALTH_TIMEOUT_S = 1.5
SIMULATION = "SIMULATION"
CAP_MINUTES = 20  # of frames at the profile's tick: time disarmed or faulted does not use it up
PRIVATE = ("camera_url", "robot_address")  # kept out of anything a run saves: they name machines on a network


RESTART = "restart"  # what live and watch return when the page's Restart ended the run


class ConsoleLines:
    """The console's typed lines, read on a thread of their own so that the page's Restart can end a
    run while the console waits for a line. main keeps one for every run of the window, so no typed
    line is read by a run that has ended. It stops reading after quit: the outcome questions that
    follow read the console themselves."""

    CLOSED, RESTART = object(), object()

    def __init__(self, commands):
        self._lines = queue.Queue()
        threading.Thread(target=self._read, args=(commands,), daemon=True).start()

    def _read(self, commands):
        try:
            for line in commands:
                self._lines.put(line)
                if line.strip().lower() == "quit":
                    break
        finally:
            self._lines.put(self.CLOSED)

    def restart(self):
        self._lines.put(self.RESTART)

    def next(self):
        """The next typed line, RESTART, or CLOSED once the console closed or quit was read."""
        while True:
            try:
                # A wait with no timeout cannot be broken by Ctrl+C on Windows.
                return self._lines.get(timeout=0.25)
            except queue.Empty:
                pass


@dataclass
class RunInfo:
    """What a live or watch run writes about itself: the log's session and outcome lines and run.json."""
    policy_name: str = None
    test_id: str = None
    frames: Path = None        # folder for the recorded frames; None records none
    log_name: str = None
    ask: object = None         # () -> (outcome, note); None asks nobody
    versions: dict = field(default_factory=dict)


def parse_test_id(text):
    if not TEST_ID.fullmatch(text):
        raise argparse.ArgumentTypeError("a test id is 1 to 64 letters, digits, hyphens, underscores or dots")
    return text


def public_profile(profile):
    return {key: value for key, value in profile.items() if key not in PRIVATE}


def robot_firmware(profile):
    """The fw= token of the robot's GET /health, or None. Only the token is kept, never the address."""
    try:
        connection = http.client.HTTPConnection(profile["robot_address"], profile["robot_port"],
                                                timeout=HEALTH_TIMEOUT_S)
        try:
            connection.request("GET", "/health")
            body = connection.getresponse().read(2048).decode("utf-8", "replace")
        finally:
            connection.close()
    except (OSError, http.client.HTTPException):
        return None
    found = FIRMWARE_TOKEN.search(body)
    return found.group(1) if found else None


def versions_of(policy, profile, contact_robot):
    """firmware declared by the profile (and, when the robot is contacted, what it reports), the
    policy's model and the code the loop was installed from."""
    firmware = {"declared": profile.get("firmware")}
    if contact_robot:
        firmware["reported"] = robot_firmware(profile)
    found = {"model": policy.describe() if hasattr(policy, "describe") else None, "firmware": firmware}
    if profile.get("code_version"):
        found["code"] = profile["code_version"]
    return found


def launcher_test_id(read=input, out=None):
    """The id a launcher asked for, in HARVEYROBOT_TEST_ID. One with a refused character, such as a
    space, is asked for again on a console (Enter skips) instead of ending the launch."""
    out = out or sys.stdout
    value = os.environ.get("HARVEYROBOT_TEST_ID", "").strip()
    while value and not TEST_ID.fullmatch(value):
        print("A test id is 1 to 64 letters, digits, hyphens, underscores or dots.", file=out, flush=True)
        if not getattr(sys.stdin, "isatty", lambda: False)():
            return None
        try:
            value = read("Test id for this run (Enter skips): ").strip()
        except (EOFError, KeyboardInterrupt):
            return None
    return value or None


def ask_outcome(read=input, out=sys.stdout):
    """(outcome, note) typed at the console; Enter skips each. A closed console skips both."""
    try:
        while True:
            outcome = read("Outcome of this run (pass, fail or aborted; Enter skips): ").strip().lower()
            if outcome == "" or outcome in OUTCOMES:
                break
            print("Type pass, fail or aborted, or press Enter.", file=out, flush=True)
        note = read("A note about this run (Enter skips): ").strip()
    except (EOFError, KeyboardInterrupt):
        return None, None
    return outcome or None, note or None


class Tally:
    """Counts what the outcome line reports, from the lines the log writes."""

    def __init__(self):
        self.arms = self.stops = 0
        self.faults = {}
        self.arrived = False

    def on_event(self, line):
        if line["event"] == "arm":
            self.arms += 1
        elif line["event"] == "stop" and line.get("reason") in ("operator stop", "dashboard stop"):
            self.stops += 1
        elif line["event"] == "fault":
            self.faults[line["reason"]] = self.faults.get(line["reason"], 0) + 1
        elif line["event"] == "command" and str(line.get("reason", "")).startswith("arrived"):
            self.arrived = True


class Beeper:
    """Asks the robot to beep about once every `every_s` while the newest command's `observed` has
    "beep" true, with the blue light on for as long as the beeping lasts. It sends only /beep and
    /blue, never a move, so watch can use it with the motors off."""

    FRESH_S = 0.5  # a request older than this has lapsed: the loop stopped, or stopped asking

    def __init__(self, address, port, timeout_s, log, clock, state, every_s=1.0):
        self._address, self._port, self._timeout_s = address, port, timeout_s
        self._log, self._clock, self._state, self._every_s = log, clock, state, every_s
        self._asked_at = None
        self._last = None
        self._blue = False  # whether this beeper turned the blue light on; it never touches it otherwise
        self._tried = None
        self._quit = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def on_command(self, frame, line):
        # Runs inside the control step, under the lock a stop waits on: it only notes the request.
        self._asked_at = self._clock() if (line.get("observed") or {}).get("beep") else None

    def start(self):
        self._thread.start()

    def stop(self):
        self._quit.set()
        self._thread.join(2)
        if self._blue:
            self._light(False)

    def _get(self, path):
        conn = http.client.HTTPConnection(self._address, self._port, timeout=self._timeout_s)
        try:
            conn.request("GET", path, headers={"Connection": "close"})
            reply = conn.getresponse()
            return reply.status, reply.read(64).decode("ascii", "replace").strip()
        finally:
            conn.close()

    def _light(self, on):
        # The firmware's /blue switches the light and answers its new state, ON or OFF; a light
        # that was already on before the first switch takes a second one.
        try:
            for _ in range(2):
                status, state = self._get("/blue")
                if status == 200 and state == ("ON" if on else "OFF"):
                    self._blue = on
                    self._log.write("blue", self._state(), light=state)
                    return
            self._log.write("blue_missed", self._state(), reason="answered %s %s" % (status, state[:8]))
        except OSError as error:
            self._log.write("blue_missed", self._state(), reason=type(error).__name__)

    def _run(self):
        while not self._quit.wait(0.05):
            asked, now = self._asked_at, self._clock()
            beeping = asked is not None and now - asked <= self.FRESH_S
            if beeping != self._blue and (self._tried is None or now - self._tried >= 0.5):
                self._tried = now  # a robot that did not answer is asked again, at most twice a second
                self._light(beeping)
            if not beeping or (self._last is not None and now - self._last < self._every_s):
                continue
            self._last = now
            try:
                status, _ = self._get("/beep")
                self._log.write("beep", self._state(), status=status, ms=round((self._clock() - now) * 1000))
            except OSError as error:
                self._log.write("beep_missed", self._state(), reason=type(error).__name__)


def make_controller(camera, drive, policy, log, clock, profile, on_command=None, sleep=time.sleep):
    # A policy that times its own moves must read the loop's clock: a replay runs on the
    # recording's clock, and a frame's arrival time is stamped by it.
    if hasattr(policy, "use_clock"):
        policy.use_clock(clock, sleep)
    return Controller(camera, drive, policy, log, clock, profile["speed"],
                      profile["stale_ms"] / 1000, profile["freeze_ms"] / 1000, on_command, profile["resume_ms"] / 1000)


def replay(recording, policy, stream, profile, segments=None, session=None, lines=None):
    """Drives the controller through the recording on the recording's own clock.

    No connection is opened. `segments` gives each frame's segment: the controller stops and arms
    again where it changes, as the run did, so the policy forgets as it did live, and each row is
    decided at its own time. Without it the recording is one segment on a fixed tick grid, armed
    once: a gap faults as it would live, and when frames return the run resumes within the
    profile's resume_ms, as live does, or stays disarmed to the end.
    `session` adds fields to the session line; each line written is appended to `lines`.
    Returns the controller and the commands that would have been sent.
    """
    now = [recording[0][0]]
    clock = lambda: now[0]
    camera, drive = LatestFrame(), NoMotionDrive()
    log = EventLog(stream, clock, "recording", lines.append if lines is not None else None)
    controller = make_controller(camera, drive, policy, log, clock, profile, sleep=lambda seconds: None)
    tick = profile["tick_ms"] / 1000
    log.write("session", controller.state, mode="replay", frames=len(recording), **(session or {}))
    if segments:
        # A recorded run: its frames came from live ticks about 110 ms apart that drift against the
        # camera's, so a fixed grid would merge two close rows into one decision. One step per row,
        # at the row's own time, gives every recorded frame its own replayed move.
        armed = False
        for index, (t, jpeg) in enumerate(recording):
            if index and segments[index] != segments[index - 1]:
                controller.stop("segment ended")
                armed = False
            now[0] = t
            camera.put(jpeg, t)
            if not armed:
                armed, _ = controller.arm()
            controller.step()
    else:
        index, step, armed = 0, 0, False
        while index < len(recording):
            while index < len(recording) and recording[index][0] <= now[0] + 1e-9:
                camera.put(recording[index][1], recording[index][0])
                index += 1
            controller.recover()
            if not armed:
                armed, _ = controller.arm()
            controller.step()
            step += 1
            now[0] = recording[0][0] + step * tick
    if controller.state != FAULT:
        controller.stop("recording ended")
    return controller, drive.sent


def live(profile, policy, stream, commands=sys.stdin, out=sys.stdout, pictures=None, info=None, profile_path=None,
         open_page=False):
    """`pictures` is the folder for the decided frames; None saves none. `info` is a RunInfo.
    `profile_path` is the file the page's Swap a phone saves addresses to; None saves nothing.
    `open_page` opens the page in this computer's browser once it serves. The page's Watch runs the
    same loop with nothing sent to the robot, until the next Stop."""
    drive = SwitchDrive(Esp32Drive(profile["robot_address"], profile["robot_port"],
                                   profile["command_timeout_ms"] / 1000))
    return serve("live", profile, policy, stream, commands, out, drive, pictures, info, profile_path, beep=True,
                 open_page=open_page)


def watch(profile, policy, stream, commands=sys.stdin, out=sys.stdout, pictures=None, info=None, profile_path=None,
          beep=False, open_page=False):
    """The live camera and policy with no motors: decisions are shown and logged, no move is sent.
    With `beep`, the policy's beep requests go to the robot."""
    return serve("watch", profile, policy, stream, commands, out, NoMotionDrive(), pictures, info, profile_path, beep,
                 open_page)


def serve(mode, profile, policy, stream, commands, out, drive, pictures=None, info=None, profile_path=None,
          beep=False, open_page=False):
    """Returns RESTART when the page's Restart ended the run, None when quit or a closed console did."""
    clock = time.monotonic
    lines = commands if isinstance(commands, ConsoleLines) else ConsoleLines(commands)
    tally = Tally()
    hooks = [tally.on_event]
    versions = versions_of(policy, profile, mode == "live") if info else None
    recorder = None
    if info and info.frames:
        recorder = FrameRecorder(info.frames, cap_frames=CAP_MINUTES * 60_000 // profile["tick_ms"], description={
            "schema": 1, "mode": mode, "policy": info.policy_name, "log": info.log_name,
            "test_id": info.test_id, "profile": public_profile(profile),
            "settings": policy.current_settings() if hasattr(policy, "current_settings") else None,
            "versions": versions, "started_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(
                timespec="seconds")})
        hooks.append(recorder.on_event)

    def show(line):
        for hook in hooks:
            hook(line)
        if line["event"] != "command":
            print("%s [%s] %s %s" % (line["event"], line["state"], line.get("reason", ""),
                                     line.get("result", "")), file=out, flush=True)

    log = EventLog(stream, clock, "laptop_monotonic", show)
    camera = LatestFrame()
    saver = PictureSaver(pictures, profile["rotate"]) if pictures else None
    handlers = [h for h in (saver and saver.on_command, recorder and recorder.on_command) if h]
    beeper = Beeper(profile["robot_address"], profile["robot_port"], profile["command_timeout_ms"] / 1000,
                    log, clock, lambda: controller.state) if beep else None
    if beeper:
        # A live run set to watch sends the robot nothing, beeps included: the beeper sees no request.
        handlers.append(lambda frame, line: beeper.on_command(frame, {} if getattr(drive, "watching", False)
                                                              else line))
    controller = make_controller(camera, drive, policy, log, clock, profile,
                                 (lambda frame, line: [h(frame, line) for h in handlers]) if handlers else None)
    page = Dashboard(camera, controller, clock, profile["rotate"], profile["dashboard_port"], mode,
                     phones=PhoneSwap(profile, profile_path), restart=lines.restart)
    hooks.append(page.on_event)
    # Only a run that already talks to the robot asks it for its uptime: plain watch sends it nothing.
    uptime = RobotUptime(profile["robot_address"], profile["robot_port"], log, clock,
                         lambda: controller.state) if mode == "live" or beep else None
    if uptime:
        hooks.append(lambda line: None if getattr(drive, "watching", False) else uptime.on_event(line))

    def on_link(up, why):
        log.write("camera_up" if up else "camera_lost", controller.state, reason=why)
        if not up:
            controller.fault(CAMERA_LOST)

    reader = MjpegReader(profile["camera_url"], camera, clock, on_link)
    quitting = threading.Event()

    def loop():
        tick = profile["tick_ms"] / 1000
        wait = tick
        # Watch arms itself on the first picture, and again when a camera drop's fault clears to
        # disarmed: with no motors there is nothing to guard. Live stays disarmed until Start or Watch
        # on the page, or arm typed here, unless the controller resumes a short pause itself (profile
        # resume_ms).
        pending_arm = mode == "watch"
        while not quitting.wait(wait):
            began = clock()
            try:
                if controller.recover() == DISARMED and mode == "watch":
                    pending_arm = True
                if pending_arm and camera.latest() is not None:
                    pending_arm = not controller.arm()[0]
                controller.step()
            except Exception as error:  # a dead loop would leave "armed" on screen with nothing driving
                controller.fault("control loop failed: %s" % type(error).__name__)
            # Ticks are paced start to start: the step's own time must not add to the gap
            # between commands, or a healthy loop could outlast the firmware's watchdog.
            wait = max(0.0, tick - (clock() - began))

    session = {"test_id": info.test_id, "versions": versions, "recording": str(info.frames) if recorder else None} \
        if info else {}
    log.write("session", controller.state, mode=mode, pictures=str(pictures) if pictures else None, **session)
    if uptime:
        uptime.read("start")
    page.start()
    print("Page: http://127.0.0.1:%d/" % page.port, file=out, flush=True)
    print("Main dashboard: http://%s:%d/ (links to every page)" % (NAMED_HOST, page.port), file=out, flush=True)
    if open_page:
        # Opened only after page.start(): a browser sent there earlier shows a refused connection.
        webbrowser.open("http://127.0.0.1:%d/" % page.port)
    if saver:
        saver.start()
        print("Pictures: about one a second and one on each change of move (at most 5 a second) while armed,"
              " at most %d, in %s" % (saver.summary()["limit"], pictures), file=out, flush=True)
    if recorder:
        recorder.start()
        print("Recording: every frame decided from, as the camera sent it, for up to %d minutes of frames, in %s"
              % (CAP_MINUTES, info.frames), file=out, flush=True)
    reader.start()
    if beeper:
        beeper.start()
    worker = threading.Thread(target=loop, daemon=True)
    worker.start()
    if mode == "watch":
        print("Watching: %s Type stop to disarm, arm to start again, quit to leave."
              % ("only beeps are sent to the robot." if beeper else "nothing is sent to the robot."),
              file=out, flush=True)
    else:
        print("Disarmed. Start on the page drives the wheels and Watch runs with nothing sent to the robot;"
              " Stop stops either. Here: type arm to start, stop (or just Enter) to stop, quit to leave.",
              file=out, flush=True)
    restarting = False
    try:
        while True:
            line = lines.next()
            if line is ConsoleLines.RESTART:
                restarting = True
                log.write("restart", controller.state, reason="Restart on the main dashboard")
                break
            if line is ConsoleLines.CLOSED:
                break
            word = line.strip().lower()
            if word == "arm":
                # Typed arm in live drives the wheels, even after a Watch run on the page.
                controller.arm(watch=False if controller.watching is not None else None)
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
        if beeper:
            beeper.stop()
        if uptime:
            uptime.finish()
        reader.stop()
        reader.join(5)
        page.stop()
        if saver:
            saver.stop()
            summary = saver.summary()
            said = "saved %d (%d on a change of move) in %s%s%s" % (
                summary["saved"], summary["changes"], summary["folder"],
                ", the cap was reached" if summary["full"] else "",
                ", failed: %s" % summary["error"] if summary["error"] else "")
            log.write("pictures", controller.state, reason=said, **summary)
        if recorder:
            recorder.stop()
            summary = recorder.summary()
            said = "recorded %d frames in %s%s%s%s" % (
                summary["recorded"], summary["folder"],
                ", dropped %d" % summary["dropped"] if summary["dropped"] else "",
                ", stopped: %s" % summary["stopped_because"] if summary["stopped_because"] else "",
                ", failed: %s" % summary["error"] if summary["error"] else "")
            log.write("recording", controller.state, reason=said, **summary)
        if info:
            # A restart is not the end of a test: the questions wait for the quit that ends the window.
            outcome, note = info.ask() if info.ask and not restarting else (None, None)
            log.write("outcome", controller.state, outcome=outcome, note=note, arms=tally.arms,
                      stops=tally.stops, faults=tally.faults, arrived=tally.arrived,
                      frames=recorder.recorded if recorder else None)
    if restarting:
        print("Restarting with the saved settings.", file=out, flush=True)
        return RESTART
    return None


COMPARE_COLUMNS = ("segment", "file", "recorded_n", "recorded_command", "recorded_reason",
                   "replay_command", "replay_reason", "same", "after_first_change")


def read_index(folder):
    """The rows of frames.csv as dicts, [] when the folder has none."""
    index = Path(folder) / "frames.csv"
    if not index.exists():
        return []
    with open(index, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def recorded_moves(path):
    """{log line n: (command, reason)} for the command lines of a recorded run's log."""
    moves = {}
    with open(path, encoding="utf-8") as handle:
        for text in handle:
            line = json.loads(text)
            if line.get("event") == "command":
                moves[line["n"]] = (line["command"], line["reason"])
    return moves


def write_compare(path, rows, moves, lines):
    """Writes the recorded and the replayed move of every frame. Returns {segment: first file that differs} and
    {segment: {before, after, differ}}: rows up to and including the first difference, rows after it, rows that differ.

    A frame's replayed move is the first command made from it. A frame no command came from counts
    as a difference, so a replay that faulted shows where. Once a segment's first difference has
    passed, the replay is no longer on the path the run took (it drives nothing, so the camera
    never moves as the robot's would have), and each later row of that segment says so in
    after_first_change: judge the policy on the rows before it.
    """
    replayed = {}
    for line in lines:
        if line["event"] == "command":
            replayed.setdefault(line["frame_id"], (line["command"], line["reason"]))
    first, counts = {}, {}
    with open(path, "w", newline="", encoding="utf-8") as handle:
        out = csv.writer(handle)
        out.writerow(COMPARE_COLUMNS)
        for number, row in enumerate(rows, 1):
            segment, n = int(row["segment"]), int(row["n"])
            then, now = moves.get(n), replayed.get(number)
            same = "" if then is None else ("yes" if now and now[0] == then[0] else "no")
            after = segment in first
            if same == "no" and not after:
                first[segment] = row["file"]
            count = counts.setdefault(segment, {"before": 0, "after": 0, "differ": 0})
            count["after" if after else "before"] += 1
            count["differ"] += same == "no"
            out.writerow([segment, row["file"], n, *(then or ("", "")), *(now or ("", "")), same,
                          "yes" if after else "no"])
    return first, counts


def source_log(folder, saved):
    """The recorded run's log: named in run.json, else the frames folder's name without -frames."""
    folder = Path(folder).resolve()
    names = [saved.get("log")] if saved and saved.get("log") else []
    if folder.name.endswith("-frames"):
        names.append(folder.name[:-len("-frames")] + ".jsonl")
    for name in names:
        if (folder.parent / name).is_file():
            return folder.parent / name
    return None


def run_replay(args, out=None):
    """A SIMULATION: the recorded frames through the policy and settings the run used, nothing sent."""
    out = out or sys.stdout
    folder = Path(args.frames)
    saved = json.loads((folder / RUN_JSON).read_text(encoding="utf-8")) if (folder / RUN_JSON).exists() else None
    if args.profile:
        profile = load_profile(args.profile, False)
    elif saved:
        profile = check_profile(dict(DEFAULTS, **saved["profile"]), False)
    else:
        profile = load_profile(None, False)
    name = args.policy if args.policy else (saved or {}).get("policy")
    policy = load_policy(name)
    # The saved settings go with the policy that made them: another policy, or a profile given on
    # the command line, reads its own.
    if saved and saved.get("settings") is not None and not args.profile and name == saved.get("policy") \
            and hasattr(policy, "use_settings"):
        policy.use_settings(saved["settings"])
    # A policy that loads a model does it here, before any frame is waiting on it.
    if hasattr(policy, "prepare"):
        policy.prepare(profile, Path(args.profile).resolve().parent if args.profile else HERE)
    recording = load_recording(args.frames, args.fps)
    rows = read_index(folder)
    segmented = bool(rows) and all(row.get("segment") not in (None, "") for row in rows)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = Path(args.log) if args.log else HERE / "logs" / ("replay-%s-%s.jsonl" % (stamp, SIMULATION))
    path.parent.mkdir(parents=True, exist_ok=True)
    session = {"label": SIMULATION, "source_run": folder.resolve().name, "test_id": args.test_id,
               "versions": {"model": policy.describe() if hasattr(policy, "describe") else None},
               "recorded_versions": (saved or {}).get("versions"),
               "policy": name, "recorded_policy": (saved or {}).get("policy")}
    lines = []
    print("%s: replaying %d recorded frames. Nothing is sent to a robot." % (SIMULATION, len(recording)),
          file=out, flush=True)
    with open(path, "x", encoding="utf-8") as stream:
        controller, sent = replay(recording, policy, stream, profile,
                                  [int(row["segment"]) for row in rows] if segmented else None, session, lines)
    moving = sum(command != "S" for command, _ in sent)
    print("%s: replayed %d frames. Nothing was sent to a robot. Commands: %d moving, %d stop."
          % (SIMULATION, len(recording), moving, len(sent) - moving), file=out)
    print("Fault: %s" % controller.fault_reason if controller.fault_reason else "No fault.", file=out)
    print("Log: %s" % path, file=out)
    if segmented:
        recorded = source_log(folder, saved)
        if recorded is None:
            print("No compare file: the recorded run's log is not beside the frames folder.", file=out)
        else:
            compare = path.with_name(path.stem + "-compare.csv")
            first, counts = write_compare(compare, rows, recorded_moves(recorded), lines)
            for segment in sorted(counts):
                c = counts[segment]
                print("Segment %d: %s (%d rows up to and including it, %d after it, %d differ)" % (
                    segment, "the replay first differs at %s" % first[segment] if segment in first
                    else "the replay made the recorded move on every frame", c["before"], c["after"], c["differ"]),
                      file=out)
            print("Compare: %s" % compare, file=out)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("replay", "live", "watch"):
        sub = modes.add_parser(mode)
        sub.add_argument("--policy", help="module:function taking a Frame and returning a Decision")
        sub.add_argument("--profile", default=str(HERE / "profile.json") if mode != "replay" else None)
        sub.add_argument("--log", help="event log file (default: a new file in src/robot/logs)")
        sub.add_argument("--test-id", type=parse_test_id,
                         help="a name for this test, written to the log's session line "
                              "(default: the launchers' answer, in HARVEYROBOT_TEST_ID)")
        if mode != "replay":
            sub.add_argument("--record", action=argparse.BooleanOptionalAction, default=True,
                             help="save each frame decided from, for replay (default: yes; --no-record turns it off)")
            sub.add_argument("--open", action="store_true", help="open the page in this computer's browser once it serves")
    modes.choices["watch"].add_argument("--beep", action="store_true",
                                        help="send the policy's beep requests to the robot (never a move)")
    modes.choices["replay"].add_argument("frames", help="folder of .jpg frames, optionally with frames.csv")
    modes.choices["replay"].add_argument("--fps", type=float, default=10.0, help="frame rate without frames.csv")
    args = parser.parse_args(argv)
    args.test_id = args.test_id or launcher_test_id()
    try:
        if args.mode == "replay":
            return run_replay(args)
        policy = load_policy(args.policy)
        console = None
        open_page = args.open
        run = 0
        while True:
            run += 1
            # Read again at each restart: Restart exists to use the addresses saved on the page.
            profile = load_profile(args.profile, True if args.mode == "live" or args.beep else ("camera_url",))
            # A policy that loads a model does it here, before any frame is waiting on it, and only
            # once: a restart reads its settings again.
            if hasattr(policy, "prepare"):
                policy.prepare(profile, Path(args.profile).resolve().parent if args.profile else HERE)
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            path = Path(args.log) if args.log else HERE / "logs" / ("%s-%s.jsonl" % (args.mode, stamp))
            if args.log and run > 1:
                path = path.with_name("%s-%d%s" % (path.stem, run, path.suffix))
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "x", encoding="utf-8") as stream:
                # The pictures and frames folders share the log's name, so the three sort together.
                ask = ask_outcome if getattr(sys.stdin, "isatty", lambda: False)() else None
                info = RunInfo(args.policy, args.test_id,
                               path.with_name(path.stem + "-frames") if args.record else None, path.name, ask)
                pictures = path.with_name(path.stem + "-pictures")
                # Made once the first log exists, and kept for every restart of this window.
                console = console or ConsoleLines(sys.stdin)
                if args.mode == "live":
                    ended = live(profile, policy, stream, console, sys.stdout, pictures, info, args.profile,
                                 open_page)
                else:
                    ended = watch(profile, policy, stream, console, sys.stdout, pictures, info, args.profile,
                                  args.beep, open_page)
            if ended != RESTART:
                return 0
            # The browser already shows the page, which finds the new run on the same port.
            open_page = False
    except (OSError, ValueError, KeyError, ImportError, AttributeError, DriveError) as error:
        print("Error: %s" % error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
