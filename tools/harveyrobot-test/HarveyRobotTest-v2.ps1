# HarveyRobot test tool v2. Windows PowerShell 5.1, installs nothing, needs no Internet.
# It never sends a motor command: the only robot requests are GET / or GET /health, and the
# only USB command that changes anything is the network save typed in "robot Wi-Fi settings".
# Addresses, ports and part names come from the setup file or are asked for, never built in.
param(
  [string]$SetupPath = '',
  [string]$ResultsRoot = '',
  [string]$PartsPath = '',
  # Re-score the saved frame times of earlier runs. Contacts nothing.
  [switch]$SelfCheck,
  [string[]]$Runs = @(),
  # Shorter values are for trying the tool. A shortened run can never PASS.
  [int]$RobotOnlySeconds = 30,
  [int]$VideoSeconds = 120,
  [int]$CheckMinutes = 10
)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $SetupPath) { $SetupPath = Join-Path $here 'HarveyRobotTest-setup.json' }
if (-not $ResultsRoot) { $ResultsRoot = Join-Path $here 'results' }
if (-not $PartsPath) { $PartsPath = Join-Path $here 'HarveyRobotTest-parts.csv' }

# The USB command lines, replies and baud rate belong to firmware/HarveyRobot.
$UsbBaud = 115200

$code = @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Ports;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using System.Windows.Forms;

public class Score { public double FirstFrame = -1; public int Frames; public int LongWaits; public double MaxWait; public double OpenEnd; }

public static class Rules {
  // Waits are counted only after the first frame, and the wait still open at the end of the
  // window counts too. Whole milliseconds, so a wait of exactly 1.000 s is not lost to rounding.
  public static Score Rate(double[] t, double window) {
    Score s = new Score();
    long end = (long)Math.Round(window * 1000), prev = -1, max = 0;
    foreach (double x in t) {
      long ms = (long)Math.Round(x * 1000);
      if (ms > end) break;
      if (prev < 0) s.FirstFrame = ms / 1000.0;
      else {
        if (ms - prev >= 1000) s.LongWaits++;
        if (ms - prev > max) max = ms - prev;
      }
      prev = ms; s.Frames++;
    }
    if (prev >= 0) {
      s.OpenEnd = (end - prev) / 1000.0;
      if (end - prev >= 1000) s.LongWaits++;
      if (end - prev > max) max = end - prev;
    }
    s.MaxWait = max / 1000.0;
    return s;
  }
}

public class Reply { public string Phase; public double T; public string Status; public int Ms; public bool Ok; public string Body = ""; }

public class Checker {
  public const int LimitMs = 1500;
  List<Reply> replies = new List<Reply>();
  public int Skipped;
  public volatile bool Done;
  volatile bool stop;
  Thread ticker, request;

  public static Reply Once(string url) {
    Reply r = new Reply();
    HttpWebRequest q = null;
    ManualResetEvent finished = new ManualResetEvent(false);
    string status = "", body = "";
    bool ok = false;
    Stopwatch sw = Stopwatch.StartNew();
    Thread t = new Thread(delegate() {
      try {
        q = (HttpWebRequest)WebRequest.Create(url);
        q.Proxy = null; q.KeepAlive = false; q.Timeout = LimitMs; q.ReadWriteTimeout = LimitMs;
        q.UserAgent = "HarveyRobotTest";
        using (HttpWebResponse resp = (HttpWebResponse)q.GetResponse())
        using (Stream s = resp.GetResponseStream()) {
          byte[] b = new byte[4096]; int total = 0, n;
          MemoryStream head = new MemoryStream();
          while (total < 65536 && (n = s.Read(b, 0, b.Length)) > 0) { total += n; if (head.Length < 256) head.Write(b, 0, n); }
          status = ((int)resp.StatusCode).ToString();
          ok = (int)resp.StatusCode == 200;
          if (total <= 256) body = Encoding.ASCII.GetString(head.ToArray()).Trim();
        }
      } catch (WebException e) {
        HttpWebResponse hr = e.Response as HttpWebResponse;
        status = hr != null ? ((int)hr.StatusCode).ToString() : "NO REPLY (" + e.Status + ")";
      } catch (Exception e) {
        status = "NO REPLY (" + e.GetType().Name + ")";
      }
      finished.Set();
    });
    t.IsBackground = true;
    t.Start();
    // One limit for the whole exchange: connect, headers and body together.
    if (finished.WaitOne(LimitMs) && sw.ElapsedMilliseconds <= LimitMs) { r.Status = status; r.Ok = ok; r.Body = body; }
    else {
      r.Status = "NO REPLY (over " + LimitMs + " ms)";
      try { if (q != null) q.Abort(); } catch { }
      t.Join(LimitMs);
    }
    r.Ms = (int)sw.ElapsedMilliseconds;
    return r;
  }

  public void Start(string url, int seconds, string phase) {
    ticker = new Thread(delegate() {
      Stopwatch sw = Stopwatch.StartNew();
      for (int i = 0; i < seconds && !stop; i++) {
        while (sw.ElapsedMilliseconds < i * 1000L && !stop) Thread.Sleep(5);
        if (stop) break;
        // A tick that finds the last request still running is skipped, never queued, so a slow reply cannot cause a burst.
        if (request != null && request.IsAlive) { Skipped++; continue; }
        double at = sw.ElapsedMilliseconds / 1000.0;
        request = new Thread(delegate() {
          Reply r = Once(url);
          r.T = at; r.Phase = phase;
          lock (replies) replies.Add(r);
        });
        request.IsBackground = true;
        request.Start();
      }
      while (sw.ElapsedMilliseconds < seconds * 1000L && !stop) Thread.Sleep(5);
      if (request != null) request.Join();
      Done = true;
    });
    ticker.IsBackground = true;
    ticker.Start();
  }
  public void Join() { if (ticker != null) ticker.Join(); }
  public void Stop() { stop = true; Join(); }
  public Reply[] Snapshot() { lock (replies) return replies.ToArray(); }
}

public class Frame { public double T; public int Bytes; public int Read; }

public class VideoReader {
  List<Frame> frames = new List<Frame>();
  public int Width, Height;
  public double ConnectT = -1;
  public volatile string Error = "";
  public volatile bool Ended;
  // Newest frame only. The reader overwrites it and never waits for whoever looks at it.
  public volatile byte[] Latest;
  HttpWebRequest req; Thread th; volatile bool stop; Stopwatch sw = new Stopwatch();

