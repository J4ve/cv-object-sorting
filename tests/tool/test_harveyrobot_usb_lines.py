"""Intent: the tool shows each line the robot prints on USB once, even when the USB serial driver
hands the same bytes back thousands of times, and normal robot output passes unchanged.

Compiles the tool's own C# reader code out of the real script and feeds it byte streams shaped like
those read from the robot's CP2102 bridge: after the port opens, the driver repeats the last USB
packet it got while the port was closed, faster than the baud rate allows, until the robot sends
something new. It opens no serial port and contacts no device.

    python -m unittest discover -s tests/tool
"""
import base64
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "tools" / "harveyrobot-test" / "HarveyRobotTest-v2.ps1"
POWERSHELL = shutil.which("powershell")

# Feeds the reads to UsbLines the way UsbReader does: each read at the time it returned, and a
# check after every read and after every 50 ms read timeout.
FEED = r"""
param([string]$Tool, [string]$Reads)
$ErrorActionPreference = 'Stop'
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Tool, [ref]$null, [ref]$null)
$assign = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.AssignmentStatementAst] -and $n.Left.Extent.Text -eq '$code' }, $true)
Add-Type -TypeDefinition $assign.Right.Expression.Value -Language CSharp -ReferencedAssemblies System.Drawing, System.Windows.Forms
$plan = Get-Content -Raw -LiteralPath $Reads | ConvertFrom-Json
$u = New-Object UsbLines $plan.baud
$shownAt = @{}
$tick = 0.0
function Check([double]$t) {
  $u.Checked($t)
  foreach ($l in $u.Snapshot()) { $k = '{0}|{1}' -f $l.T, $l.Text; if (-not $shownAt.ContainsKey($k)) { $shownAt[$k] = $t } }
}
foreach ($r in $plan.reads) {
  while ($tick + 0.05 -lt $r.t) { $tick += 0.05; Check $tick }
  $b = [Convert]::FromBase64String($r.b)
  $u.Feed($b, $b.Length, $r.t)
  Check $r.t
  $tick = $r.t
}
while ($tick -lt $plan.end) { $tick += 0.05; Check $tick }
$out = @{ repeats = $u.Repeats; dropped = $u.DroppedBytes; lines = @($u.Snapshot() | ForEach-Object { @{ t = $_.T; text = $_.Text; shown = $shownAt[('{0}|{1}' -f $_.T, $_.Text)] } }) }
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$out | ConvertTo-Json -Depth 4 -Compress
"""

BAUD = 115200
HEAD = b"mode=client ip=192.168.4.2 joined=yes "


def status(uptime, rssi=-40):
    return HEAD + b"rssi=%d uptime=%ds\r\n" % (rssi, uptime)


