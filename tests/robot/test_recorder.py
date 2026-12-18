"""Intent (CVOS-114's approved plan, built as CVOS-115): watch and live runs save each frame the loop
decided from as the camera's own bytes, never delay a command to do it, stop recording (not the run)
at a cap or under 2 GB free, and delete nothing. A recorded folder replays as a SIMULATION that
re-arms per segment and writes a compare file. The log's session line names a test id and versions,
and an outcome line follows the run. Frames come from tests/robot/frames/items.

Timings in these tests were taken on the author's Windows 11 laptop."""
import contextlib
import csv
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from standins import REPO, CameraStandIn, RobotStandIn

from src.robot import run
from src.robot.camera import LatestFrame
from src.robot.controller import Controller, Decision
from src.robot.drive import NoMotionDrive
from src.robot.events import EventLog
from src.robot.recorder import FrameRecorder

ITEMS = [p.read_bytes() for p in sorted((REPO / "tests" / "robot" / "frames" / "items").glob("frame-*.jpg"))]
GB = 1024 ** 3


def wait_for(condition, seconds=10):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.01)


def by_photo(frame):
    """A move that depends on which photo is in view, so a replay can repeat it exactly."""
    return Decision("F" if ITEMS.index(frame.jpeg) % 2 == 0 else "L", "test move")


class Rig:
    """A real controller and recorder on a clock the test moves, with no network."""

    def __init__(self, folder, **recorder):
        self.now = 0.0
        self.camera, self.stream = LatestFrame(), io.StringIO()
        self.log = EventLog(self.stream, lambda: self.now, "laptop_monotonic", lambda line: self.recorder.on_event(line))
        self.recorder = FrameRecorder(folder, {"schema": 1}, **recorder)
        self.recorder.start()
        # freeze_s is large: the test shows one photo for many steps of its own clock.
        self.controller = Controller(self.camera, NoMotionDrive(), by_photo, self.log, lambda: self.now,
                                     150, 0.5, 600.0, self.recorder.on_command)
        self.camera.put(ITEMS[0], self.now)
        self.controller.arm()

    def step(self, photo=0):
        self.camera.put(ITEMS[photo], self.now)
        self.controller.step()
        self.now = round(self.now + 0.1, 4)

    def commands(self):
        lines = [json.loads(line) for line in self.stream.getvalue().splitlines()]
        return [line for line in lines if line["event"] == "command"]


class Recorder(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name) / "run-frames"

    def index(self):
        with open(self.folder / "frames.csv", newline="", encoding="utf-8") as handle:
            return list(csv.DictReader(handle))

    def test_each_decided_frame_is_saved_once_as_the_cameras_bytes_and_segments_rise_at_each_arm(self):
        rig = Rig(self.folder)
        for photo in (0, 1, 2):
            rig.step(photo)
            rig.controller.step()  # a second tick on the same frame: the frame is not saved twice
        rig.controller.stop()
        rig.controller.arm()
        rig.step(3)
        rig.recorder.stop()
        rows = self.index()
        self.assertEqual([r["segment"] for r in rows], ["1", "1", "1", "2"])
        self.assertEqual([r["frame_id"] for r in rows], ["2", "3", "4", "5"])
        commands = {line["n"]: line for line in rig.commands()}
        for row, photo in zip(rows, (0, 1, 2, 3)):
            self.assertEqual((self.folder / row["file"]).read_bytes(), ITEMS[photo])
            self.assertEqual(commands[int(row["n"])]["frame_id"], int(row["frame_id"]))
            self.assertEqual(float(row["t_s"]), commands[int(row["n"])]["frame_t_s"])

    def test_a_blocked_writer_never_delays_a_command_and_what_is_dropped_is_counted(self):
        rig = Rig(self.folder, queue_size=2, write=lambda path, jpeg: (time.sleep(0.3), path.write_bytes(jpeg)))
        longest = 0.0
        for i in range(20):
            began = time.perf_counter()
            rig.step(i % len(ITEMS))
            longest = max(longest, time.perf_counter() - began)
        self.assertLess(longest, 0.05)  # a step takes under 1 ms here; the writer sleeps 300 ms a frame
        rig.recorder.stop()
        self.assertEqual(rig.controller.state, "armed")
        self.assertGreaterEqual(rig.recorder.dropped, 10)
        self.assertEqual(rig.recorder.recorded + rig.recorder.dropped, 20)
        self.assertEqual(len(self.index()), rig.recorder.recorded)
        self.assertEqual(len(list(self.folder.glob("*.jpg"))), rig.recorder.recorded)

    def test_recording_stops_at_the_frame_cap_and_the_run_goes_on(self):
        rig = Rig(self.folder, cap_frames=50)
        for i in range(80):
            rig.step(i % len(ITEMS))
        rig.recorder.stop()
        self.assertEqual(rig.recorder.recorded, 50)
        self.assertEqual(rig.recorder.stopped_because, "frame cap of 50 reached")
        self.assertEqual((rig.controller.state, len(rig.commands())), ("armed", 80))

    def test_time_with_no_frames_decided_does_not_use_up_the_cap(self):
        # 30 s of the clock pass disarmed, with no command: that time costs the cap nothing.
        rig = Rig(self.folder, cap_frames=5)
        rig.controller.stop()
        rig.now += 30
        rig.camera.put(ITEMS[0], rig.now)
        rig.controller.arm()
        for i in range(5):
            rig.step(i)
        rig.recorder.stop()
        self.assertEqual((rig.recorder.recorded, rig.recorder.stopped_because), (5, None))

    def test_recording_stops_under_2_gb_free_and_deletes_nothing(self):
        free = [5 * GB]
        rig = Rig(self.folder, free_space=lambda folder: free[0])
        for i in range(3):
            rig.step(i)
            wait_for(lambda: rig.recorder.recorded == i + 1)
        free[0] = 1 * GB
        for i in range(3):
            rig.step(i)
        rig.recorder.stop()
        self.assertEqual(rig.recorder.recorded, 3)
        self.assertEqual(rig.recorder.stopped_because, "under 2 GB free on the disk")
        self.assertEqual(len(list(self.folder.glob("*.jpg"))), 3)
        self.assertEqual(len(rig.commands()), 6)
        self.assertEqual(rig.controller.state, "armed")