  public void Start(string url, string sampleDir, double[] sampleTimes) {
    sw.Start();
    th = new Thread(delegate() {
      int nextSample = 0, reads = 0;
      try {
        req = (HttpWebRequest)WebRequest.Create(url);
        req.Proxy = null; req.KeepAlive = false; req.Timeout = 5000; req.ReadWriteTimeout = Timeout.Infinite;
        req.UserAgent = "HarveyRobotTest";
        using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
        using (Stream s = resp.GetResponseStream()) {
          ConnectT = sw.ElapsedMilliseconds / 1000.0;
          byte[] buf = new byte[4 * 1024 * 1024]; int len = 0, scan = 0, soi = -1;
          while (!stop) {
            int n = s.Read(buf, len, Math.Min(65536, buf.Length - len));
            double t = sw.ElapsedMilliseconds / 1000.0;
            if (n <= 0) { if (!stop) Error = "Video stream closed by the camera"; break; }
            len += n; reads++;
            while (true) {
              if (soi < 0) {
                for (; scan + 2 < len; scan++) if (buf[scan] == 0xFF && buf[scan + 1] == 0xD8 && buf[scan + 2] == 0xFF) { soi = scan; break; }
                if (soi < 0) { if (len > 2) { Buffer.BlockCopy(buf, len - 2, buf, 0, 2); len = 2; } scan = 0; break; }
                scan = soi + 3;
              }
              int eoi = -1;
              for (; scan + 1 < len; scan++) if (buf[scan] == 0xFF && buf[scan + 1] == 0xD9) { eoi = scan + 2; break; }
              if (eoi < 0) {
                if (soi > 0) { Buffer.BlockCopy(buf, soi, buf, 0, len - soi); len -= soi; scan -= soi; soi = 0; }
                if (len > buf.Length - 65536) { len = 0; scan = 0; soi = -1; }
                break;
              }
              int w = 0, h = 0, p = soi + 2;
              while (p + 9 < eoi && buf[p] == 0xFF) {
                int m = buf[p + 1];
                if (m >= 0xC0 && m <= 0xCF && m != 0xC4 && m != 0xC8 && m != 0xCC) {
                  h = (buf[p + 5] << 8) | buf[p + 6]; w = (buf[p + 7] << 8) | buf[p + 8]; break;
                }
                if (m == 0xDA) break;
                p += 2 + ((buf[p + 2] << 8) | buf[p + 3]);
              }
              if (w > 0 && h > 0 && !stop) {
                Frame f = new Frame(); f.T = t; f.Bytes = eoi - soi; f.Read = reads;
                lock (frames) { frames.Add(f); Width = w; Height = h; }
                byte[] copy = new byte[eoi - soi];
                Buffer.BlockCopy(buf, soi, copy, 0, copy.Length);
                Latest = copy;
                if (nextSample < sampleTimes.Length && t >= sampleTimes[nextSample]) {
                  File.WriteAllBytes(Path.Combine(sampleDir, "frame-" + (nextSample + 1).ToString("00") + "-at-" + ((int)t).ToString("000") + "s.jpg"), copy);
                  while (nextSample < sampleTimes.Length && t >= sampleTimes[nextSample]) nextSample++;
                }
              }
              Buffer.BlockCopy(buf, eoi, buf, 0, len - eoi); len -= eoi; scan = 0; soi = -1;
            }
          }
        }
      } catch (Exception e) {
        if (!stop) Error = "Video problem: " + e.Message;
      }
      Ended = true;
    });
    th.IsBackground = true;
    th.Start();
  }
  public double Elapsed() { return sw.ElapsedMilliseconds / 1000.0; }
  public void Stop() {
    stop = true;
    try { if (req != null) req.Abort(); } catch { }
    if (th != null) th.Join(3000);
  }
  public Frame[] Snapshot() { lock (frames) return frames.ToArray(); }
  public double[] Times() { Frame[] f = Snapshot(); double[] t = new double[f.Length]; for (int i = 0; i < f.Length; i++) t[i] = f[i].T; return t; }
}

// Runs on its own thread and only reads from the reader and the checker.
public class Preview {
  Form form; Thread th;
  public void Start(VideoReader video, Checker checker) {
    th = new Thread(delegate() {
      try {
        form = new Form(); form.Text = "HarveyRobot live view"; form.ClientSize = new Size(640, 420);
        PictureBox box = new PictureBox(); box.Dock = DockStyle.Fill; box.SizeMode = PictureBoxSizeMode.Zoom; box.BackColor = Color.Black;
        Label age = new Label(); age.Dock = DockStyle.Bottom; age.Height = 34; age.Font = new Font("Segoe UI", 14, FontStyle.Bold); age.TextAlign = ContentAlignment.MiddleCenter;
        Label robot = new Label(); robot.Dock = DockStyle.Bottom; robot.Height = 26; robot.Font = new Font("Segoe UI", 10); robot.TextAlign = ContentAlignment.MiddleCenter;
        form.Controls.Add(box); form.Controls.Add(age); form.Controls.Add(robot);
        byte[] shown = null;
        System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer(); timer.Interval = 100;
        timer.Tick += delegate {
          byte[] now = video.Latest;
          if (now != null && now != shown) {
            shown = now;
            try {
              Image old = box.Image;
              box.Image = Image.FromStream(new MemoryStream(now));
              if (old != null) old.Dispose();
            } catch { }
          }
          Frame[] f = video.Snapshot();
          double wait = video.Elapsed() - (f.Length > 0 ? f[f.Length - 1].T : 0);
          age.Text = (f.Length > 0 ? "Seconds since last frame: " : "Waiting for the first frame: ") + wait.ToString("0.0");
          age.ForeColor = wait >= 1.0 ? Color.Red : Color.Black;
          Reply[] r = checker.Snapshot();
          robot.Text = r.Length == 0 ? "ESP32: no reply yet" : "ESP32: " + r[r.Length - 1].Status + " in " + r[r.Length - 1].Ms + " ms";
        };
        timer.Start();
        Application.Run(form);
        timer.Dispose();
      } catch { }
    });
    th.SetApartmentState(ApartmentState.STA);
    th.IsBackground = true;
    th.Start();
  }
  public void Close() {
    try { if (form != null && form.IsHandleCreated) form.BeginInvoke(new MethodInvoker(form.Close)); } catch { }
    if (th != null) th.Join(2000);
  }
}

public class UsbLine { public double T; public string Text; }

public class UsbReader {
  SerialPort port; Thread th; volatile bool stop;
  List<UsbLine> lines = new List<UsbLine>();
  Stopwatch sw = Stopwatch.StartNew();
  public void Open(string name, int baud) {
    port = new SerialPort(name, baud);
    // DTR and RTS drive the ESP32 boards' reset circuit; both stay off so opening does not restart the robot.
    port.DtrEnable = false; port.RtsEnable = false;
    port.NewLine = "\n"; port.ReadTimeout = 300; port.WriteTimeout = 2000; port.Encoding = Encoding.UTF8;
    port.Open();
    th = new Thread(delegate() {
      StringBuilder b = new StringBuilder();
      while (!stop) {
        try {
          int c = port.ReadChar();
          if (c == '\n') {
            UsbLine l = new UsbLine(); l.T = sw.ElapsedMilliseconds / 1000.0; l.Text = b.ToString().Trim(); b.Length = 0;
            if (l.Text.Length > 0) lock (lines) lines.Add(l);
          } else if (b.Length < 500) b.Append((char)c);
        }
        catch (TimeoutException) { }
        catch { Thread.Sleep(300); }
      }
    });
    th.IsBackground = true;
    th.Start();
  }
  public void Send(string line) { port.Write(line + "\n"); }
  public UsbLine[] Snapshot() { lock (lines) return lines.ToArray(); }
  public double Elapsed() { return sw.ElapsedMilliseconds / 1000.0; }
  public void Close() { stop = true; if (th != null) th.Join(1000); try { port.Close(); } catch { } }
}

public static class Probe {
  // A connect that is closed at once: nothing is sent.
  public static bool Reach(string host, int port, int timeoutMs) {
    using (TcpClient c = new TcpClient()) {
      try {
        IAsyncResult a = c.BeginConnect(host, port, null, null);
        if (!a.AsyncWaitHandle.WaitOne(timeoutMs)) return false;
        c.EndConnect(a);
        return true;
      } catch { return false; }
    }
  }

