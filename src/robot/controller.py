"""The one authority over the drive output.

States: disarmed (the start, sends nothing), armed (the policy's decisions drive), fault
(latched: one stop, then nothing). A fault a camera drop caused ends through recover() once a
fresh picture is back: if that is within resume_s of the fault and the robot answers a stop, the
run resumes armed where it was; otherwise it ends in disarmed. Any other fault takes stop(). From
disarmed only arm() drives again, and the controller never calls it, so a camera or network that
returns after resume_s never moves the robot.
"""
import json
import threading
from dataclasses import dataclass

from src.robot.drive import COMMANDS, DriveError, NoReply

DISARMED, ARMED, FAULT = "disarmed", "armed", "fault"
CAMERA_LOST = "camera lost"
# The faults a camera drop raises: the stream ends, or no new picture comes for stale_s.
# "video frozen" is left out: identical pictures keep arriving on a working stream.
DROP_FAULTS = ("no video yet", "video stale", CAMERA_LOST)


@dataclass(frozen=True)
class Decision:
    command: str
    reason: str
    speed: int = None  # None: the profile's speed. Never above it.
    observed: dict = None  # what the policy saw (JSON values only), copied into the log


def hold_still(frame):
    """The default policy. Mission policies replace it."""
    return Decision("S", "no mission policy")