class Runs(unittest.TestCase):
    """A watch run and a live run against the stand-ins, on loopback."""

    def setUp(self):
        self.camera, self.robot = CameraStandIn(photos=ITEMS), RobotStandIn()
        self.addCleanup(self.camera.close)
        self.addCleanup(self.robot.close)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.profile = dict(run.load_profile(None, False), camera_url=self.camera.url, robot_address="127.0.0.1",
                            robot_port=self.robot.port, dashboard_port=0, rotate=180, firmware="9d6999d")

    def commands_in(self, stream):
        return sum('"event": "command"' in line for line in stream.getvalue().splitlines())

    def watch(self, policy=by_photo, steps=None, **info):
        stream = io.StringIO()
        frames = self.folder / "w-frames"

        def typed():
            seen = [6]
            wait_for(lambda: self.commands_in(stream) >= seen[0])
            for step in steps or ():
                yield step
                seen[0] += 6 if step == "arm" else 0  # a stop adds no commands; an arm starts a new segment
                wait_for(lambda: self.commands_in(stream) >= seen[0])
            yield "quit"

        run.watch(self.profile, policy, stream, typed(), io.StringIO(), None,
                  run.RunInfo(info.pop("policy_name", "mod:policy"), frames=frames, log_name="w.jsonl", **info))
        return [json.loads(line) for line in stream.getvalue().splitlines()], frames

    def test_a_watch_run_leaves_its_frames_run_json_and_log_lines_and_contacts_no_robot(self):
        answers = lambda: ("pass", "wheels up looked right")
        lines, frames = self.watch(test_id="T-12", ask=answers, steps=["stop", "arm"])
        with open(frames / "frames.csv", newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        commands = {line["n"]: line for line in lines if line["event"] == "command"}
        self.assertGreaterEqual(len(rows), 6)
        for row in rows:
            self.assertIn((frames / row["file"]).read_bytes(), ITEMS)
            self.assertEqual(commands[int(row["n"])]["frame_id"], int(row["frame_id"]))
        self.assertEqual({r["segment"] for r in rows}, {"1", "2"})
        saved = json.loads((frames / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["policy"], saved["log"], saved["test_id"]), ("mod:policy", "w.jsonl", "T-12"))
        self.assertEqual(saved["profile"]["rotate"], 180)
        self.assertFalse({"camera_url", "robot_address"} & set(saved["profile"]))
        self.assertNotIn("127.0.0.1", json.dumps(saved))
        self.assertEqual(saved["recording"]["recorded"], len(rows))
        session = next(line for line in lines if line["event"] == "session")
        self.assertEqual(session["test_id"], "T-12")
        self.assertEqual(session["versions"], {"model": None, "firmware": {"declared": "9d6999d"}})
        outcome = lines[-1]
        self.assertEqual((outcome["event"], outcome["outcome"], outcome["note"]),
                         ("outcome", "pass", "wheels up looked right"))
        self.assertEqual((outcome["arms"], outcome["stops"], outcome["faults"], outcome["arrived"], outcome["frames"]),
                         (2, 1, {}, False, len(rows)))
        self.assertEqual((self.robot.requests, self.robot.lines), ([], []))

    def test_live_adds_the_firmware_the_robot_reports_and_keeps_no_address(self):
        self.robot.health = "mode=client ip=10.1.2.3 joined=yes rssi=-50 uptime=9s fw=9d6999d"
        stream = io.StringIO()

        def typed():
            wait_for(lambda: '"camera_up"' in stream.getvalue())
            yield "arm"
            wait_for(lambda: self.commands_in(stream) >= 2)

        run.live(self.profile, by_photo, stream, typed(), io.StringIO(), None,
                 run.RunInfo(frames=self.folder / "l-frames", log_name="l.jsonl"))
        session = json.loads(stream.getvalue().splitlines()[0])
        self.assertEqual(session["versions"]["firmware"], {"declared": "9d6999d", "reported": "9d6999d"})
        self.assertNotIn("10.1.2.3", stream.getvalue())
        self.assertNotIn("127.0.0.1", (self.folder / "l-frames" / "run.json").read_text(encoding="utf-8"))

    def test_a_robot_that_reports_no_firmware_leaves_it_null(self):
        stream = io.StringIO()
        run.live(self.profile, by_photo, stream, iter(["quit"]), io.StringIO(), None, run.RunInfo())
        session = json.loads(stream.getvalue().splitlines()[0])
        self.assertEqual(session["versions"]["firmware"], {"declared": "9d6999d", "reported": None})

    def test_main_records_by_default_and_not_with_no_record(self):
        profile = self.folder / "profile.json"
        profile.write_text(json.dumps({"camera_url": self.camera.url, "dashboard_port": 0}), encoding="utf-8")
        for flag, name in (([], "on"), (["--no-record"], "off")):
            log = self.folder / (name + ".jsonl")

            def typed():
                wait_for(lambda: self.commands_in(io.StringIO(log.read_text(encoding="utf-8"))) >= 3)
                yield "quit"

            with mock.patch.object(sys, "stdin", typed()), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run.main(["watch", "--profile", str(profile), "--log", str(log), *flag]), 0)
        self.assertTrue((self.folder / "on-frames" / "frames.csv").exists())
        self.assertFalse((self.folder / "off-frames").exists())

    def test_a_test_id_with_a_space_or_a_quote_is_refused(self):
        for bad in ("a b", 'a"b', "a&b", ""):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                run.main(["watch", "--test-id", bad])