  // Estimated from the luminance quantization table (DQT), against the standard table of the JPEG specification.
  public static int JpegQuality(byte[] j) {
    int[] std = { 16,11,12,14,12,10,16,14,13,14,18,17,16,19,24,40,26,24,22,22,24,49,35,37,29,40,58,51,61,60,57,51,56,55,64,72,92,78,64,68,87,69,55,56,80,109,81,87,95,98,103,104,103,62,77,113,121,112,100,120,92,101,103,99 };
    int p = 2;
    while (p + 4 < j.Length && j[p] == 0xFF) {
      int m = j[p + 1], len = (j[p + 2] << 8) | j[p + 3];
      if (m == 0xDA) break;
      if (m == 0xDB) {
        int q = p + 4;
        while (q < p + 2 + len && q < j.Length) {
          int precision = j[q] >> 4, id = j[q] & 15, size = 64 * (precision + 1);
          if (id == 0 && precision == 0 && q + 64 < j.Length) {
            double have = 0, want = 0;
            for (int i = 0; i < 64; i++) { have += j[q + 1 + i]; want += std[i]; }
            double scale = 100.0 * have / want;
            return (int)Math.Round(scale <= 100 ? (200 - scale) / 2 : 5000 / scale);
          }
          q += 1 + size;
        }
      }
      p += 2 + len;
    }
    return -1;
  }
}
'@
Add-Type -TypeDefinition $code -Language CSharp -ReferencedAssemblies System.Drawing, System.Windows.Forms

function Say($m) { Write-Host $m }
function Stamp([double]$s) { '{0}:{1:00}' -f [int][math]::Floor($s / 60), [int][math]::Floor($s % 60) }
function Num($v) { ([double]$v).ToString('0.00', [Globalization.CultureInfo]::InvariantCulture) }

# One reader for all input: Read-Host and [Console]::In do not share what they have buffered
# when input is piped in.
function Read-Text($prompt) {
  if (-not [Console]::IsInputRedirected) { return ('' + (Read-Host $prompt)) }
  Write-Host ($prompt + ': ') -NoNewline
  $line = [Console]::In.ReadLine()
  # Input that has ended would answer every later question with nothing, forever.
  if ($null -eq $line) { Write-Host ''; exit 0 }
  return $line
}
function Read-Key1($prompt) {
  if ([Console]::IsInputRedirected) { return (Read-Text $prompt).Trim().ToUpper() }
  Write-Host ($prompt + ': ') -NoNewline
  $k = [Console]::ReadKey($true)
  $c = if ($k.Key -eq 'Enter') { '' } else { ('' + $k.KeyChar).ToUpper() }
  Write-Host $c
  return $c
}
function Ask-YesNo($question) {
  while ($true) {
    $a = Read-Key1 ($question + ' (Y/N)')
    if ($a -eq 'Y' -or $a -eq 'N') { return $a }
  }
}

# ---- setup file: no password ever goes into it ----

$Fields = @(
  @{ Key = '1'; Path = 'parts.camera'; Name = 'Camera part label'; Hint = 'your own name for this camera and app' }
  @{ Key = '2'; Path = 'parts.laptop'; Name = 'Laptop part label'; Hint = 'your own name for this laptop' }
  @{ Key = '3'; Path = 'parts.robot_board'; Name = 'Robot board part label'; Hint = 'your own name for this board' }
  @{ Key = '4'; Path = 'network.label'; Name = 'Network label'; Hint = 'a label for the network in use, not its Wi-Fi name' }
  @{ Key = '5'; Path = 'network.kind'; Name = 'Network kind'; Hint = 'such as phone hotspot, robot hotspot or router' }
  @{ Key = '6'; Path = 'camera_url'; Name = 'Camera URL'; Hint = 'the full http address of the video stream, as the camera app shows it' }
  @{ Key = '7'; Path = 'robot.address_source'; Name = 'Robot address source'; Hint = 'usb (status line), name (robot name plus .local) or typed'; Choices = @('usb', 'name', 'typed') }
  @{ Key = '8'; Path = 'robot.address'; Name = 'Robot typed address'; Hint = 'used when the source is typed' }
  @{ Key = '9'; Path = 'robot.name'; Name = 'Robot name'; Hint = 'used when the source is name' }
  @{ Key = 'P'; Path = 'robot.serial_port'; Name = 'Serial port'; Hint = 'picked from the ports Windows lists' }
  @{ Key = 'H'; Path = 'robot.check_path'; Name = 'Check path'; Hint = '/ (page check) or /health (health check)'; Choices = @('/', '/health') }
)

function Read-Setup {
  $s = @{}
  foreach ($f in $Fields) { $s[$f.Path] = '' }
  if (Test-Path -LiteralPath $SetupPath) {
    $j = Get-Content -LiteralPath $SetupPath -Raw | ConvertFrom-Json
    foreach ($f in $Fields) {
      $v = $j
      foreach ($part in $f.Path.Split('.')) { if ($null -ne $v) { $v = $v.$part } }
      if ($v) { $s[$f.Path] = [string]$v }
    }
  }
  return $s
}

function Save-Setup($s) {
  $o = [ordered]@{}
  foreach ($f in $Fields) {
    $p = $f.Path.Split('.')
    if ($p.Count -eq 1) { $o[$p[0]] = $s[$f.Path] }
    else {
      if (-not $o.Contains($p[0])) { $o[$p[0]] = [ordered]@{} }
      $o[$p[0]][$p[1]] = $s[$f.Path]
    }
  }
  $o | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $SetupPath -Encoding UTF8
}

function Select-SerialPort {
  $ports = @([System.IO.Ports.SerialPort]::GetPortNames() | Sort-Object -Unique)
  if ($ports.Count -eq 0) { Say '  Windows lists no serial port. Plug in the robot USB cable.'; return '' }
  if ($ports.Count -eq 1) { Say ('  One serial port listed: ' + $ports[0]); return $ports[0] }
  for ($i = 0; $i -lt $ports.Count; $i++) { Say ('  ' + ($i + 1) + '. ' + $ports[$i]) }
  while ($true) {
    $a = (Read-Text '  Number of the robot port (Enter for none)').Trim()
    if (-not $a) { return '' }
    $n = 0
    if ([int]::TryParse($a, [ref]$n) -and $n -ge 1 -and $n -le $ports.Count) { return $ports[$n - 1] }
  }
}

function Edit-Field($s, $f) {
  if ($f.Path -eq 'robot.serial_port') { $s[$f.Path] = Select-SerialPort; Save-Setup $s; return }
  Say ('  ' + $f.Name + ': ' + $f.Hint)
  while ($true) {
    $a = (Read-Text ('  ' + $f.Name)).Trim()
    if ($f.Choices -and $a -and ($f.Choices -notcontains $a)) { Say ('  Type one of: ' + ($f.Choices -join ', ')); continue }
    if ($f.Path -eq 'camera_url' -and $a -and $a -notmatch '^http://[^/\s@]+(/\S*)?$') { Say '  Type a full address that starts with http:// and holds no user name or password.'; continue }
    break
  }
  if ($a) { $s[$f.Path] = $a; Save-Setup $s }
}

# Asks for each missing value the chosen action needs; nothing is assumed.
function Need($s, [string[]]$paths) {
  foreach ($p in $paths) {
    $f = $Fields | Where-Object { $_.Path -eq $p }
    if (-not $s[$p]) { Edit-Field $s $f }
    if (-not $s[$p]) { throw ('Stopped: no value for ' + $f.Name + '.') }
  }
}

function Show-Setup($s) {
  Say ''
  Say 'Setup (saved in the setup file, no password):'
  foreach ($f in $Fields) { Say ('  [' + $f.Key + '] ' + $f.Name + ': ' + $(if ($s[$f.Path]) { $s[$f.Path] } else { '(missing, asked when needed)' })) }
}

