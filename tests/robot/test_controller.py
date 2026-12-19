"""Intent (the task's goal for the shared controller): start disarmed, gate motion behind one
authority, never act on stale or frozen video, latch faults, re-arm only on purpose.
Later ask: ride out short camera drops, clearing their fault when video returns without
ever arming or sending a move by itself.
Later ask (catch-up): one late robot reply no longer faults the loop, which sends the newest
decision next; two in a row still fault, stop and need arm.
Later ask (the robot's owner, after floor runs ended on short camera pauses): a short camera pause
holds the wheels and the run resumes when fresh pictures return, keeping the stop on the pause
itself and resuming only within a bounded wait."""
import io
import json
import unittest

from standins import PHOTOS, RobotStandIn

from src.robot.camera import LatestFrame
from src.robot.controller import Controller, Decision
from src.robot.drive import DriveError, Esp32Drive, NoMotionDrive, NoReply
from src.robot.events import EventLog


class Rig:
    def __init__(self, resume_s=0.0):
        self.now = 100.0
        self.camera = LatestFrame()
        self.drive = NoMotionDrive()
        self.stream = io.StringIO()
        self.frames = 0
        self.policy = lambda frame: Decision("F", "test drive")
        self.resets = 0
        log = EventLog(self.stream, lambda: self.now, "recording")
        self.controller = Controller(self.camera, self.drive, Policy(self), log,
                                     lambda: self.now, speed=150, stale_s=0.5, freeze_s=1.0, resume_s=resume_s)

    def see(self):
        self.camera.put(PHOTOS[self.frames % len(PHOTOS)], self.now)
        self.frames += 1

    def armed(self):
        self.see()
        assert self.controller.arm() == (True, "armed")
        self.drive.sent.clear()
        return self

    def events(self):
        return [json.loads(line) for line in self.stream.getvalue().splitlines()]


class Policy:
    """The rig's current policy, counting the resets an arm asks of a policy that remembers."""

    def __init__(self, rig):
        self._rig = rig

    def __call__(self, frame):
        return self._rig.policy(frame)

    def reset(self):
        self._rig.resets += 1


class Arming(unittest.TestCase):
    def test_starts_disarmed_and_sends_nothing(self):
        rig = Rig()
        rig.see()
        rig.controller.step()
        self.assertEqual(rig.controller.state, "disarmed")
        self.assertEqual(rig.drive.sent, [])

    def test_arm_refused_without_a_fresh_picture(self):
        rig = Rig()
        self.assertEqual(rig.controller.arm(), (False, "no video yet"))
        rig.see()
        rig.now += 0.6
        self.assertEqual(rig.controller.arm(), (False, "video stale"))
        self.assertEqual(rig.drive.sent, [])

    def test_arm_refused_when_the_robot_does_not_answer_a_stop(self):
        rig = Rig()
        rig.see()

        def refuse(command, speed):
            raise DriveError("no reply from the robot")

        rig.drive.send = refuse
        self.assertEqual(rig.controller.arm(), (False, "no reply from the robot"))
        self.assertEqual(rig.controller.state, "disarmed")