class Outcome(unittest.TestCase):
    def answer(self, *typed):
        replies = iter(typed)
        return run.ask_outcome(lambda prompt: next(replies), io.StringIO())

    def test_pass_fail_and_aborted_are_taken_and_enter_skips(self):
        self.assertEqual(self.answer("Pass", "ok"), ("pass", "ok"))
        self.assertEqual(self.answer("", ""), (None, None))
        self.assertEqual(self.answer("maybe", "aborted", "battery"), ("aborted", "battery"))

    def test_ctrl_c_at_the_prompt_skips_both(self):
        def interrupted(prompt):
            raise KeyboardInterrupt
        self.assertEqual(run.ask_outcome(interrupted, io.StringIO()), (None, None))

    def test_stops_from_the_page_and_the_console_are_both_counted(self):
        tally = run.Tally()
        for reason in ("operator stop", "dashboard stop", "leaving", "recording ended"):
            tally.on_event({"event": "stop", "reason": reason})
        self.assertEqual(tally.stops, 2)

    def test_a_closed_console_skips_both(self):
        def closed(prompt):
            raise EOFError
        self.assertEqual(run.ask_outcome(closed, io.StringIO()), (None, None))


class LauncherTestId(unittest.TestCase):
    def ask(self, env, *typed, console=True):
        replies = iter(typed)
        stdin = mock.Mock(isatty=lambda: console)
        with mock.patch.dict("os.environ", {"HARVEYROBOT_TEST_ID": env}), mock.patch.object(sys, "stdin", stdin):
            return run.launcher_test_id(lambda prompt: next(replies), io.StringIO())

    def test_a_good_launcher_answer_is_used_and_an_empty_one_skips(self):
        self.assertEqual(self.ask("T2-cup.03"), "T2-cup.03")
        self.assertIsNone(self.ask(""))

    def test_a_refused_answer_is_asked_again_on_a_console_not_a_launch_failure(self):
        self.assertEqual(self.ask("T2 cup 03", "T2-cup-03"), "T2-cup-03")
        self.assertIsNone(self.ask("T2 cup 03", ""))
        self.assertIsNone(self.ask("T2 cup 03", "still bad", ""))

    def test_a_refused_answer_with_no_console_skips_the_id_and_the_run_starts(self):
        self.assertIsNone(self.ask("T2 cup 03", console=False))