# ---- facts read from Windows ----

function Get-WifiAdapter {
  try { Get-NetAdapter -Physical | Where-Object { "$($_.PhysicalMediaType)" -match '802\.11' } | Sort-Object { $_.Status -ne 'Up' } | Select-Object -First 1 } catch { $null }
}

function Get-WifiState {
  $w = @{ joined = $false; bssid = ''; signal = ''; channel = ''; readable = $false }
  try {
    $out = netsh wlan show interfaces
    if ($LASTEXITCODE -ne 0) { return $w }
    $w.readable = $true
    foreach ($l in $out) {
      if ($l -match '^\s*(AP )?BSSID\s*:\s*(\S+)') { if (-not $w.bssid) { $w.bssid = $Matches[2]; $w.joined = $true } }
      elseif ($l -match '^\s*Signal\s*:\s*(\d+%)') { if (-not $w.signal) { $w.signal = $Matches[1] } }
      elseif ($l -match '^\s*Channel\s*:\s*(\d+)') { if (-not $w.channel) { $w.channel = $Matches[1] } }
    }
  } catch { }
  return $w
}

function Get-Connectivity($adapter) {
  if (-not $adapter) { return 'unavailable' }
  try { return "$((Get-NetConnectionProfile -InterfaceIndex $adapter.ifIndex).IPv4Connectivity)" } catch { return 'none' }
}

function Get-LaptopFacts {
  $facts = [ordered]@{ model = 'unavailable'; windows = [Environment]::OSVersion.Version.ToString(); wifi_adapter = 'unavailable'; wifi_driver = 'unavailable'; connectivity = 'unavailable'; power_saving = [ordered]@{} }
  try { $c = Get-CimInstance Win32_ComputerSystem; $facts.model = ($c.Manufacturer + ' ' + $c.Model).Trim() } catch { }
  $a = Get-WifiAdapter
  if ($a) {
    $facts.wifi_adapter = "$($a.InterfaceDescription)"
    $facts.wifi_driver = "$($a.DriverProvider) $($a.DriverVersion) $($a.DriverDate)".Trim()
    $facts.connectivity = Get-Connectivity $a
    try {
      Get-NetAdapterAdvancedProperty -Name $a.Name -AllProperties | Where-Object { "$($_.DisplayName) $($_.RegistryKeyword)" -match 'power|sleep|PnPCapabilities|MIMO' } |
        ForEach-Object { $k = if ($_.DisplayName) { $_.DisplayName } else { $_.RegistryKeyword }; $facts.power_saving[$k] = "$(if ($_.DisplayValue) { $_.DisplayValue } else { $_.RegistryValue })" }
    } catch { }
    try { $facts.power_saving['AllowComputerToTurnOffDevice'] = "$((Get-NetAdapterPowerManagement -Name $a.Name).AllowComputerToTurnOffDevice)" } catch { }
  }
  # Wireless Adapter Settings, Power Saving Mode, of the active power plan.
  try {
    $q = powercfg /query SCHEME_CURRENT 19cbb8fa-5279-450e-9fac-8a3d5fedd0c1 12bbebe6-58d6-4636-95bb-3217ef867c1a
    $idx = @($q | Select-String -Pattern '0x[0-9a-fA-F]{8}\s*$' | ForEach-Object { [Convert]::ToInt32($_.Matches[0].Value.Trim(), 16) })
    if ($idx.Count -ge 2) {
      $facts.power_saving['PowerPlanModePluggedIn'] = '' + $idx[$idx.Count - 2]
      $facts.power_saving['PowerPlanModeOnBattery'] = '' + $idx[$idx.Count - 1]
    }
  } catch { }
  return $facts
}

# ---- robot ----

function Parse-Status($text) {
  if ($text -notmatch '\bmode=') { return $null }
  $h = @{}
  foreach ($m in [regex]::Matches($text, '(\w+)=([^\s,;]+)')) { $h[$m.Groups[1].Value] = $m.Groups[2].Value }
  return $h
}

# A restart shows as an uptime that goes backward, or as the ESP32 boot ROM's own first lines.
function Count-Resets([string[]]$texts) {
  $last = -1.0; $n = 0; $booting = $false
  foreach ($t in $texts) {
    if ($t -match '^(rst:0x|ets [A-Z])') { if (-not $booting) { $n++; $booting = $true; $last = -1.0 }; continue }
    $p = Parse-Status $t
    if ($p -and $p['uptime'] -match '^(\d+(\.\d+)?)') {
      $u = [double]::Parse($Matches[1], [Globalization.CultureInfo]::InvariantCulture)
      if ($u -lt $last) { $n++ }
      $last = $u; $booting = $false
    }
  }
  return $n
}

function Open-Usb($s) {
  if (-not $s['robot.serial_port'] -or (@([System.IO.Ports.SerialPort]::GetPortNames()) -notcontains $s['robot.serial_port'])) {
    $s['robot.serial_port'] = Select-SerialPort
    Save-Setup $s
  }
  if (-not $s['robot.serial_port']) { return $null }
  $u = New-Object UsbReader
  try { $u.Open($s['robot.serial_port'], $UsbBaud) }
  catch { Say ('  Could not open ' + $s['robot.serial_port'] + ': ' + $_.Exception.InnerException.Message); return $null }
  return $u
}

# Host of the robot, from the source named in the setup. The address is read on every run
# because a network may hand out another one next time.
function Get-RobotHost($s, $usb) {
  Need $s @('robot.address_source')
  if ($s['robot.address_source'] -eq 'usb') {
    if ($usb) {
      Say '  Waiting up to 25 s for the robot status line on USB'
      $until = $usb.Elapsed() + 25
      while ($usb.Elapsed() -lt $until) {
        $lines = @($usb.Snapshot())
        for ($i = $lines.Count - 1; $i -ge 0; $i--) {
          $p = Parse-Status $lines[$i].Text
          if ($p -and $p['ip'] -and $p['ip'] -ne '0.0.0.0') { return $p['ip'] }
        }
        Start-Sleep -Milliseconds 300
      }
    }
    Say '  No address arrived on USB.'
    $a = (Read-Text '  Type the robot address for this run').Trim()
    if (-not $a) { throw 'Stopped: no robot address.' }
    return $a
  }
  if ($s['robot.address_source'] -eq 'name') {
    Need $s @('robot.name')
    $name = $s['robot.name'] + '.local'
    try {
      $ip = [Net.Dns]::GetHostAddresses($name) | Where-Object { $_.AddressFamily -eq 'InterNetwork' } | Select-Object -First 1
      if ($ip) { return $ip.IPAddressToString }
    } catch { }
    throw ('Stopped: ' + $name + ' did not resolve. Set the address source to usb or typed.')
  }
  Need $s @('robot.address')
  return $s['robot.address']
}

# ---- compatibility record ----

$StatusRank = @{ untested = 0; failed = 1; works = 2; verified = 3 }

# A status only moves up, so one bad run cannot erase that a part has worked or passed.
function Update-Parts($labels, [string]$status, [string]$runName) {
  $rows = @()
  if (Test-Path -LiteralPath $PartsPath) { $rows = @(Import-Csv -LiteralPath $PartsPath) }
  foreach ($role in $labels.Keys) {
    $row = $rows | Where-Object { $_.role -eq $role -and $_.part -eq $labels[$role] } | Select-Object -First 1
    if (-not $row) {
      $rows += [pscustomobject]@{ role = $role; part = $labels[$role]; status = $status; run_folder = $runName }
    } elseif ($StatusRank[$status] -ge $StatusRank["$($row.status)"]) {
      $row.status = $status; $row.run_folder = $runName
    }
  }
  $rows | Export-Csv -LiteralPath $PartsPath -NoTypeInformation -Encoding UTF8
}