class Driving(unittest.TestCase):
    def test_fresh_frame_drives_and_is_logged_with_its_age(self):
        rig = Rig().armed()
        rig.now += 0.2
        rig.controller.step()
        self.assertEqual(rig.drive.sent, [("F", 150)])
        line = rig.events()[-1]
        self.assertEqual((line["event"], line["command"], line["speed"], line["frame_id"],
                          line["frame_age_ms"], line["reason"], line["t_s"], line["clock"]),
                         ("command", "F", 150, 1, 200, "test drive", 100.2, "recording"))

    def test_what_the_policy_saw_is_logged_with_its_command(self):
        rig = Rig().armed()
        seen = {"line_offset": -0.25, "box": [12, 40, 96, 80]}
        rig.policy = lambda frame: Decision("L", "line left", observed=seen)
        rig.controller.step()
        self.assertEqual(rig.events()[-1]["observed"], {"line_offset": -0.25, "box": [12, 40, 96, 80]})

    def test_an_observation_that_cannot_be_logged_faults_before_any_drive(self):
        for observed in ([1, 2], {"offset": float("nan")}, {"frame": b"jpeg"}):
            rig = Rig().armed()
            rig.policy = lambda frame: Decision("F", "bad", observed=observed)
            rig.controller.step()
            self.assertEqual(rig.controller.state, "fault", observed)
            self.assertEqual(rig.drive.sent, [("S", 0)], observed)

    def test_stale_video_stops_once_and_stays_latched_until_stop_then_arm(self):
        rig = Rig().armed()
        rig.now += 0.6
        rig.controller.step()
        self.assertEqual((rig.controller.state, rig.controller.fault_reason), ("fault", "video stale"))
        for _ in range(3):
            rig.see()
            rig.controller.step()
        self.assertEqual(rig.drive.sent, [("S", 0)])
        self.assertEqual(rig.controller.arm(), (False, "fault: stop first"))
        rig.controller.stop()
        self.assertEqual(rig.controller.arm(), (True, "armed"))
        rig.controller.step()
        self.assertEqual(rig.drive.sent[-1], ("F", 150))

    def test_the_same_picture_for_over_a_second_is_a_frozen_fault(self):
        rig = Rig()
        rig.camera.put(PHOTOS[0], rig.now)
        rig.controller.arm()
        for _ in range(12):
            rig.now += 0.1
            rig.camera.put(PHOTOS[0], rig.now)
            rig.controller.step()
        self.assertEqual(rig.controller.fault_reason, "video frozen")
        self.assertEqual(rig.drive.sent[-1], ("S", 0))

    def test_a_decision_made_before_a_stop_is_never_sent(self):
        rig = Rig().armed()

        def stopped_while_deciding(frame):
            rig.controller.stop()
            return Decision("F", "late")

        rig.policy = stopped_while_deciding
        rig.controller.step()
        self.assertEqual(rig.drive.sent, [("S", 0)])

    def test_a_frame_that_aged_while_the_policy_ran_does_not_drive(self):
        rig = Rig().armed()

        def slow(frame):
            rig.now += 0.6
            return Decision("F", "slow")

        rig.policy = slow
        rig.controller.step()
        self.assertEqual(rig.controller.fault_reason, "video stale")
        self.assertEqual(rig.drive.sent, [("S", 0)])

    def test_a_broken_policy_faults(self):
        def crash(frame):
            raise RuntimeError("vision bug")

        for policy in (crash, lambda f: None, lambda f: Decision("X", "bad"),
                       lambda f: Decision("F", "too fast", 200), lambda f: Decision("F", "float", 100.0)):
            rig = Rig().armed()
            rig.policy = policy
            rig.controller.step()
            self.assertEqual(rig.controller.state, "fault")
            self.assertEqual(rig.drive.sent, [("S", 0)])

    def test_a_failed_send_faults_without_retrying_the_command(self):
        rig = Rig().armed()
        attempts = []

        def fail(command, speed):
            attempts.append(command)
            raise DriveError("no reply from the robot")

        rig.drive.send = fail
        rig.controller.step()
        rig.controller.step()
        self.assertEqual(attempts, ["F", "S"])
        self.assertEqual(rig.controller.state, "fault")