class Simulation(unittest.TestCase):
    """A hand-made recorded run: two segments of three frames, 5 s apart, with its log."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.frames = self.folder / "watch-1-frames"
        self.frames.mkdir()
        rows = ["file,t_s,frame_id,n,segment"]
        log = []
        for i, (t, segment, move) in enumerate([(0.0, 1, "F"), (0.1, 1, "F"), (0.2, 1, "F"),
                                                (5.0, 2, "F"), (5.1, 2, "L"), (5.2, 2, "L")]):
            name = "%06d.jpg" % (10 + i)
            (self.frames / name).write_bytes(ITEMS[i % len(ITEMS)])
            rows.append("%s,%s,%d,%d,%d" % (name, t, 30 + i, 10 + i, segment))
            log.append({"event": "command", "n": 10 + i, "command": move, "reason": "recorded " + move})
        (self.frames / "frames.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        (self.folder / "watch-1.jsonl").write_text("".join(json.dumps(line) + "\n" for line in log), encoding="utf-8")
        self.saved = {"schema": 1, "policy": "mod:one", "log": "watch-1.jsonl", "settings": {"classes": ["cup"]},
                      "profile": {"rotate": 180, "tick_ms": 100, "speed": 150},
                      "versions": {"model": {"weights": "w.pt"}, "firmware": {"declared": "9d6999d"}}}
        self.write_saved()

    def write_saved(self):
        (self.frames / "run.json").write_text(json.dumps(self.saved), encoding="utf-8")

    class Policy:
        """Replays the moves F, F, L, F, F, L whatever it sees, and notes how it was set up."""

        def __init__(self):
            self.moves = iter("FFLFFL")
            self.profiles, self.settings, self.resets = [], [], 0

        def prepare(self, profile, folder):
            self.profiles.append(profile)

        def use_settings(self, settings):
            self.settings.append(settings)

        def reset(self):
            self.resets += 1

        def describe(self):
            return {"weights": "replay.pt"}

        def __call__(self, frame):
            return Decision(next(self.moves), "replayed")

    def replay(self, *extra, policy=None):
        policy = policy or self.Policy()
        out = io.StringIO()
        self.runs = getattr(self, "runs", 0) + 1
        log = self.folder / ("sim%d.jsonl" % self.runs)
        with mock.patch.object(run, "load_policy", return_value=policy) as loaded, contextlib.redirect_stdout(out):
            code = run.main(["replay", str(self.frames), "--log", str(log), *extra])
        lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        return code, policy, loaded, lines, out.getvalue()

    def test_values_come_from_run_json_and_each_segment_arms_again(self):
        code, policy, loaded, lines, text = self.replay()
        self.assertEqual(code, 0)
        loaded.assert_called_once_with("mod:one")
        self.assertEqual((policy.profiles[0]["rotate"], policy.settings, policy.resets), (180, [{"classes": ["cup"]}], 2))
        session = lines[0]
        self.assertEqual((session["label"], session["source_run"], session["recorded_versions"]["firmware"]),
                         ("SIMULATION", "watch-1-frames", {"declared": "9d6999d"}))
        self.assertEqual(session["versions"], {"model": {"weights": "replay.pt"}})
        self.assertEqual([line["event"] for line in lines if line["event"] in ("arm", "stop")],
                         ["arm", "stop", "arm", "stop"])
        self.assertIn("SIMULATION", text)

    def test_the_compare_file_gives_both_moves_and_marks_rows_after_each_segments_first_change(self):
        code, _, _, _, text = self.replay()
        with open(self.folder / "sim1-compare.csv", newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([(r["segment"], r["recorded_command"], r["replay_command"], r["same"], r["after_first_change"])
                          for r in rows],
                         [("1", "F", "F", "yes", "no"), ("1", "F", "F", "yes", "no"), ("1", "F", "L", "no", "no"),
                          ("2", "F", "F", "yes", "no"), ("2", "L", "F", "no", "no"), ("2", "L", "L", "yes", "yes")])
        self.assertEqual((rows[2]["file"], rows[2]["recorded_n"], rows[2]["recorded_reason"]),
                         ("000012.jpg", "12", "recorded F"))
        self.assertIn("Segment 1: the replay first differs at 000012.jpg "
                      "(3 rows up to and including it, 0 after it, 1 differ)", text)
        self.assertIn("Segment 2: the replay first differs at 000014.jpg "
                      "(2 rows up to and including it, 1 after it, 1 differ)", text)

    def test_a_profile_or_another_policy_given_on_the_command_line_wins(self):
        other = self.folder / "other.json"
        other.write_text(json.dumps({"rotate": 0}), encoding="utf-8")
        _, policy, _, _, _ = self.replay("--profile", str(other))
        self.assertEqual((policy.profiles[0]["rotate"], policy.settings), (0, []))
        _, policy, loaded, _, _ = self.replay("--policy", "mod:two")
        loaded.assert_called_once_with("mod:two")
        self.assertEqual((policy.profiles[0]["rotate"], policy.settings), (180, []))

    def test_the_default_log_name_says_simulation_and_a_folder_without_run_json_still_replays(self):
        (self.frames / "run.json").unlink()
        with mock.patch.object(run, "HERE", self.folder):
            code, policy, loaded, _, _ = self.replay()
        loaded.assert_called_once_with(None)
        self.assertEqual((code, policy.profiles[0]["rotate"]), (0, run.DEFAULTS["rotate"]))

    def test_two_recorded_frames_closer_than_a_tick_each_get_their_own_replayed_move(self):
        # The phone sends a frame every 68 ms; the recorded run's own ticks were about 110 ms apart.
        rows, log = ["file,t_s,frame_id,n,segment"], []
        for i, t in enumerate([0.0, 0.068, 0.136, 0.2, 0.204, 0.272]):
            name = "%06d.jpg" % (20 + i)
            (self.frames / name).write_bytes(ITEMS[i % len(ITEMS)])
            rows.append("%s,%s,%d,%d,1" % (name, t, 50 + i, 20 + i))
            log.append({"event": "command", "n": 20 + i, "command": "FL"[(i % len(ITEMS)) % 2], "reason": "r"})
        (self.frames / "frames.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        (self.folder / "watch-1.jsonl").write_text("".join(json.dumps(x) + "\n" for x in log), encoding="utf-8")
        with mock.patch.object(run, "load_policy", return_value=by_photo), contextlib.redirect_stdout(io.StringIO()):
            run.main(["replay", str(self.frames), "--log", str(self.folder / "close.jsonl")])
        with open(self.folder / "close-compare.csv", newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([(r["recorded_command"], r["replay_command"], r["same"]) for r in rows],
                         [("F", "F", "yes"), ("L", "L", "yes")] * 2 + [("F", "F", "yes")] * 2)

    def test_without_the_recorded_log_there_is_no_compare_file_and_it_says_so(self):
        (self.folder / "watch-1.jsonl").unlink()
        code, _, _, _, text = self.replay()
        self.assertEqual(code, 0)
        self.assertFalse((self.folder / "sim1-compare.csv").exists())
        self.assertIn("No compare file", text)

    def test_the_default_log_is_named_replay_stamp_simulation(self):
        with mock.patch.object(run, "HERE", self.folder), \
                mock.patch.object(run, "load_policy", return_value=self.Policy()), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run.main(["replay", str(self.frames)]), 0)
        names = [p.name for p in (self.folder / "logs").glob("*.jsonl")]
        self.assertEqual(len(names), 1)
        self.assertRegex(names[0], r"replay-\d{8}-\d{6}-\d{6}-SIMULATION\.jsonl")
        self.assertEqual(len(list((self.folder / "logs").glob("*-SIMULATION-compare.csv"))), 1)


class Decision_record(unittest.TestCase):
    def test_the_adr_has_nygard_sections_and_no_em_dash(self):
        text = (REPO / "docs" / "decisions" / "ADR-run-recording.md").read_text(encoding="utf-8")
        for heading in ("Status", "Context", "Decision", "Consequences"):
            self.assertRegex(text, r"(?m)^## %s\b" % heading)
        self.assertNotIn("—", text)
        self.assertNotRegex(text, r"(?m)^\|.*\|\s*$")  # tables are HTML


if __name__ == "__main__":
    unittest.main()