def sent(t, data, packet=32, gap=0.003):
    """Real output: one line split into USB packets a few ms apart, as the bridge delivers it."""
    return [(t + i // packet * gap, data[i:i + packet]) for i in range(0, len(data), packet)]


def flood(t, unit, seconds, read_every, per_read):
    """The driver's repeat: the same packet over and over, read every read_every seconds."""
    reads, n = [], 0
    while n * read_every < seconds:
        reads.append((t + n * read_every, unit * per_read))
        n += 1
    return reads


@unittest.skipUnless(sys.platform == "win32" and POWERSHELL, "the tool needs Windows PowerShell")
class UsbLinesCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        (self.dir / "feed.ps1").write_text(FEED, encoding="utf-8")

    def feed(self, reads, end):
        plan = {"baud": BAUD, "end": end,
                "reads": [{"t": t, "b": base64.b64encode(b).decode()} for t, b in sorted(reads, key=lambda r: r[0])]}
        (self.dir / "reads.json").write_text(json.dumps(plan), encoding="utf-8")
        done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                               str(self.dir / "feed.ps1"), str(TOOL), str(self.dir / "reads.json")],
                              capture_output=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        return json.loads(done.stdout.decode("utf-8"))

    def texts(self, out):
        return [line["text"] for line in out["lines"]]


class RepeatedPackets(UsbLinesCase):
    def test_a_packet_repeated_at_open_is_dropped_and_each_status_line_shows_once(self):
        stale_tail = status(2823)[32:]
        reads = flood(0.001, stale_tail, 1.7, 0.0156, 215)       # about 430,000 bytes a second
        reads += flood(1.71, HEAD[:32], 0.003, 0.001, 41)         # the next line's first packet, repeated too
        reads += [(1.713, b"mode=client ip=192.168.4.2 j\n")]   # and a broken end
        repeated = sum(len(b) for _, b in reads)
        for k, t in enumerate((11.71, 21.71, 31.71)):
            reads += sent(t, status(2843 + 10 * k))
        out = self.feed(reads, end=33.0)
        self.assertEqual(self.texts(out), [status(u).decode().strip() for u in (2843, 2853, 2863)])
        self.assertGreaterEqual(out["repeats"], 1)
        self.assertEqual(out["dropped"], repeated)

    def test_a_repeat_read_one_packet_at_a_time_is_dropped_too(self):
        tail = b" stations=0 uptime=151s\r\n"
        reads = [(0.0005 + i * 0.00007, tail) for i in range(3000)]   # about 14 packets a millisecond
        reads += sent(10.0, b"mode=ap ip=192.168.4.1 joined=no stations=0 uptime=161s\r\n")
        out = self.feed(reads, end=11.0)
        self.assertEqual(self.texts(out), ["mode=ap ip=192.168.4.1 joined=no stations=0 uptime=161s"])

    def test_lines_taken_from_a_repeat_are_never_shown_even_for_a_moment(self):
        tail = b" stations=0 uptime=151s\r\n"
        reads = [(0.2 + i * 0.0005, tail) for i in range(400)]    # 50,000 bytes a second, four times the baud rate
        out = self.feed(reads, end=2.0)
        self.assertEqual(out["lines"], [])
        self.assertEqual(out["repeats"], 1)


class NormalOutput(UsbLinesCase):
    BOOT = (b"ets Jul 29 2019 12:21:46\r\n\r\nrst:0xc (SW_CPU_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)\r\n"
            b"configsip: 0, SPIWP:0xee\r\nclk_drv:0x00,q_drv:0x00,d_drv:0x00,cs0_drv:0x00,hd_drv:0x00,wp_drv:0x00\r\n"
            b"mode:DIO, clock div:2\r\nload:0x3fff0040,len:4868\r\nload:0x40078000,len:16516\r\n"
            b"load:0x40080400,len:3580\r\nentry 0x400805b4\r\n")

    def test_boot_output_replies_and_status_lines_pass_unchanged_and_in_order(self):
        printed = [
            (0.4, b"mode=ap ip=192.168.4.1 joined=no stations=0 uptime=151s\r\n"),
            (1.0, b"Send the password as the next line, or an empty line to cancel.\r\n"),
            (1.6, b"Done. Restarting.\r\n"),
            (1.7, self.BOOT),
            (3.5, b"Saved network not joined.\r\nHotspot ready! Connect to HarveyRobot and open: http://192.168.4.1\r\n"),
            (3.6, b"mode=ap ip=192.168.4.1 joined=no stations=0 uptime=1s\r\n"),
        ]
        reads = [r for t, data in printed for r in sent(t, data, packet=64, gap=0.0056)]
        out = self.feed(reads, end=5.0)
        expected = [line.strip() for _, data in printed for line in data.decode().split("\n") if line.strip()]
        self.assertEqual(self.texts(out), expected)
        self.assertEqual(out["repeats"], 0)
        self.assertEqual(out["dropped"], 0)

    def test_a_line_is_shown_within_a_second_of_its_end(self):
        out = self.feed(sent(2.0, status(100)), end=4.0)
        line, = out["lines"]
        self.assertLess(line["shown"] - line["t"], 1.0)

    def test_text_split_across_reads_is_joined_and_decoded(self):
        name = "network: Café Ñandú\r\n".encode("utf-8")
        cut = name.index("é".encode("utf-8")) + 1                   # inside the two bytes of é
        out = self.feed([(1.0, name[:cut]), (1.001, name[cut:])], end=2.0)
        self.assertEqual(self.texts(out), ["network: Café Ñandú"])

    def test_the_same_status_line_printed_again_is_shown_again(self):
        # The robot printing an identical line twice is real output, not a repeat to drop.
        line = b"Error: could not save.\r\n"
        out = self.feed(sent(1.0, line) + sent(3.0, line), end=4.0)
        self.assertEqual(self.texts(out), ["Error: could not save.", "Error: could not save."])


if __name__ == "__main__":
    unittest.main()