class CatchUp(unittest.TestCase):
    def late(self, rig, misses):
        """Replaces the send: each non-stop command fails late where the next entry is True."""
        outcomes = list(misses)
        sent = []

        def send(command, speed):
            sent.append(command)
            if command != "S" and outcomes.pop(0):
                raise NoReply("no reply from the robot (TimeoutError)")

        rig.drive.send = send
        return sent

    def tick(self, rig):
        rig.now += 0.1
        rig.see()
        rig.controller.step()

    def test_one_late_reply_keeps_the_loop_going_and_logs_the_miss(self):
        rig = Rig().armed()
        sent = self.late(rig, [True, False])
        self.tick(rig)
        self.assertEqual(rig.controller.state, "armed")
        miss = [e for e in rig.events() if e["event"] == "reply_missed"]
        self.assertEqual([(e["misses"], e["command"], e["state"]) for e in miss], [(1, "F", "armed")])
        self.tick(rig)
        self.assertEqual(rig.controller.state, "armed")
        self.assertEqual(sent, ["F", "F"])

    def test_the_next_tick_sends_the_newest_decision_not_the_missed_command(self):
        rig = Rig().armed()
        sent = self.late(rig, [True, False])
        rig.policy = lambda frame: Decision("L", "turn")
        self.tick(rig)
        rig.policy = lambda frame: Decision("R", "target moved")
        self.tick(rig)
        self.assertEqual(sent, ["L", "R"])
        self.assertEqual([e["command"] for e in rig.events() if e["event"] == "command"], ["R"])

    def test_many_late_replies_in_a_row_never_fault_and_each_send_the_newest_decision(self):
        # The captain's ask: long delays are fine as long as camera and movement stay together.
        # The rerun that faulted twice had two late replies in a row.
        rig = Rig().armed()
        sent = self.late(rig, [True] * 12 + [False])
        commands = ["F", "L", "R", "F"] * 3 + ["B"]
        for command in commands:
            rig.policy = lambda frame, c=command: Decision(c, "newest")
            self.tick(rig)
        self.assertEqual((rig.controller.state, rig.controller.fault_reason), ("armed", None))
        self.assertEqual(sent, commands)
        self.assertNotIn("S", sent)
        misses = [e["misses"] for e in rig.events() if e["event"] == "reply_missed"]
        self.assertEqual(misses, list(range(1, 13)))
        self.assertEqual([e["event"] for e in rig.events() if e["event"] in ("fault", "reply_back")], ["reply_back"])
        self.assertEqual(rig.controller.reply_misses, 0)

    def test_stop_and_a_new_arm_still_work_in_the_middle_of_an_outage(self):
        rig = Rig().armed()
        sent = self.late(rig, [True] * 5)
        for _ in range(5):
            self.tick(rig)
        self.assertEqual(rig.controller.reply_misses, 5)
        self.assertTrue(rig.controller.stop("operator"))
        self.assertEqual((rig.controller.state, rig.controller.reply_misses), ("disarmed", 0))
        self.assertEqual(sent[-1], "S")
        rig.see()
        self.assertEqual(rig.controller.arm(), (True, "armed"))

    def test_a_late_reply_does_not_hide_a_stale_camera(self):
        rig = Rig().armed()
        self.late(rig, [True] * 3)
        self.tick(rig)
        rig.now += 0.6
        rig.controller.step()
        self.assertEqual((rig.controller.state, rig.controller.fault_reason), ("fault", "video stale"))

    def test_a_good_reply_between_two_late_ones_resets_the_count(self):
        rig = Rig().armed()
        sent = self.late(rig, [True, False, True, False])
        for _ in range(4):
            self.tick(rig)
        self.assertEqual(rig.controller.state, "armed")
        self.assertEqual(sent, ["F"] * 4)

    def test_a_miss_before_a_stop_is_forgotten_by_the_next_arm(self):
        rig = Rig().armed()
        self.late(rig, [True])
        self.tick(rig)
        rig.controller.stop()
        rig.see()
        self.assertEqual(rig.controller.arm(), (True, "armed"))
        self.late(rig, [True])
        self.tick(rig)
        self.assertEqual(rig.controller.state, "armed")

    def test_a_wrong_reply_is_not_a_late_one_and_faults_at_once(self):
        rig = Rig().armed()

        def send(command, speed):
            if command != "S":
                raise DriveError("unexpected reply from the robot (HTTP 404)")

        rig.drive.send = send
        self.tick(rig)
        self.assertEqual(rig.controller.state, "fault")

    def test_a_reply_that_the_robot_stand_in_sends_2_s_late_is_ridden_out(self):
        robot = RobotStandIn()
        self.addCleanup(robot.close)
        rig = Rig().armed()
        rig.controller._drive = Esp32Drive("127.0.0.1", robot.port, 0.2)
        robot.stall_request = 2
        for _ in range(3):
            self.tick(rig)
        self.assertEqual(rig.controller.state, "armed")
        self.assertEqual(robot.paths(), ["/cmd?d=F&s=150"] * 3)
        self.assertEqual([e["event"] for e in rig.events()].count("reply_missed"), 1)


class Recovery(unittest.TestCase):
    def test_a_stale_video_fault_ends_disarmed_once_a_fresh_picture_is_back(self):
        rig = Rig().armed()
        rig.now += 0.6
        rig.controller.step()
        self.assertFalse(rig.controller.recover())
        self.assertEqual(rig.controller.state, "fault")
        rig.see()
        self.assertTrue(rig.controller.recover())
        self.assertEqual((rig.controller.state, rig.controller.fault_reason), ("disarmed", None))
        line = rig.events()[-1]
        self.assertEqual((line["event"], line["state"], line["reason"]),
                         ("fault_cleared", "disarmed", "video back after video stale"))
        rig.controller.step()
        self.assertEqual(rig.drive.sent, [("S", 0)])  # the fault's own stop, and nothing since
        self.assertEqual(rig.controller.arm(), (True, "armed"))

    def test_a_lost_stream_ends_only_when_pictures_arrive_again(self):
        rig = Rig().armed()
        rig.camera.drop()
        rig.controller.fault("camera lost")
        self.assertFalse(rig.controller.recover())
        rig.see()
        self.assertTrue(rig.controller.recover())
        self.assertEqual(rig.controller.state, "disarmed")

    def test_faults_that_are_not_a_camera_drop_stay_latched_with_fresh_video(self):
        def crash(frame):
            raise RuntimeError("vision bug")

        def refuse(command, speed):
            raise DriveError("no reply from the robot")

        # Even with a resume window: only a camera drop resumes.
        frozen = Rig(resume_s=5.0)
        frozen.camera.put(PHOTOS[0], frozen.now)
        frozen.controller.arm()
        for _ in range(12):
            frozen.now += 0.1
            frozen.camera.put(PHOTOS[0], frozen.now)
            frozen.controller.step()
        broken = Rig(resume_s=5.0).armed()
        broken.policy = crash
        broken.controller.step()
        unanswered = Rig(resume_s=5.0).armed()
        unanswered.drive.send = refuse
        unanswered.controller.step()
        for rig, reason in ((frozen, "video frozen"), (broken, "policy failed: RuntimeError"),
                            (unanswered, "no reply from the robot")):
            self.assertEqual(rig.controller.fault_reason, reason)
            rig.camera.put(PHOTOS[1], rig.now)
            self.assertFalse(rig.controller.recover(), reason)
            self.assertEqual(rig.controller.state, "fault", reason)


