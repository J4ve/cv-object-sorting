"""Intent: the wheels-up test is the tool's only mode that sends a moving command. It sends forward,
only at 150, only after its confirmations, and every way out of it sends a stop.

Runs the real script in Windows PowerShell, in a console with no window, against a loopback
stand-in. The keys are typed into that console. It opens no serial port and contacts no device.

    python -m unittest discover -s tests/tool
"""
import ctypes
import json
import statistics
import subprocess
import sys
import time
import unittest

from test_harveyrobot_tool import POWERSHELL, STOP_LINE, TOOL, RobotStandIn, ToolCase, read_csv

FORWARD_LINE = "GET /cmd?d=F&s=150 HTTP/1.1"

# Run in its own process, which can leave this one's console alone: it attaches to the tool's
# console and types into it, or raises Ctrl+Break there as the keyboard would.
KEYBOARD = r"""
import ctypes, json, sys, time
from ctypes import wintypes as w
k = ctypes.windll.kernel32
k.CreateFileW.restype = w.HANDLE
k.FreeConsole()
assert k.AttachConsole(int(sys.argv[1]))
events = json.loads(sys.argv[2])
if events == "close":
    user32 = ctypes.windll.user32
    k.GetConsoleWindow.restype = w.HWND
    window = k.GetConsoleWindow()
    assert window
    assert user32.PostMessageW(window, 0x10, 0, 0)  # WM_CLOSE, as the window's close button sends
    time.sleep(0.5)
    sys.exit()
if events == "break":
    keep = ctypes.WINFUNCTYPE(w.BOOL, w.DWORD)(lambda kind: True)
    k.SetConsoleCtrlHandler(keep, True)
    assert k.GenerateConsoleCtrlEvent(1, 0)
    time.sleep(0.5)
    sys.exit()

class Key(ctypes.Structure):
    _fields_ = [("kind", w.WORD), ("down", w.BOOL), ("repeat", w.WORD), ("vk", w.WORD),
                ("scan", w.WORD), ("char", w.WCHAR), ("state", w.DWORD)]

keys = (Key * len(events))(*[Key(1, down, 1, vk, 0, chr(char), state) for down, vk, char, state in events])
console = w.HANDLE(k.CreateFileW("CONIN$", 0xC0000000, 3, None, 3, 0, None))
written = w.DWORD()
assert k.WriteConsoleInputW(console, keys, len(keys), ctypes.byref(written))
"""

# (pressed down, virtual key code, character, modifier state)
SPACE = [(1, 0x20, 32, 0)]
SHIFT = [(1, 0x10, 0, 0x10)]
CTRL_C = [(1, 0x11, 0, 0x8), (1, 0x43, 3, 0x8)]
QUESTIONS = ("four wheels raised", "hand on the motor battery switch",
             "control page closed", "motor battery switch ON?")


class Console:
    """The tool in a real console with no window, its output copied to a file."""

    def __init__(self, case, setup, before="", window=False):
        quoted = " ".join(a if a.startswith("-") else "'%s'" % a for a in case.arguments(setup))
        # One log each: a killed console can hold its file a moment longer.
        case.consoles += 1
        script, self.log = case.dir / "console.ps1", case.dir / ("console-%d.txt" % case.consoles)
        self.pid = self.log.with_suffix(".pid")
        script.write_text("$PID | Set-Content -LiteralPath '%s'\n%s\n& '%s' %s\n" % (self.pid, before, TOOL, quoted),
                          encoding="utf-8-sig")
        command = 'cmd /d /s /c ""%s" -NoProfile -ExecutionPolicy Bypass -File "%s" > "%s" 2>&1"' % (
            POWERSHELL, script, self.log)
        if window:
            # A real console window, hidden, so that there is a window to close.
            hidden = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=0)
            self.process = subprocess.Popen(command, creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=hidden)
        else:
            self.process = subprocess.Popen(command, creationflags=subprocess.CREATE_NO_WINDOW)
        case.addCleanup(self.close)

    def close(self):
        # Ending PowerShell, not cmd: cmd exits only once PowerShell has, and so has let go of the log.
        if self.process.poll() is None:
            subprocess.run(["taskkill", "/F", "/PID", self.pid.read_text().strip()], capture_output=True)
            self.process.wait(30)

    def output(self):
        return self.log.read_text(errors="replace") if self.log.exists() else ""

    def wait(self, text, seconds=60):
        until = time.monotonic() + seconds
        while text not in self.output():
            if time.monotonic() > until or self.process.poll() is not None:
                raise AssertionError("no %r in:\n%s" % (text, self.output()))
            time.sleep(0.05)

    def keys(self, events):
        done = subprocess.run([sys.executable, "-c", KEYBOARD, str(self.process.pid), json.dumps(events)],
                              capture_output=True, text=True, timeout=30)
        # Ctrl+Break reaches the helper too, so only typing has a meaningful exit code.
        if events not in ("break", "close"):
            assert done.returncode == 0, done.stderr

    def answer(self, prompt, text):
        self.wait(prompt)
        vk = ctypes.windll.user32.VkKeyScanW
        self.keys([(down, 0x0D if c == "\r" else vk(ord(c)) & 0xFF, ord(c), 0)
                   for c in text for down in (1, 0)])