# ---- test run ----

function Invoke-TestRun($s) {
  Need $s @('parts.camera', 'parts.laptop', 'parts.robot_board', 'network.label', 'network.kind', 'camera_url', 'robot.check_path')
  $runName = 'run-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
  $runDir = Join-Path $ResultsRoot $runName
  $sampleDir = Join-Path $runDir 'sample-frames'
  $usb = $null; $vr = $null; $preview = $null; $p1 = $null; $p2 = $null
  try {
    $usb = Open-Usb $s
    $robotHost = Get-RobotHost $s $usb
    $url = 'http://' + $robotHost + $s['robot.check_path']
    $motorOff = Ask-YesNo 'Is the robot motor battery switched OFF?'
    if ($motorOff -eq 'N') { Say '  Warning: switch the motor battery OFF before testing. This tool sends no motor command.' }
    $dataOff = Ask-YesNo 'Is mobile data off on every phone in use?'
    while ($true) {
      $first = [Checker]::Once($url)
      if ($first.Ok) { break }
      Say ('  The robot did not answer at ' + $url + ': ' + $first.Status)
      if ((Read-Key1 '  Enter to try again, Q to give up') -eq 'Q') { throw 'Stopped: the robot did not answer.' }
    }
    Say '  Reading laptop facts'
    $facts = Get-LaptopFacts
    New-Item -ItemType Directory -Force -Path $sampleDir | Out-Null

    Say ''
    Say ('Part 1 of 2: ' + $RobotOnlySeconds + ' seconds of ESP32 checks alone')
    $p1 = New-Object Checker
    $p1.Start($url, $RobotOnlySeconds, 'robot-only')
    $seen = 0
    while (-not $p1.Done) {
      Start-Sleep -Milliseconds 300
      $snap = @($p1.Snapshot())
      for (; $seen -lt $snap.Count; $seen++) { if (-not $snap[$seen].Ok) { Say ('  Missed reply at ' + (Stamp $snap[$seen].T) + ': ' + $snap[$seen].Status) } }
    }
    $p1.Join()

    Say ''
    Say ('Part 2 of 2: ' + $VideoSeconds + ' seconds of video plus ESP32 checks')
    Say '  Keep the camera on something you can see. Wave at it at 0:30 and again at 1:30.'
    $vr = New-Object VideoReader
    $p2 = New-Object Checker
    $sampleTimes = [double[]]@(2, 17, 32, 47, 62, 77, 92, 107 | Where-Object { $_ -lt $VideoSeconds })
    $vr.Start($s['camera_url'], $sampleDir, $sampleTimes)
    $p2.Start($url, $VideoSeconds, 'video-and-robot')
    $preview = New-Object Preview
    $preview.Start($vr, $p2)
    $seen = 0; $lastSec = 0; $waved = @{}
    while ($vr.Elapsed() -lt $VideoSeconds) {
      Start-Sleep -Milliseconds 250
      $el = $vr.Elapsed()
      $snap = @($p2.Snapshot())
      for (; $seen -lt $snap.Count; $seen++) { if (-not $snap[$seen].Ok) { Say ('  [' + (Stamp $snap[$seen].T) + '] Missed reply: ' + $snap[$seen].Status) } }
      foreach ($wt in 30, 90) { if ($VideoSeconds -gt ($wt + 5) -and $el -ge $wt -and -not $waved[$wt]) { $waved[$wt] = $true; Say ('  [' + (Stamp $el) + '] WAVE AT THE CAMERA NOW') } }
      $sec = [int][math]::Floor($el)
      if ($sec -ne $lastSec -and $sec % 10 -eq 0) {
        $lastSec = $sec
        $now = [Rules]::Rate([double[]]$vr.Times(), $el)
        Say ('  [' + (Stamp $el) + '] frames: ' + $now.Frames + ', waits of 1.00 s or more: ' + $now.LongWaits)
      }
    }
    $videoError = $vr.Error
    $vr.Stop()
    $preview.Close()
    $p2.Join()
  } finally {
    if ($p1) { $p1.Stop() }
    if ($p2) { $p2.Stop() }
    if ($vr) { $vr.Stop() }
    if ($preview) { $preview.Close() }
    if ($usb) { $usb.Close() }
  }

  $frames = @($vr.Snapshot() | Where-Object { $_.T -le $VideoSeconds })
  $score = [Rules]::Rate([double[]]$vr.Times(), $VideoSeconds)
  $r1 = @($p1.Snapshot()); $r2 = @($p2.Snapshot())
  $miss1 = @($r1 | Where-Object { -not $_.Ok }).Count
  $miss2 = @($r2 | Where-Object { -not $_.Ok }).Count
  $usbLines = @()
  if ($usb) { $usbLines = @($usb.Snapshot()) }
  $resets = [math]::Max((Count-Resets @($usbLines | ForEach-Object { $_.Text })), (Count-Resets @(($r1 + $r2) | ForEach-Object { $_.Body })))
  $qualities = @(Get-ChildItem -LiteralPath $sampleDir -Filter *.jpg | ForEach-Object { [Probe]::JpegQuality([IO.File]::ReadAllBytes($_.FullName)) } | Where-Object { $_ -ge 0 } | Sort-Object -Unique)
  $quality = if ($qualities.Count -eq 0) { 'unavailable' } elseif ($qualities.Count -eq 1) { '' + $qualities[0] } else { '' + $qualities[0] + ' to ' + $qualities[-1] }
  $full = ($RobotOnlySeconds -ge 30 -and $VideoSeconds -ge 120)

  $reasons = @()
  if ($r2.Count -eq 0) { $reasons += 'No ESP32 check ran while the video ran.' }
  if ($miss2 -gt 0) { $reasons += "Missed $miss2 of $($r2.Count) ESP32 checks while the video ran (needs 0)." }
  if ($score.Frames -eq 0) { $reasons += 'No video frames arrived.' }
  else {
    if ($score.FirstFrame -gt 5) { $reasons += "First frame after $(Num $score.FirstFrame) s (needs 5 s or less)." }
    if ($score.LongWaits -gt 0) { $reasons += "$($score.LongWaits) waits of 1.00 s or more after the first frame, longest $(Num $score.MaxWait) s (needs none)." }
  }
  $passed = ($reasons.Count -eq 0 -and $full)
  if (-not $full) { $reasons += 'Shortened run: it cannot PASS.' }
  $verdict = if ($passed) { 'PASS' } else { 'FAIL' }

  $labels = [ordered]@{ camera = $s['parts.camera']; network = $s['network.label']; laptop = $s['parts.laptop']; robot_board = $s['parts.robot_board'] }
  $run = [ordered]@{
    run = $runName; verdict = $verdict; full_length = $full; parts = $labels; network_kind = $s['network.kind']
    check_path = $s['robot.check_path']; address_source = $s['robot.address_source']
    motor_battery_off = $motorOff; mobile_data_off = $dataOff; laptop_facts = $facts
    resolution = $(if ($vr.Width) { "$($vr.Width)x$($vr.Height)" } else { 'none' }); jpeg_quality = $quality
    connect_s = [math]::Round($vr.ConnectT, 3); first_frame_s = [math]::Round($score.FirstFrame, 3)
    frames = $score.Frames; long_waits = $score.LongWaits; max_wait_s = $score.MaxWait; video_seconds = $VideoSeconds
    robot_only_checks = $r1.Count; robot_only_missed = $miss1; checks = $r2.Count; missed = $miss2; skipped_ticks = $p2.Skipped
    robot_resets = $resets; usb_monitored = [bool]$usb; video_error = $videoError
  }
  $run | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $runDir 'run.json') -Encoding UTF8

  ($r1 + $r2) | ForEach-Object { [pscustomobject]@{ phase = $_.Phase; seconds_into_phase = (Num $_.T); status = $_.Status; reply_ms = $_.Ms; ok = $_.Ok } } |
    Export-Csv -NoTypeInformation -LiteralPath (Join-Path $runDir 'robot-replies.csv')
  $prev = 0.0
  $frames | ForEach-Object {
    [pscustomobject]@{ seconds = $_.T.ToString('0.000', [Globalization.CultureInfo]::InvariantCulture); gap_since_previous = ($_.T - $prev).ToString('0.000', [Globalization.CultureInfo]::InvariantCulture); bytes = $_.Bytes; socket_read = $_.Read }
    $prev = $_.T
  } | Export-Csv -NoTypeInformation -LiteralPath (Join-Path $runDir 'video-frames.csv')
  if ($usbLines.Count) { $usbLines | ForEach-Object { (Num $_.T) + ' ' + $_.Text } | Set-Content -LiteralPath (Join-Path $runDir 'usb.txt') -Encoding UTF8 }

  $lines = @("HarveyRobot test run: $verdict", "Run: $runName")
  $lines += "Parts: camera [$($labels.camera)], network [$($labels.network), $($s['network.kind'])], laptop [$($labels.laptop)], robot board [$($labels.robot_board)]"
  $lines += "Motor battery OFF: $motorOff. Mobile data off: $dataOff. Laptop connectivity: $($facts.connectivity)."
  $lines += "Laptop: $($facts.model); Wi-Fi $($facts.wifi_adapter); driver $($facts.wifi_driver)"
  $lines += "Video: connected at $(if ($vr.ConnectT -ge 0) { (Num $vr.ConnectT) + ' s' } else { 'never' }), first frame at $(if ($score.Frames) { (Num $score.FirstFrame) + ' s' } else { 'never' }), $($score.Frames) frames in $VideoSeconds s, $($run.resolution), JPEG quality $quality"
  $lines += "Waits of 1.00 s or more after the first frame, open end included: $($score.LongWaits) (longest $(Num $score.MaxWait) s)"
  $lines += "ESP32 checks (GET $($s['robot.check_path'])): $($r2.Count - $miss2) of $($r2.Count) answered with video, $($p2.Skipped) ticks skipped; $($r1.Count - $miss1) of $($r1.Count) answered alone"
  $lines += "ESP32 restarts seen: $resets$(if (-not $usb) { ' (USB not monitored)' })"
  if ($resets -gt 0) { $lines += 'Note: the ESP32 restarted during this run.' }
  if ($videoError) { $lines += "Note: $videoError" }
  foreach ($r in $reasons) { $lines += "Reason: $r" }
  $lines | Set-Content -LiteralPath (Join-Path $runDir 'summary.txt') -Encoding UTF8

  if ($full) {
    $status = if ($passed) { 'verified' } elseif ($score.Frames -gt 0 -and $miss2 -lt $r2.Count) { 'works' } else { 'failed' }
    Update-Parts $labels $status $runName
  }

  Say ''
  foreach ($l in $lines) { Say (' ' + $l) }
  Say ''
  if ($passed) { Write-Host ' RESULT: PASS' -ForegroundColor Green } else { Write-Host ' RESULT: FAIL' -ForegroundColor Red }
  Say (' Results are in: ' + $runDir)
}