class Controller:
    def __init__(self, camera, drive, policy, log, clock, speed, stale_s, freeze_s, on_command=None, resume_s=0.0):
        # on_command(frame, line) gets the frame behind each command and its log line. It runs inside
        # the control step, holding the lock a stop waits on, so it may only hand the two over.
        self._on_command = on_command
        self._resume = resume_s
        self._fault_at = None
        self._camera = camera
        self._drive = drive
        self._policy = policy
        self._log = log
        self._clock = clock
        self._speed = speed
        self._stale = stale_s
        self._freeze = freeze_s
        # Held around every state change and every send, so no command can follow a stop.
        self._lock = threading.RLock()
        self._epoch = 0  # a decision made before a stop or fault must not be sent after it
        self.state = DISARMED
        self.fault_reason = None
        self._misses = 0  # consecutive late or missing replies to a command

    @property
    def reply_misses(self):
        """Late or missing replies in a row. Shown on the dashboard; it never stops the loop."""
        return self._misses

    @property
    def watching(self):
        """For a drive that can switch (drive.SwitchDrive), whether the run sends the robot nothing;
        None for any other drive."""
        return getattr(self._drive, "watching", None)

    def arm(self, fresh=False, watch=None):
        """(True, "armed") or (False, why not). Needs a fresh picture and a stop the robot answers.
        `fresh` starts the policy's run over, where it can, instead of resuming it. `watch`, for a
        drive that can switch, sets the run to watch (True: the robot gets nothing) or to drive the
        wheels (False); it changes only here, from disarmed, so a run keeps it until it stops."""
        with self._lock:
            if self.state != DISARMED:
                return self._refuse("%s: stop first" % self.state)
            problem = self._video_problem(self._camera.latest())
            if problem:
                return self._refuse(problem)
            if watch is not None:
                if self.watching is None:
                    return self._refuse("this loop cannot switch to %s" % ("watch" if watch else "live"))
                self._drive.watching = watch
            try:
                self._drive.send("S", 0)
            except DriveError as error:
                return self._refuse(str(error))
            # A policy that remembers what it saw starts over: the robot may have been moved.
            if fresh and hasattr(self._policy, "start_fresh"):
                self._policy.start_fresh()
            elif hasattr(self._policy, "reset"):
                self._policy.reset()
            self.state = ARMED
            self._epoch += 1
            self._misses = 0
            if self.watching is None:
                self._log.write("arm", self.state)
            else:
                self._log.write("arm", self.state, watch=self.watching)
            return True, "armed"

    def stop(self, reason="operator stop"):
        """Always allowed: sends a stop and disarms. True if the stop was acknowledged."""
        with self._lock:
            self._epoch += 1
            self._misses = 0
            self.state = DISARMED
            self.fault_reason = None
            result = self._send_stop()
            self._log.write("stop", self.state, reason=reason, result=result)
            return result == "ok"

    def fault(self, reason):
        with self._lock:
            if self.state != ARMED:
                return
            self._epoch += 1
            self._misses = 0
            self.state = FAULT
            self.fault_reason = reason
            self._fault_at = self._clock()
            self._log.write("fault", self.state, reason=reason, result=self._send_stop())

    def recover(self):
        """Ends a fault a camera drop caused once the newest picture is fresh, returning the state it
        left (ARMED or DISARMED), or None while the fault holds.

        Within resume_s of the fault it resumes: a stop the robot answers, then armed with the policy
        as it was, since the fault's stop held the robot still. A stop the robot does not answer is
        tried again on the next call. After resume_s it sends nothing and leaves the controller disarmed.
        """
        with self._lock:
            if self.state != FAULT or self.fault_reason not in DROP_FAULTS:
                return None
            if self._video_problem(self._camera.latest()):
                return None
            cause, paused = self.fault_reason, self._clock() - self._fault_at
            if paused < self._resume:
                try:
                    self._drive.send("S", 0)
                except DriveError:
                    return None
                self.state, self.fault_reason = ARMED, None
                self._epoch += 1
                self._misses = 0
                self._log.write("resume", self.state, reason="video back %.1f s after %s" % (paused, cause),
                                paused_s=round(paused, 2))
                return ARMED
            self.state, self.fault_reason = DISARMED, None
            self._log.write("fault_cleared", self.state, reason="video back after %s" % cause)
            return DISARMED

    def step(self):
        """One control tick: newest frame, one decision, at most one command."""
        with self._lock:
            if self.state != ARMED:
                return
            epoch = self._epoch
        frame = self._camera.latest()
        problem = self._video_problem(frame)
        if problem:
            return self.fault(problem)
        try:
            # Outside the lock: a slow policy must not delay a stop.
            asked = self._clock()
            decision = self._policy(frame)
            policy_ms = round((self._clock() - asked) * 1000)
            speed = self._speed if decision.speed is None else decision.speed
            command, reason = decision.command, str(decision.reason)
            if command not in COMMANDS or type(speed) is not int or not 0 <= speed <= self._speed:
                return self.fault("policy returned an invalid decision")
            observed = decision.observed
            if observed is not None:
                if not isinstance(observed, dict):
                    return self.fault("policy returned an invalid decision")
                # Copied before anything is sent, so the log line cannot fail afterwards.
                observed = json.loads(json.dumps(observed, allow_nan=False))
        except Exception as error:  # any policy bug must stop the robot, whatever it raises
            return self.fault("policy failed: %s" % type(error).__name__)
        with self._lock:
            if self._epoch != epoch:
                return
            # The policy took time, so the frame behind its decision is checked again.
            problem = self._video_problem(frame)
            if problem:
                return self.fault(problem)
            if command == "S":
                speed = 0
            began = self._clock()
            try:
                self._drive.send(command, speed)
            except NoReply as error:
                # Never a fault, however long the outage: the next tick decides afresh from the newest
                # frame and sends that, never this command. The firmware stops the motors by itself
                # 600 ms after the last command it received.
                self._misses += 1
                self._log.write("reply_missed", self.state, reason=str(error), misses=self._misses,
                                command=command, speed=speed, frame_id=frame.seq)
                return
            except DriveError as error:
                return self.fault(str(error))
            if self._misses:
                self._log.write("reply_back", self.state, misses=self._misses)
                self._misses = 0
            line = self._log.write("command", self.state, command=command, speed=speed, reason=reason,
                                   observed=observed, frame_id=frame.seq, frame_t_s=round(frame.t, 4),
                                   frame_age_ms=round((began - frame.t) * 1000), policy_ms=policy_ms,
                                   result="sent" if self._drive.moves_robot else "not sent: no-motion replay",
                                   latency_ms=round((self._clock() - began) * 1000))
            if self._on_command:
                self._on_command(frame, line)

    def _video_problem(self, frame):
        if frame is None:
            return "no video yet"
        now = self._clock()
        if now - frame.t > self._stale:
            return "video stale"
        if now - frame.unchanged_since > self._freeze:
            return "video frozen"
        return None

    def _refuse(self, why):
        self._log.write("arm_refused", self.state, reason=why)
        return False, why

    def _send_stop(self):
        try:
            self._drive.send("S", 0)
        except DriveError as error:
            return str(error)
        return "ok"