class WheelsUp(ToolCase):
    consoles = 0

    def start(self, address=None, before="", answers="YYYY", phrase="WHEELS UP", window=False, **setup):
        self.robot = RobotStandIn()
        self.addCleanup(self.robot.close)
        path = self.setup_file("http://127.0.0.1:1/video", address or "127.0.0.1:%d" % self.robot.port, **setup)
        console = Console(self, path, before, window)
        console.answer("Press a key shown in brackets", "\r")
        console.answer("Choose", "W")
        for question, answer in zip(QUESTIONS, answers):
            console.answer(question, answer)
        if answers == "YYYY" and phrase is not None:
            console.answer("Keep this window in front", phrase + "\r")
        return console

    def finish(self, console, *answers):
        for prompt, answer in answers:
            console.answer(prompt, answer)
        console.wait("Results are in")
        run = max(self.results.glob("wheels-up-*"))
        console.close()
        return ((run / "summary.txt").read_text(encoding="utf-8-sig"), read_csv(run / "commands.csv"))

    def forwards(self):
        return self.robot.lines.count(FORWARD_LINE)

    def wait_for_forwards(self, count):
        until = time.monotonic() + 30
        while self.forwards() < count:
            self.assertLess(time.monotonic(), until, self.robot.lines)
            time.sleep(0.01)

    def assert_stopped_after(self, moment):
        """No forward reaches the robot after `moment`, and the last request is a stop."""
        time.sleep(1.5)
        self.assertLessEqual({p for t, p in self.robot.requests if t > moment}, {"/cmd?d=S&s=0"}, self.robot.lines)
        self.assertEqual(self.robot.lines[-1], STOP_LINE)

    def test_both_tests_send_forward_and_stop_on_time_and_save_every_request(self):
        console = self.start(test_check="/cmd?d=B&s=255", check_path="/cmd?d=B&s=255")
        summary, commands = self.finish(console, ("did the wheels stop at once", "Y"),
                                        ("stop by themselves", "N"), ("switched OFF now", "Y"))
        self.assertEqual(set(self.robot.lines), {STOP_LINE, FORWARD_LINE}, console.output())
        letters = "".join("F" if "d=F" in line else "S" for line in self.robot.lines)
        self.assertRegex(letters, r"^SF{9,10}SF{9,10}S$")
        times = [t for t, _ in self.robot.requests]
        stop = letters.index("S", 1)
        again, backup = stop + 1, len(letters) - 1
        self.assertAlmostEqual(times[stop] - times[1], 1.0, delta=0.15)
        self.assertAlmostEqual(times[again] - times[stop], 3.0, delta=0.15)
        self.assertAlmostEqual(times[backup] - times[again], 4.0, delta=0.15)  # 1 s forward, 3 s silent
        self.assertAlmostEqual(statistics.median(b - a for a, b in zip(times[1:stop - 1], times[2:stop])),
                               0.1, delta=0.02)
        self.assertEqual([row["request"] for row in commands], [line.split()[1] for line in self.robot.lines])
        # Send times are on the tool's own clock, in seconds, from its first request: the gaps
        # between them must be the gaps at which the robot received the requests.
        sent = [float(row["sent_s"]) for row in commands]
        for row, arrived in zip(commands, times):
            self.assertAlmostEqual(float(row["sent_s"]) - sent[0], arrived - times[0], delta=0.15, msg=row)
            self.assertTrue(0 <= float(row["reply_s"]) - float(row["sent_s"]) < 0.5, row)
        self.assertIn("HarveyRobot wheels-up test: both tests sent", summary)
        self.assertIn("Stopped at once after the stop: Y", summary)
        self.assertIn("red LED blinking fast: N", summary)
        self.assertIn("Motor battery switched OFF at the end: Y", summary)

    def test_nothing_is_sent_without_every_confirmation(self):
        cases = [("no to question %d" % (i + 1), {"answers": "Y" * i + "N", "phrase": None}) for i in range(4)]
        cases += [("lower case phrase", {"phrase": "wheels up"}), ("no phrase", {"phrase": ""})]
        for name, how in cases:
            with self.subTest(name):
                console = self.start(**how)
                console.wait("nothing was sent to the robot")
                self.assertEqual(self.robot.lines, [], console.output())
                console.close()

    def test_nothing_is_sent_from_piped_input_or_to_an_address_holding_a_path(self):
        with self.subTest("piped input, so no key could stop the wheels"):
            robot = RobotStandIn()
            self.addCleanup(robot.close)
            setup = self.setup_file("http://127.0.0.1:1/video", "127.0.0.1:%d" % robot.port)
            output = self.tool(self.arguments(setup), "\nW\nY\nY\nY\nY\nWHEELS UP\n")
            self.assertIn("needs a keyboard", output)
            self.assertEqual(robot.lines, [])
        with self.subTest("a path inside the robot address"):
            robot = RobotStandIn()
            self.addCleanup(robot.close)
            console = Console(self, self.setup_file("http://127.0.0.1:1/video",
                                                    "127.0.0.1:%d/cmd?d=B&s=255#" % robot.port))
            console.answer("Press a key shown in brackets", "\r")
            console.answer("Choose", "W")
            console.wait("must be an IP address or a host name")
            self.assertEqual(robot.lines, [])

    def test_no_forward_follows_a_first_stop_that_is_not_answered(self):
        for name, mode, stall in (("late", "ok", 1), ("redirect", "redirect", None)):
            with self.subTest(name):
                self.results = self.dir / name
                console = self.start(phrase=None)
                self.robot.mode, self.robot.stall_request = mode, stall
                console.answer("Keep this window in front", "WHEELS UP\r")
                summary, _ = self.finish(console, ("switched OFF now", "Y"))
                self.assertEqual(set(self.robot.lines), {STOP_LINE}, console.output())
                self.assertIn("the first stop was not answered", summary)

    def test_any_key_stops_at_once(self):
        for name, events in (("space", SPACE), ("shift", SHIFT), ("ctrl-c", CTRL_C)):
            with self.subTest(name):
                self.results = self.dir / name
                console = self.start()
                self.wait_for_forwards(3)
                console.keys(events)
                pressed = time.monotonic()
                self.assert_stopped_after(pressed)
                self.assertLess(self.forwards(), 10)
                summary, commands = self.finish(console, ("switched OFF now", "N"))
                self.assertIn("ended by a key press", summary)
                self.assertIn("Motor battery switched OFF at the end: N", summary)
                self.assertNotIn("Stopped at once", summary)
                self.assertEqual(commands[-1]["request"], "/cmd?d=S&s=0")

    def test_a_forward_still_on_its_way_is_followed_by_another_stop(self):
        console = self.start(phrase=None)
        self.robot.stall_request = 3  # the second forward, answered too late
        console.answer("Keep this window in front", "WHEELS UP\r")
        self.wait_for_forwards(2)
        console.keys(SHIFT)
        pressed = time.monotonic()
        summary, commands = self.finish(console, ("switched OFF now", "Y"))
        self.assertEqual([row["step"] for row in commands][-2:], ["end", "end, after the last forward"], summary)
        first, last = [t for t, p in self.robot.requests if t > pressed - 0.3 and "d=S" in p][-2:]
        self.assertLess(first - pressed, 0.3)
        self.assertGreater(last - first, 0.5)

    def test_the_stop_test_stops_again_after_a_forward_that_was_still_on_its_way(self):
        console = self.start(phrase=None)
        self.robot.stall_request = 11  # the last forward of the stop test: the ready stop is request 1
        console.answer("Keep this window in front", "WHEELS UP\r")
        summary, commands = self.finish(console, ("did the wheels stop at once", "Y"),
                                        ("stop by themselves", "Y"), ("switched OFF now", "Y"))
        steps = [row["step"] for row in commands]
        again = steps.index("stop test, after the last forward")
        slow = max(i for i, step in enumerate(steps) if step == "stop test" and commands[i]["request"] != "/cmd?d=S&s=0")
        self.assertEqual(steps[again - 1:again + 1], ["stop test", "stop test, after the last forward"], steps)
        # The stalled forward is given up on after 1.5 s; the stop follows it, before the watchdog test.
        self.assertGreaterEqual(float(commands[again]["sent_s"]) - float(commands[slow]["sent_s"]), 1.4)
        self.assertEqual(steps[again + 1], "watchdog test")
        self.assertIn("both tests sent", summary)

    def test_closing_the_window_sends_a_stop_first(self):
        console = self.start(window=True)
        self.wait_for_forwards(3)
        console.keys("close")
        pressed = time.monotonic()
        self.assert_stopped_after(pressed)
        self.assertLess(self.forwards(), 10)

    def test_an_error_during_the_test_sends_a_stop(self):
        # The script's wait loop is what fails; the fifteenth wait falls inside the first forward.
        failing = ("$global:waits = 0; function global:Start-Sleep { param([int]$Milliseconds) "
                   "[Threading.Thread]::Sleep($Milliseconds); $global:waits++; "
                   "if ($global:waits -eq 15) { throw 'injected failure' } }")
        console = self.start(before=failing)
        console.wait("injected failure")
        self.assert_stopped_after(time.monotonic())
        self.assertTrue(0 < self.forwards() < 10, self.robot.lines)
        summary = (max(self.results.glob("wheels-up-*")) / "summary.txt").read_text(encoding="utf-8-sig")
        self.assertIn("ended early by an error or an interrupt", summary)

    def test_ctrl_break_sends_a_stop_and_still_saves_the_results(self):
        console = self.start()
        self.wait_for_forwards(3)
        console.keys("break")
        pressed = time.monotonic()
        self.assert_stopped_after(pressed)
        self.assertLess(self.forwards(), 10)
        summary, commands = self.finish(console, ("switched OFF now", "Y"))
        self.assertIn("ended early by an error or an interrupt", summary)
        self.assertEqual(commands[-1]["request"], "/cmd?d=S&s=0")


if __name__ == "__main__":
    unittest.main()