class Resume(unittest.TestCase):
    """The pauses measured on the floor: test 1's third run lost the camera for 6.8 s, and 155 of the
    168 camera pauses logged in the test runs up to its fourth run lasted 10 s or less."""

    def paused(self, resume_s, seconds):
        rig = Rig(resume_s=resume_s).armed()
        rig.now += 0.6
        rig.controller.step()
        self.assertEqual(rig.controller.state, "fault")
        rig.now += seconds
        self.assertIsNone(rig.controller.recover())  # no fresh picture yet
        rig.see()
        return rig

    def test_a_pause_inside_the_window_stops_then_resumes_without_forgetting(self):
        rig = self.paused(10.0, 6.2)
        self.assertEqual(rig.controller.recover(), "armed")
        line = rig.events()[-1]
        self.assertEqual((line["event"], line["state"], line["reason"], line["paused_s"]),
                         ("resume", "armed", "video back 6.2 s after video stale", 6.2))
        rig.now += 0.1
        rig.controller.step()
        # The pause's own stop, the resume's stop, then the policy drives again.
        self.assertEqual(rig.drive.sent, [("S", 0), ("S", 0), ("F", 150)])
        self.assertEqual(rig.resets, 1)  # only the arm before the pause reset the policy

    def test_a_pause_longer_than_the_window_ends_disarmed_and_sends_nothing(self):
        rig = self.paused(10.0, 10.5)
        self.assertEqual(rig.controller.recover(), "disarmed")
        self.assertEqual(rig.events()[-1]["event"], "fault_cleared")
        rig.now += 0.1
        rig.controller.step()
        self.assertEqual(rig.drive.sent, [("S", 0)])

    def test_without_a_window_a_short_pause_still_ends_disarmed(self):
        rig = self.paused(0.0, 0.5)
        self.assertEqual(rig.controller.recover(), "disarmed")
        self.assertEqual(rig.drive.sent, [("S", 0)])

    def test_a_robot_that_does_not_answer_the_resume_stop_is_asked_again_inside_the_window(self):
        rig = self.paused(10.0, 2.0)

        def silent(command, speed):
            raise NoReply("no reply from the robot (TimeoutError)")

        rig.drive.send = silent
        self.assertIsNone(rig.controller.recover())
        self.assertEqual(rig.controller.state, "fault")
        del rig.drive.send  # the robot answers again
        rig.now += 1.0
        rig.see()
        self.assertEqual(rig.controller.recover(), "armed")
        self.assertEqual(rig.drive.sent, [("S", 0), ("S", 0)])

    def test_a_robot_still_silent_when_the_window_ends_leaves_the_run_disarmed(self):
        rig = self.paused(3.0, 1.0)

        def silent(command, speed):
            raise NoReply("no reply from the robot (TimeoutError)")

        rig.drive.send = silent
        self.assertIsNone(rig.controller.recover())
        rig.now += 2.5
        rig.see()
        self.assertEqual(rig.controller.recover(), "disarmed")
        rig.controller.step()
        self.assertEqual(rig.controller.state, "disarmed")

    def test_a_stop_typed_during_the_pause_is_never_undone(self):
        rig = self.paused(10.0, 1.0)
        rig.controller.stop()
        self.assertIsNone(rig.controller.recover())
        rig.now += 0.1
        rig.controller.step()
        self.assertEqual(rig.controller.state, "disarmed")
        self.assertEqual(rig.drive.sent, [("S", 0), ("S", 0)])  # the pause's stop and the typed one

if __name__ == "__main__":
    unittest.main()