# ---- check mode ----

function Invoke-Check($s, [string]$stage) {
  Need $s @('parts.camera', 'parts.laptop', 'network.label', 'network.kind', 'camera_url')
  $camera = [Uri]$s['camera_url']
  $usb = $null; $robotHost = ''
  $seconds = $CheckMinutes * 60
  $full = $CheckMinutes -ge 10
  try {
    if ($stage -eq 'B') {
      Need $s @('parts.robot_board')
      $usb = Open-Usb $s
      if (-not $usb) { throw 'Stopped: stage B needs the robot on USB.' }
      $robotHost = Get-RobotHost $s $usb
    }
    $motorOff = Ask-YesNo 'Is the robot motor battery switched OFF?'
    $dataOff = Ask-YesNo 'Is mobile data off on every phone in use?'
    $name = 'check-' + $stage + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
    $dir = Join-Path $ResultsRoot $name
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $log = Join-Path $dir 'check-log.csv'
    $adapter = Get-WifiAdapter
    $facts = Get-LaptopFacts
    Say ('Stage ' + $stage + ': ' + $CheckMinutes + ' minutes. Leave the laptop, the camera app and the network alone.')

    $started = Get-Date
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $samples = @(); $camTries = @(); $robotTries = @(); $firstBssid = ''; $nextReach = 0; $usbFrom = 0.0
    if ($usb) { $usbFrom = $usb.Elapsed() }
    for ($at = 0; $at -lt $seconds; $at += 5) {
      while ($sw.Elapsed.TotalSeconds -lt $at) { Start-Sleep -Milliseconds 100 }
      $w = Get-WifiState
      if (-not $firstBssid) { $firstBssid = $w.bssid }
      $row = [pscustomobject]@{ seconds = $at; wifi_readable = $w.readable; joined = $w.joined; bssid = $w.bssid; same_bssid = ($w.joined -and $w.bssid -eq $firstBssid); signal = $w.signal; channel = $w.channel; connectivity = (Get-Connectivity $adapter); camera_reach = ''; robot_health = '' }
      # One read-only try per device per minute, and no other request.
      if ($at -ge $nextReach) {
        $nextReach += 60
        $ok = [Probe]::Reach($camera.Host, $camera.Port, 1500)
        $camTries += $ok; $row.camera_reach = $(if ($ok) { 'ok' } else { 'no' })
        if ($stage -eq 'B') {
          $h = [Checker]::Once('http://' + $robotHost + '/health')
          $robotTries += $h.Ok; $row.robot_health = $h.Status
        }
        Say ('  [' + (Stamp $at) + '] joined: ' + $w.joined + ', ' + $row.connectivity + ', camera: ' + $row.camera_reach + $(if ($stage -eq 'B') { ', robot: ' + $row.robot_health }))
      }
      $samples += $row
      $row | Export-Csv -NoTypeInformation -Append -LiteralPath $log
    }
    while ($sw.Elapsed.TotalSeconds -lt $seconds) { Start-Sleep -Milliseconds 100 }

    $events = @()
    $eventsReadable = $true
    try { $events = @(Get-WinEvent -FilterHashtable @{ LogName = 'Microsoft-Windows-WLAN-AutoConfig/Operational'; Id = 8003; StartTime = $started } -ErrorAction Stop) }
    catch { if ($_.FullyQualifiedErrorId -notmatch 'NoMatchingEventsFound') { $eventsReadable = $false } }
    if ($events.Count) { $events | ForEach-Object { [pscustomobject]@{ time = $_.TimeCreated.ToString('s'); event_id = $_.Id } } | Export-Csv -NoTypeInformation -LiteralPath (Join-Path $dir 'disconnect-events.csv') }
    $usbLines = @()
    if ($usb) {
      $usbLines = @($usb.Snapshot() | Where-Object { $_.T -ge $usbFrom })
      $usbLines | ForEach-Object { (Num ($_.T - $usbFrom)) + ' ' + $_.Text } | Set-Content -LiteralPath (Join-Path $dir 'usb.txt') -Encoding UTF8
    }
  } finally {
    if ($usb) { $usb.Close() }
  }

  $reasons = @()
  if (@($samples | Where-Object { -not $_.wifi_readable }).Count) { $reasons += 'Windows did not report the Wi-Fi state (check that location access is on for desktop apps).' }
  $off = @($samples | Where-Object { -not $_.joined }).Count
  if ($off) { $reasons += "The laptop was not on a Wi-Fi network in $off of $($samples.Count) samples." }
  $moved = @($samples | Where-Object { $_.joined -and -not $_.same_bssid }).Count
  if ($moved) { $reasons += "$moved of $($samples.Count) samples were not on the same network host." }
  if (-not $eventsReadable) { $reasons += 'The Wi-Fi event log could not be read.' }
  if ($events.Count) { $reasons += "$($events.Count) disconnect events." }
  $notLocal = @($samples | Where-Object { $_.connectivity -ne 'LocalNetwork' -and $_.connectivity -ne 'NoTraffic' }).Count
  if ($notLocal) { $reasons += "$notLocal of $($samples.Count) samples were not local-only." }
  $camOk = @($camTries | Where-Object { $_ }).Count
  if ($camOk -lt $camTries.Count) { $reasons += "The camera answered $camOk of $($camTries.Count) connects." }
  $isolated = ($camTries.Count -gt 0 -and $camOk -eq 0 -and $moved -eq 0 -and $off -eq 0)
  $usbText = ''
  if ($stage -eq 'B') {
    $robotOk = @($robotTries | Where-Object { $_ }).Count
    if ($robotOk -lt $robotTries.Count) { $reasons += "The robot answered $robotOk of $($robotTries.Count) health requests." }
    $st = @($usbLines | ForEach-Object { Parse-Status $_.Text } | Where-Object { $_ })
    $joined = @($st | Where-Object { $_['joined'] -eq 'yes' })
    $ips = @($joined | ForEach-Object { $_['ip'] } | Sort-Object -Unique)
    $want = [int][math]::Floor($seconds / 10) - 1
    if ($st.Count -lt $want) { $reasons += "Only $($st.Count) USB status lines arrived (expected at least $want)." }
    if ($joined.Count -lt $st.Count) { $reasons += "$($st.Count - $joined.Count) of $($st.Count) status lines were not joined." }
    if ($ips.Count -gt 1) { $reasons += 'The robot address changed during the check.' }
    $resets = Count-Resets @($usbLines | ForEach-Object { $_.Text })
    if ($resets) { $reasons += "The ESP32 restarted $resets times." }
    $usbText = "USB status lines: $($st.Count), joined: $($joined.Count)"
  }
  $passed = ($reasons.Count -eq 0 -and $full)
  if (-not $full) { $reasons += 'Shortened check: it cannot PASS.' }
  $verdict = if ($passed) { 'PASS' } else { 'FAIL' }

  $lines = @("HarveyRobot stage $stage check: $verdict", "Check: $name, $CheckMinutes minutes")
  $lines += "Parts: camera [$($s['parts.camera'])], network [$($s['network.label']), $($s['network.kind'])], laptop [$($s['parts.laptop'])]$(if ($stage -eq 'B') { ", robot board [$($s['parts.robot_board'])]" })"
  $lines += "Motor battery OFF: $motorOff. Mobile data off: $dataOff."
  $lines += "Laptop: $($facts.model); Wi-Fi $($facts.wifi_adapter); driver $($facts.wifi_driver)"
  $lines += "Samples: $($samples.Count), disconnect events: $($events.Count)"
  $lines += "Camera connects: $camOk of $($camTries.Count)$(if ($stage -eq 'B') { "; robot health requests: $robotOk of $($robotTries.Count)" })"
  if ($usbText) { $lines += $usbText }
  if ($isolated) { $lines += 'No camera connect succeeded while the laptop stayed joined. The network may isolate its devices: first confirm the camera app is in front and its shown address is in the laptop''s range.' }
  foreach ($r in $reasons) { $lines += "Reason: $r" }
  $lines | Set-Content -LiteralPath (Join-Path $dir 'summary.txt') -Encoding UTF8
  Say ''
  foreach ($l in $lines) { Say (' ' + $l) }
  if ($passed) { Write-Host ' RESULT: PASS' -ForegroundColor Green } else { Write-Host ' RESULT: FAIL' -ForegroundColor Red }
  Say (' Results are in: ' + $dir)
}

# ---- robot Wi-Fi settings ----

# Prints robot lines until one matches, returning it, or returns '' after the time limit.
function Wait-RobotLine($usb, [ref]$seen, [string]$pattern, [double]$seconds, [string]$hide) {
  $until = $usb.Elapsed() + $seconds
  while ($usb.Elapsed() -lt $until) {
    $lines = @($usb.Snapshot())
    while ($seen.Value -lt $lines.Count) {
      $text = $lines[$seen.Value].Text
      $seen.Value++
      if ($hide) { $text = $text.Replace($hide, '********') }
      if ($text -notmatch '^mode=') { Say ('  robot> ' + $text) }
      if ($text -match $pattern) { if ($text -match '^mode=') { Say ('  robot> ' + $text) }; return $text }
    }
    Start-Sleep -Milliseconds 100
  }
  return ''
}

function Invoke-RobotWifi($s) {
  $usb = Open-Usb $s
  if (-not $usb) { throw 'Stopped: the robot is not on USB.' }
  $password = $null
  try {
    $name = Read-Text '  Wi-Fi network name the robot should join'
    $bytes = [Text.Encoding]::UTF8.GetByteCount($name)
    if ($bytes -lt 1 -or $bytes -gt 32) { throw 'Stopped: a network name is 1 to 32 bytes.' }
    $secure = Read-Host '  Wi-Fi password' -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { $password = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
    if (-not (($password.Length -ge 8 -and $password.Length -le 63) -or $password -match '^[0-9a-fA-F]{64}$')) { throw 'Stopped: a password is 8 to 63 characters, or 64 hexadecimal digits.' }

    # The board takes commands only once it has printed a status line.
    Say '  Waiting up to 30 s for the robot status line'
    $seen = 0
    if (-not (Wait-RobotLine $usb ([ref]$seen) '^mode=' 30 $password)) { throw 'Stopped: no status line. Check the port and that the robot runs firmware that takes USB settings.' }
    $seen = @($usb.Snapshot()).Count
    $usb.Send("set network $name")
    # The password goes only after the board asks for it, so it can never be read as a command.
    $reply = Wait-RobotLine $usb ([ref]$seen) 'Send the password|^Error:' 5 $password
    if ($reply -notmatch 'Send the password') { throw 'Stopped: the robot did not ask for the password, so it was not sent.' }
    $usb.Send($password)
    $reply = Wait-RobotLine $usb ([ref]$seen) '^Done\.|^Cancelled\.|^Error:' 10 $password
    if ($reply -notmatch '^Done\.') { throw 'Stopped: the robot did not confirm the save.' }
    Say '  Saved on the robot. It restarts and tries the network, about 20 s.'
    if (-not (Wait-RobotLine $usb ([ref]$seen) '^mode=' 30 $password)) { Say '  No status line after the restart.' }
  } finally {
    $password = $null
    $usb.Close()
  }
}

# ---- compare and self-check ----

function Get-FrameTimes([string]$dir) {
  $csv = Join-Path $dir 'video-frames.csv'
  if (-not (Test-Path -LiteralPath $csv)) { return @() }
  return @(Import-Csv -LiteralPath $csv | ForEach-Object { [double]::Parse($_.seconds, [Globalization.CultureInfo]::InvariantCulture) })
}

function Get-RunInfo([string]$dir) {
  $json = Join-Path $dir 'run.json'
  $run = $null
  if (Test-Path -LiteralPath $json) { $run = Get-Content -LiteralPath $json -Raw | ConvertFrom-Json }
  $window = 120
  if ($run) { $window = $run.video_seconds }
  $score = [Rules]::Rate([double[]](Get-FrameTimes $dir), $window)
  # Runs from the first tester have no run.json: their parts are unknown.
  $missed = 'unknown'
  $replies = Join-Path $dir 'robot-replies.csv'
  if (Test-Path -LiteralPath $replies) { $missed = @(Import-Csv -LiteralPath $replies | Where-Object { $_.phase -eq 'video-and-robot' -and $_.ok -ne 'True' }).Count }
  return @{ name = (Split-Path -Leaf $dir); run = $run; score = $score; missed = $missed }
}

function Show-Compare([string]$dirA, [string]$dirB) {
  $a = Get-RunInfo $dirA; $b = Get-RunInfo $dirB
  $rows = @()
  function Row($what, $x, $y) { [pscustomobject]@{ item = $what; first = "$x"; second = "$y" } }
  $rows += Row 'run' $a.name $b.name
  $differ = @(); $unknown = @(); $other = @()
  foreach ($role in 'camera', 'network', 'laptop', 'robot_board') {
    $x = if ($a.run) { $a.run.parts.$role } else { 'unknown' }
    $y = if ($b.run) { $b.run.parts.$role } else { 'unknown' }
    $rows += Row ($role.Replace('_', ' ')) $x $y
    if (-not $a.run -or -not $b.run) { $unknown += $role.Replace('_', ' ') }
    elseif ($x -cne $y) { $differ += $role.Replace('_', ' ') }
  }
  if ($a.run -and $b.run) {
    $fa = $a.run.laptop_facts; $fb = $b.run.laptop_facts
    # A different machine or adapter under the same label is still a swapped laptop.
    if (($differ -notcontains 'laptop') -and ($fa.model -ne $fb.model -or $fa.wifi_adapter -ne $fb.wifi_adapter)) { $differ += 'laptop' }
    foreach ($k in 'network_kind', 'check_path', 'resolution', 'jpeg_quality', 'motor_battery_off', 'mobile_data_off') {
      $rows += Row ($k.Replace('_', ' ')) $a.run.$k $b.run.$k
      if ("$($a.run.$k)" -ne "$($b.run.$k)") { $other += $k.Replace('_', ' ') }
    }
    $rows += Row 'Wi-Fi driver' $fa.wifi_driver $fb.wifi_driver
    $pa = ($fa.power_saving | ConvertTo-Json -Compress); $pb = ($fb.power_saving | ConvertTo-Json -Compress)
    if ($fa.wifi_driver -ne $fb.wifi_driver) { $other += 'Wi-Fi driver' }
    if ($pa -ne $pb) { $other += 'adapter power saving' }
    $rows += Row 'verdict' $a.run.verdict $b.run.verdict
  }
  $rows += Row 'first frame (s)' (Num $a.score.FirstFrame) (Num $b.score.FirstFrame)
  $rows += Row 'frames' $a.score.Frames $b.score.Frames
  $rows += Row 'waits of 1.00 s or more' $a.score.LongWaits $b.score.LongWaits
  $rows += Row 'longest wait (s)' (Num $a.score.MaxWait) (Num $b.score.MaxWait)
  $rows += Row 'missed ESP32 checks' $a.missed $b.missed
  ($rows | Format-Table item, first, second -AutoSize -Wrap | Out-String).TrimEnd() | Write-Host
  Say ''
  if ($unknown.Count) { Say 'Parts unknown: at least one run records no part labels.' }
  elseif ($differ.Count) { Say ('Parts that differ: ' + ($differ -join ', ')) }
  else { Say 'Parts that differ: none' }
  if ($other.Count) { Say ('Settings that differ: ' + ($other -join ', ')) }
  if ($differ.Count -gt 1) { Write-Host 'WARNING: more than one part differs, so a change in the result cannot be tied to one of them.' -ForegroundColor Yellow }
}

function Get-RunDirs {
  if (-not (Test-Path -LiteralPath $ResultsRoot)) { return @() }
  return @(Get-ChildItem -LiteralPath $ResultsRoot -Directory -Filter 'run-*' | Sort-Object Name)
}

function Invoke-Compare {
  $dirs = @(Get-RunDirs)
  if ($dirs.Count -lt 2) { Say 'Compare needs two run folders in the results folder.'; return }
  for ($i = 0; $i -lt $dirs.Count; $i++) { Say ('  ' + ($i + 1) + '. ' + $dirs[$i].Name) }
  $pick = @()
  foreach ($q in 'First run number (the old part)', 'Second run number (the new part)') {
    $n = 0
    while (-not ($n -ge 1 -and $n -le $dirs.Count)) {
      $a = (Read-Text ('  ' + $q + ' (Enter to go back)')).Trim()
      if (-not $a) { return }
      [void][int]::TryParse($a, [ref]$n)
    }
    $pick += $dirs[$n - 1].FullName
  }
  Show-Compare $pick[0] $pick[1]
}

if ($SelfCheck) {
  $dirs = if ($Runs.Count) { @($Runs) } else { @(Get-RunDirs | ForEach-Object { $_.FullName }) }
  if ($dirs.Count -eq 0) { Say ('No run folders in ' + $ResultsRoot); exit 1 }
  Say 'Offline self-check: saved frame times re-scored over a 120 s window. Nothing is contacted.'
  foreach ($d in $dirs) {
    $i = Get-RunInfo $d
    if ($i.score.Frames -eq 0) { Say ('  ' + $i.name + ': no frames'); continue }
    Say ('  ' + $i.name + ': first frame ' + (Num $i.score.FirstFrame) + ' s; ' + $i.score.LongWaits + ' waits of 1.00 s or more after it, open end included (max ' + (Num $i.score.MaxWait) + ' s)')
  }
  exit 0
}

$setup = Read-Setup
while ($true) {
  Show-Setup $setup
  $k = Read-Key1 'Press a key shown in brackets to edit that value, or Enter to keep and continue'
  if ($k) {
    $f = $Fields | Where-Object { $_.Key -eq $k }
    if ($f) { Edit-Field $setup $f }
    continue
  }
  Say ''
  Say '  [C] Check (stage A or B)  [T] Test run  [R] Robot Wi-Fi settings  [M] Compare two runs  [S] Setup  [Q] Quit'
  $k = ''
  while ('C', 'T', 'R', 'M', 'S', 'Q' -notcontains $k) { $k = Read-Key1 'Choose' }
  if ($k -eq 'Q') { break }
  if ($k -eq 'S') { continue }
  try {
    if ($k -eq 'C') {
      $stage = ''
      while ('A', 'B' -notcontains $stage) { $stage = Read-Key1 'Stage A (before the robot joins) or B (robot joined, on USB)' }
      Invoke-Check $setup $stage
    }
    if ($k -eq 'T') { Invoke-TestRun $setup }
    if ($k -eq 'R') { Invoke-RobotWifi $setup }
    if ($k -eq 'M') { Invoke-Compare }
  } catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
  }
}
