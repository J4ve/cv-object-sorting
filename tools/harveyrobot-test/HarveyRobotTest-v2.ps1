# HarveyRobot test tool v2. Windows PowerShell 5.1, installs nothing, needs no Internet.
# The robot requests are GET /cmd?d=S&s=0 (stop, the test run's default), GET / and GET /health.
# Only the wheels-up test also sends GET /cmd?d=F&s=150, which spins the wheels, after its
# warning and typed confirmation. The only USB command that changes anything is the network save
# typed in "robot Wi-Fi settings".
# Addresses, ports and part names come from the setup file or are asked for, never built in.
param(
  [string]$SetupPath = '',
  [string]$ResultsRoot = '',
  [string]$PartsPath = '',
  [string]$ThresholdsPath = '',
  # Open no serial port, for a computer whose ports are not the robot's.
  [switch]$NoUsb,
  # Re-score the saved files of earlier runs. Contacts nothing.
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
if (-not $ThresholdsPath) { $ThresholdsPath = Join-Path $here 'HarveyRobotTest-thresholds.json' }

# The USB command lines, replies and baud rate belong to firmware/HarveyRobot.
$UsbBaud = 115200

$code = @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.IO.Ports;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

public static class Rules {
  // The only two requests that use /cmd. No setting, address or typed value is ever part of them.
  public const string StopPath = "/cmd?d=S&s=0";
  // Sent by the wheels-up test alone. 150 is the drive loop's speed (src/robot/run.py).
  public const string ForwardPath = "/cmd?d=F&s=150";

  public static string CheckPath(string choice) {
    if (choice == "/" || choice == "/health") return choice;
    return StopPath;
  }

  // A host that held a slash, ? or # would put its own path in front of the chosen one.
  public static string CheckUrl(string host, string choice) { return Url(host, CheckPath(choice)); }

  public static string Url(string host, string path) {
    if (host == null || !Regex.IsMatch(host, @"\A[A-Za-z0-9][A-Za-z0-9.\-]*(:[0-9]{1,5})?\z"))
      throw new ArgumentException("The robot address must be an IP address or a host name, optionally with :port.");
    return "http://" + host + path;
  }

  // Linear interpolation between the two closest ranks, as Excel's PERCENTILE.INC does it.
  public static double Percentile(double[] values, double p) {
    double[] v = (double[])values.Clone();
    Array.Sort(v);
    double at = (v.Length - 1) * p;
    int low = (int)Math.Floor(at);
    int high = Math.Min(low + 1, v.Length - 1);
    return v[low] + (v[high] - v[low]) * (at - low);
  }

  // Under this many grey levels (of 255) between dark and bright the camera did not see the
  // flashes, and crossings of the midpoint would be sensor noise.
  public const double MinContrast = 10;
  public const double SeenWithin = 2.0;
  const double UnseenCost = 2.0;

  // Seconds from each flash start to the first bright frame that answers it, or -1 for unseen.
  public static double[] FlashAges(double[] t, double[] brightness, double[] flash) {
    double[] ages = new double[flash.Length];
    for (int i = 0; i < ages.Length; i++) ages[i] = -1;
    if (t.Length < 2 || flash.Length == 0) return ages;
    // A flash is white for about a fifth of the time, so the median is a dark frame.
    double dark = Percentile(brightness, 0.5), bright = Percentile(brightness, 0.95);
    if (bright - dark < MinContrast) return ages;
    double mid = (dark + bright) / 2;
    List<double> rise = new List<double>();
    for (int j = 1; j < t.Length; j++) if (brightness[j] >= mid && brightness[j - 1] < mid) rise.Add(t[j]);

    // Flashes are closer together than the 2 s limit, so "the first crossing after the start"
    // can name the previous flash's crossing. The flash spacing is random and the camera's delay
    // is nearly steady, so take the in-order pairing whose ages change least between flashes.
    List<int> fi = new List<int>(), ri = new List<int>(), back = new List<int>();
    List<double> cost = new List<double>(), age = new List<double>();
    double best = UnseenCost * flash.Length;
    int bestEnd = -1;
    for (int i = 0; i < flash.Length; i++)
      for (int j = 0; j < rise.Count; j++) {
        double a = rise[j] - flash[i];
        if (a <= 0 || a > SeenWithin) continue;
        double c = UnseenCost * i;
        int from = -1;
        for (int k = 0; k < fi.Count; k++) {
          if (fi[k] >= i || ri[k] >= j) continue;
          double via = cost[k] + Math.Abs(a - age[k]) + UnseenCost * (i - fi[k] - 1);
          if (via < c) { c = via; from = k; }
        }
        fi.Add(i); ri.Add(j); age.Add(a); cost.Add(c); back.Add(from);
        double total = c + UnseenCost * (flash.Length - 1 - i);
        if (total < best) { best = total; bestEnd = cost.Count - 1; }
      }
    for (int k = bestEnd; k >= 0; k = back[k]) ages[fi[k]] = age[k];
    return ages;
  }

  // Mean grey level of one JPEG picture, 0 to 255, or -1 when it cannot be decoded.
  static double Brightness(byte[] jpeg) {
    try {
      using (Image full = Image.FromStream(new MemoryStream(jpeg)))
      using (Bitmap small = new Bitmap(64, 36, PixelFormat.Format24bppRgb)) {
        using (Graphics g = Graphics.FromImage(small)) {
          g.InterpolationMode = InterpolationMode.HighQualityBilinear;
          g.DrawImage(full, 0, 0, small.Width, small.Height);
        }
        BitmapData d = small.LockBits(new Rectangle(0, 0, small.Width, small.Height), ImageLockMode.ReadOnly, PixelFormat.Format24bppRgb);
        byte[] px = new byte[d.Stride * d.Height];
        Marshal.Copy(d.Scan0, px, 0, px.Length);
        small.UnlockBits(d);
        double sum = 0;
        for (int y = 0; y < d.Height; y++)
          for (int x = 0; x < d.Width; x++) {
            int o = y * d.Stride + x * 3;
            sum += 0.114 * px[o] + 0.587 * px[o + 1] + 0.299 * px[o + 2];
          }
        return sum / (d.Width * d.Height);
      }
    // GDI+ reports a damaged picture as ArgumentException, OutOfMemoryException or ExternalException,
    // and one bad frame must not cost the run its results.
    } catch (Exception) { return -1; }
  }

  // Called after the video window has closed, so it cannot delay the reading of a frame.
  public static double[] BrightnessOf(Frame[] frames) {
    double[] b = new double[frames.Length];
    Parallel.For(0, frames.Length, delegate(int i) { b[i] = Brightness(frames[i].Jpeg); });
    for (int i = 0; i < b.Length; i++) if (b[i] < 0) b[i] = i > 0 ? b[i - 1] : 0;
    return b;
  }
}

public class Reply { public string Phase; public double T; public string Status; public int Ms; public bool Ok; public string Body = ""; }

public class Checker {
  public const int LimitMs = 1500;
  public const int TickMs = 100;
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
        // A redirect would let the other end choose the next path, /cmd included.
        q.Proxy = null; q.KeepAlive = false; q.AllowAutoRedirect = false; q.Timeout = LimitMs; q.ReadWriteTimeout = LimitMs;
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
      for (long due = 0; due < seconds * 1000L && !stop; due += TickMs) {
        while (sw.ElapsedMilliseconds < due && !stop) Thread.Sleep(1);
        if (stop) break;
        // A tick that finds the last request still running, or that is a whole period late, is
        // skipped and never queued, so a slow reply cannot cause a burst.
        if ((request != null && request.IsAlive) || sw.ElapsedMilliseconds >= due + TickMs) { Skipped++; continue; }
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

public class Command { public string Step; public string Path; public double Sent; public double Replied = -1; public string Status = ""; public bool Ok; }

// The stop test and the watchdog test, on their own thread so that printing or a held window
// cannot delay a stop. Whatever ends the sequence, a stop is the last request the robot gets.
public class WheelsUp {
  public const int ForwardMs = 1000, StopWaitMs = 3000, SilentMs = 3000;

  [StructLayout(LayoutKind.Explicit, Size = 20)]
  struct InputRecord { [FieldOffset(0)] public ushort EventType; [FieldOffset(4)] public int KeyDown; }
  delegate bool CtrlHandler(uint type);
  const uint CtrlBreak = 1;
  [DllImport("kernel32.dll")] static extern IntPtr GetStdHandle(int which);
  [DllImport("kernel32.dll")] static extern bool GetNumberOfConsoleInputEvents(IntPtr input, out uint count);
  [DllImport("kernel32.dll", EntryPoint = "ReadConsoleInputW")] static extern bool ReadConsoleInput(IntPtr input, out InputRecord record, uint length, out uint read);
  [DllImport("kernel32.dll")] static extern bool SetConsoleCtrlHandler(CtrlHandler handler, bool add);

  readonly string stopUrl, forwardUrl;
  readonly List<Command> log = new List<Command>();
  readonly List<Thread> forwards = new List<Thread>();
  readonly Stopwatch sw = new Stopwatch();
  Thread th, stopThread;
  Command lastStop;
  bool forwardSinceStop;
  CtrlHandler onInterrupt;
  volatile bool abort;
  public volatile bool Done, KeyStopped, StopTestDone, Completed, Unanswered;
  public volatile string Phase = "", Error = "";

  public WheelsUp(string host) {
    stopUrl = Rules.Url(host, Rules.StopPath);
    forwardUrl = Rules.Url(host, Rules.ForwardPath);
  }

  // True once for any key pressed down, modifier keys and Ctrl+C included, which
  // Console.KeyAvailable would pass over.
  public static bool KeyPressed() {
    IntPtr input = GetStdHandle(-10);
    bool pressed = false;
    uint count, read;
    while (true) {
      if (!GetNumberOfConsoleInputEvents(input, out count)) throw new InvalidOperationException("the keyboard cannot be read");
      if (count == 0) return pressed;
      InputRecord record;
      if (!ReadConsoleInput(input, out record, 1, out read)) throw new InvalidOperationException("the keyboard cannot be read");
      if (record.EventType == 1 && record.KeyDown != 0) pressed = true;
    }
  }

  public void Start() {
    // Ctrl+Break would leave the script paused in PowerShell's debugger, and closing the window
    // ends the process. Neither runs a finally block. Break is answered here as handled, so the
    // script goes on to save the results. A closing window must be held until the stop has gone.
    onInterrupt = delegate(uint type) { abort = true; th.Join(4000); return type == CtrlBreak; };
    th = new Thread(delegate() {
      try { Run(); }
      catch (Exception e) { Error = e.Message; }
      finally {
        try { EndWithStop(); }
        finally { Done = true; }
      }
    });
    SetConsoleCtrlHandler(onInterrupt, true);
    sw.Start();
    th.Start();
  }

  public void Stop() {
    abort = true;
    if (th != null && th.IsAlive) th.Join();
    if (onInterrupt != null) SetConsoleCtrlHandler(onInterrupt, false);
  }

  public Command[] Snapshot() { lock (log) return log.ToArray(); }

  Thread Send(string step, string path, string url, out Command command) {
    Command c = new Command(); c.Step = step; c.Path = path; c.Sent = sw.Elapsed.TotalSeconds;
    lock (log) log.Add(c);
    Thread t = new Thread(delegate() {
      Reply r = Checker.Once(url);
      lock (log) {
        c.Status = r.Status; c.Ok = r.Ok;
        if (!r.Status.StartsWith("NO REPLY")) c.Replied = c.Sent + r.Ms / 1000.0;
      }
    });
    t.Start();
    command = c;
    return t;
  }

  void SendStop(string step) {
    stopThread = Send(step, Rules.StopPath, stopUrl, out lastStop);
    forwardSinceStop = false;
  }

  bool Aborted() {
    if (!abort && KeyPressed()) { KeyStopped = true; abort = true; }
    return abort;
  }

  // False as soon as a key or the script ends the test.
  bool WaitUntil(double ms) {
    while (!Aborted()) {
      if (sw.Elapsed.TotalMilliseconds >= ms) return true;
      Thread.Sleep(1);
    }
    return false;
  }

  bool Forward(string step) {
    double start = sw.Elapsed.TotalMilliseconds;
    Thread last = null;
    for (int due = 0; due < ForwardMs; due += Checker.TickMs) {
      if (!WaitUntil(start + due)) return false;
      // As in a test run: a tick behind an unfinished request is skipped, never queued.
      if ((last != null && last.IsAlive) || sw.Elapsed.TotalMilliseconds >= start + due + Checker.TickMs) continue;
      Command c;
      forwardSinceStop = true;
      last = Send(step, Rules.ForwardPath, forwardUrl, out c);
      forwards.Add(last);
    }
    return WaitUntil(start + ForwardMs);
  }

  // A forward still on its way could reach the robot after this stop and restart the wheels until
  // the watchdog, so one more stop follows once it has finished. False when a key ended the wait.
  bool StopAfterForward(string step) {
    bool outstanding = forwards.Exists(delegate(Thread t) { return t.IsAlive; });
    SendStop(step);
    if (!outstanding) return true;
    while (forwards.Exists(delegate(Thread t) { return t.IsAlive; })) {
      if (Aborted()) return false;
      Thread.Sleep(1);
    }
    SendStop(step + ", after the last forward");
    return true;
  }

  void Run() {
    Phase = "Checking that the robot answers a stop";
    SendStop("ready");
    while (stopThread.IsAlive) { if (Aborted()) return; Thread.Sleep(1); }
    if (!lastStop.Ok) { Unanswered = true; return; }

    Phase = "Stop test: forward for 1 s, then stop. Watch the wheels.";
    if (!Forward("stop test")) return;
    double stopped = sw.Elapsed.TotalMilliseconds;
    if (!StopAfterForward("stop test")) return;
    if (!WaitUntil(stopped + StopWaitMs)) return;
    StopTestDone = true;

    Phase = "Watchdog test: forward for 1 s, then nothing is sent. The wheels must stop by themselves; watch the red LED.";
    if (!Forward("watchdog test")) return;
    if (!WaitUntil(sw.Elapsed.TotalMilliseconds + SilentMs)) return;
    SendStop("watchdog test backup");
    Completed = true;
  }

  void EndWithStop() {
    bool needed = abort || Error.Length > 0 || lastStop == null || forwardSinceStop;
    if (!needed) { stopThread.Join(); needed = !lastStop.Ok; }
    bool outstanding = forwards.Exists(delegate(Thread t) { return t.IsAlive; });
    if (needed) SendStop("end");
    foreach (Thread t in forwards) t.Join();
    // A forward still on its way could reach the robot after that stop.
    if (outstanding) SendStop("end, after the last forward");
    stopThread.Join();
  }
}

public class Frame { public double T; public int Bytes; public int Read; public byte[] Jpeg; }

public class VideoReader {
  List<Frame> frames = new List<Frame>();
  public int Width, Height;
  public double ConnectT = -1;
  public volatile int Count;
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
        req.Proxy = null; req.KeepAlive = false; req.AllowAutoRedirect = false; req.Timeout = 5000; req.ReadWriteTimeout = Timeout.Infinite;
        req.UserAgent = "HarveyRobotTest";
        using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
        using (Stream s = resp.GetResponseStream()) {
          if (resp.StatusCode != HttpStatusCode.OK) throw new InvalidOperationException("the camera answered HTTP " + (int)resp.StatusCode);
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
                byte[] copy = new byte[eoi - soi];
                Buffer.BlockCopy(buf, soi, copy, 0, copy.Length);
                f.Jpeg = copy;
                lock (frames) { frames.Add(f); Width = w; Height = h; Count = frames.Count; }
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
}

// A borderless window over the left half of the screen, black, white for 200 ms at random
// intervals. Each start is read from the video reader's clock, so it and a frame's arrival
// can be subtracted.
public class Flasher {
  public const string Title = "HarveyRobot flash";
  // ES_CONTINUOUS alone clears the request; ES_DISPLAY_REQUIRED keeps the screen from switching
  // off, which would hide the flashes. The request belongs to the calling thread.
  const uint Continuous = 0x80000000, DisplayRequired = 0x00000002;
  [DllImport("kernel32.dll")] static extern uint SetThreadExecutionState(uint flags);
  const double WhiteFor = 0.2;
  List<double> starts = new List<double>();
  Thread th; volatile bool stop;

  public void Start(VideoReader video, double lastStart) {
    th = new Thread(delegate() {
      Rectangle screen = Screen.PrimaryScreen.Bounds;
      using (Form form = new Form()) {
        form.Text = Title; form.FormBorderStyle = FormBorderStyle.None; form.BackColor = Color.Black;
        form.StartPosition = FormStartPosition.Manual; form.TopMost = true;
        form.Bounds = new Rectangle(screen.Left, screen.Top, (screen.Width + 1) / 2, screen.Height);
        form.Show();
        SetThreadExecutionState(Continuous | DisplayRequired);
        Random random = new Random();
        double next = -1, off = -1;
        while (!stop) {
          Application.DoEvents();
          double now = video.Elapsed();
          // Flashes wait for the first frame: before it nothing could be seen.
          if (next < 0 && video.Count > 0) next = now + 0.8 + 0.4 * random.NextDouble();
          if (off >= 0 && now >= off) { form.BackColor = Color.Black; form.Refresh(); off = -1; }
          if (next >= 0 && now >= next && next <= lastStart) {
            form.BackColor = Color.White; form.Refresh();
            double at = video.Elapsed();
            lock (starts) starts.Add(at);
            off = at + WhiteFor;
            next = at + 0.8 + 0.4 * random.NextDouble();
          }
          Thread.Sleep(1);
        }
        SetThreadExecutionState(Continuous);
        form.Close();
      }
    });
    th.SetApartmentState(ApartmentState.STA);
    th.IsBackground = true;
    th.Start();
  }
  public void Stop() { stop = true; if (th != null) th.Join(2000); }
  public double[] Starts() { lock (starts) return starts.ToArray(); }
}

// Runs on its own thread and only reads from the reader and the checker.
public class Preview {
  Form form; Thread th;
  public void Start(VideoReader video, Checker checker) {
    th = new Thread(delegate() {
      try {
        form = new Form(); form.Text = "HarveyRobot live view"; form.ClientSize = new Size(640, 420);
        // The right half: the flash window owns the left one.
        Rectangle area = Screen.PrimaryScreen.WorkingArea;
        form.StartPosition = FormStartPosition.Manual;
        form.Location = new Point(area.Left + area.Width / 2 + Math.Max(0, (area.Width / 2 - form.Width) / 2), area.Top + Math.Max(0, (area.Height - form.Height) / 2));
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

// Splits the robot's USB bytes into lines and drops data the USB serial driver repeats.
// Seen with the robot's CP2102 bridge (Silicon Labs driver 11.6.0.420): on the first open after the
// port sat unopened a long while (a 12 s close did not do it), the driver hands back the last USB
// packet it got while the port was closed, over and over at USB speed, until the robot sends
// something new (760,000 bytes in 1.7 s, where 115200 baud carries at most 11,520 a second).
// No real output can outrun the baud rate, so a burst that does is a repeat: it is dropped, with
// every line taken from it, until the port goes quiet.
public class UsbLines {
  // A line waits this long before it is shown, so a repeat found a moment later can still take it back.
  public const double HoldSeconds = 0.5;
  // A gap this long ends a repeat, and starts the next burst to measure.
  public const double QuietSeconds = 0.1;
  readonly double bytesPerSecond, allowance;
  readonly List<UsbLine> held = new List<UsbLine>();
  readonly List<UsbLine> shown = new List<UsbLine>();
  readonly List<byte> line = new List<byte>();
  double burstStart, lastByte = double.NegativeInfinity;
  long burstBytes, dropped;
  int repeats;
  bool repeating;

  public UsbLines(int baud) {
    bytesPerSecond = baud / 10.0;  // 8N1: ten bits on the wire for each byte
    // The first read of a burst can hold bytes that waited in the bridge and driver; 0.2 s of line time covers that.
    allowance = bytesPerSecond * 0.2;
  }

  // t is when the read returned, in seconds.
  public void Feed(byte[] b, int n, double t) {
    if (t - lastByte >= QuietSeconds) {
      if (repeating) { repeating = false; line.Clear(); }
      burstStart = t; burstBytes = 0;
    }
    lastByte = t;
    burstBytes += n;
    if (!repeating && burstBytes > bytesPerSecond * (t - burstStart) + allowance) {
      repeating = true;
      held.RemoveAll(delegate(UsbLine l) { return l.T >= burstStart; });
      line.Clear();
      lock (shown) { repeats++; dropped += burstBytes - n; }
    }
    if (repeating) { lock (shown) dropped += n; return; }
    for (int i = 0; i < n; i++) {
      if (b[i] == (byte)'\n') {
        string text = Encoding.UTF8.GetString(line.ToArray()).Trim();
        line.Clear();
        if (text.Length > 0) { UsbLine l = new UsbLine(); l.T = t; l.Text = text; held.Add(l); }
      } else if (line.Count < 500) line.Add(b[i]);
    }
  }

  // Called once every byte read up to t has been fed: shows the lines no repeat can take back any more.
  public void Checked(double t) {
    if (repeating && t - lastByte >= QuietSeconds) { repeating = false; line.Clear(); }
    int k = 0;
    while (k < held.Count && held[k].T + HoldSeconds <= t) k++;
    if (k == 0) return;
    lock (shown) shown.AddRange(held.GetRange(0, k));
    held.RemoveRange(0, k);
  }

  public UsbLine[] Snapshot() { lock (shown) return shown.ToArray(); }
  public int Repeats { get { lock (shown) return repeats; } }
  public long DroppedBytes { get { lock (shown) return dropped; } }
}

public class UsbReader {
  SerialPort port; Thread th; volatile bool stop;
  UsbLines lines;
  Stopwatch sw = Stopwatch.StartNew();
  public void Open(string name, int baud) {
    lines = new UsbLines(baud);
    port = new SerialPort(name, baud);
    // DTR and RTS drive the ESP32 boards' reset circuit; both stay off so opening does not restart the robot.
    port.DtrEnable = false; port.RtsEnable = false;
    // A short read timeout keeps held lines moving while the robot is silent.
    port.ReadTimeout = 50; port.WriteTimeout = 2000; port.Encoding = Encoding.UTF8;
    port.Open();
    th = new Thread(delegate() {
      byte[] buf = new byte[4096];
      while (!stop) {
        try { int n = port.Read(buf, 0, buf.Length); lines.Feed(buf, n, Elapsed()); }
        catch (TimeoutException) { }
        catch { Thread.Sleep(300); }
        lines.Checked(Elapsed());
      }
      lines.Checked(double.PositiveInfinity);
    });
    th.IsBackground = true;
    th.Start();
  }
  public void Send(string line) { port.Write(line + "\n"); }
  public UsbLine[] Snapshot() { return lines.Snapshot(); }
  public int Repeats { get { return lines.Repeats; } }
  public long DroppedBytes { get { return lines.DroppedBytes; } }
  public double Elapsed() { return sw.Elapsed.TotalSeconds; }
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
function Exact($v) { ([double]$v).ToString('0.000', [Globalization.CultureInfo]::InvariantCulture) }
function Parse-Number($text) { [double]::Parse("$text", [Globalization.CultureInfo]::InvariantCulture) }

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
  @{ Key = 'H'; Path = 'robot.test_check'; Name = 'Test check'; Hint = 'stop (GET /cmd?d=S&s=0, the default), / (page) or /health'; Choices = @('stop', '/', '/health') }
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
  # An older setup file's robot.check_path is not read: test runs default to the stop command.
  if (@('/', '/health') -cnotcontains $s['robot.test_check']) { $s['robot.test_check'] = 'stop' }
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

# Windows mobile hotspot: a Wi-Fi Direct virtual adapter holding the sharing service's address.
function Get-HotspotState {
  try {
    foreach ($ip in @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop | Where-Object { $_.IPAddress -eq '192.168.137.1' })) {
      if ("$((Get-NetAdapter -InterfaceIndex $ip.InterfaceIndex -ErrorAction Stop).InterfaceDescription)" -match 'Wi-Fi Direct Virtual') { return 'on' }
    }
    return 'off'
  } catch { return 'unknown' }
}

# The band the hotspot is set to. "Any available" does not say which one is in use.
function Get-HotspotBand {
  try {
    $info = [Windows.Networking.Connectivity.NetworkInformation, Windows.Networking.Connectivity, ContentType = WindowsRuntime]
    $tethering = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager, Windows.Networking.NetworkOperators, ContentType = WindowsRuntime]
    $connection = $info::GetInternetConnectionProfile()
    if (-not $connection) { $connection = @($info::GetConnectionProfiles())[0] }
    switch ("$($tethering::CreateFromConnectionProfile($connection).GetCurrentAccessPointConfiguration().Band)") {
      'TwoPointFourGigahertz' { return '2.4 GHz' }
      'FiveGigahertz' { return '5 GHz' }
    }
  } catch { }
  return 'unknown'
}

function Get-LaptopFacts {
  $facts = [ordered]@{ model = 'unavailable'; windows = [Environment]::OSVersion.Version.ToString(); wifi_adapter = 'unavailable'; wifi_driver = 'unavailable'; connectivity = 'unavailable'; hotspot = (Get-HotspotState); hotspot_band = ''; power_saving = [ordered]@{} }
  if ($facts.hotspot -eq 'on') { $facts.hotspot_band = Get-HotspotBand }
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
  if ($NoUsb) { return $null }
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

# ---- measures ----

$PercentileNote = 'Percentiles: linear interpolation between the two closest ranks (as Excel PERCENTILE.INC); reply percentiles are over answered requests, lost ones are counted apart.'
$HigherIsBetter = @('answered', 'frames', 'frames_per_second', 'flashes_seen')
# A verdict needs a limit for each of these.
$CoreMeasures = @('reply_p95_ms', 'lost', 'longest_gap_ms', 'frames_per_second', 'frame_age_p95_ms')
$MeasureNames = @('sent', 'answered', 'lost', 'reply_p50_ms', 'reply_p95_ms', 'reply_p99_ms', 'reply_max_ms', 'replies_over_300_ms', 'gaps_over_600_ms', 'longest_gap_ms',
  'frames', 'frames_per_second', 'frame_gap_p95_s', 'frame_gap_max_s', 'first_frame_s', 'frame_age_p50_ms', 'frame_age_p95_ms', 'flashes_seen', 'flashes_sent')

function Percent([double[]]$values, [double]$p, [int]$digits = 0) {
  if (-not $values.Count) { return $null }
  return [math]::Round([Rules]::Percentile($values, $p), $digits, [MidpointRounding]::AwayFromZero)
}

# Request measures of one phase. Gaps are between the arrivals of answered requests, the wait
# for the first one and the wait still open at the end of the window included.
function Measure-Replies($rows, [double]$window, [int]$tickMs) {
  $answered = @($rows | Where-Object { $_.ok -eq 'True' })
  $ms = [double[]]@($answered | ForEach-Object { Parse-Number $_.reply_ms })
  $m = [ordered]@{
    sent = @($rows).Count; answered = $answered.Count; lost = @($rows).Count - $answered.Count
    reply_p50_ms = (Percent $ms 0.5); reply_p95_ms = (Percent $ms 0.95); reply_p99_ms = (Percent $ms 0.99)
    reply_max_ms = $(if ($ms.Count) { ($ms | Measure-Object -Maximum).Maximum }); replies_over_300_ms = @($ms | Where-Object { $_ -gt 300 }).Count
    gaps_over_600_ms = $null; longest_gap_ms = $null
  }
  # Runs saved with one check a second have every gap over 600 ms by design.
  if ($tickMs -le 600) {
    $end = $window * 1000; $last = 0.0; $over = 0; $longest = 0.0
    $arrivals = @($answered | ForEach-Object { [math]::Min($end, [math]::Round((Parse-Number $_.seconds_into_phase) * 1000) + (Parse-Number $_.reply_ms)) } | Sort-Object)
    foreach ($a in @($arrivals) + @($end)) {
      $gap = $a - $last; $last = $a
      if ($gap -gt 600) { $over++ }
      if ($gap -gt $longest) { $longest = $gap }
    }
    $m.gaps_over_600_ms = $over; $m.longest_gap_ms = [math]::Round($longest)
  }
  return $m
}

# Everything is worked out from the saved files, so a run and its later re-scoring agree.
# A measure the files do not hold is null.
function Get-Measures([string]$dir) {
  $run = $null
  $json = Join-Path $dir 'run.json'
  if (Test-Path -LiteralPath $json) { $run = Get-Content -LiteralPath $json -Raw | ConvertFrom-Json }
  # Runs from the first tester have no run.json: GET /, one a second, 30 s alone and 120 s of video.
  $window = 120.0; $robotWindow = 30.0; $tick = 1000; $check = '/'
  if ($run) {
    $window = [double]$run.video_seconds
    if ($run.check) { $check = [string]$run.check } else { $check = [string]$run.check_path }
    if ($run.check_interval_ms) { $tick = [int]$run.check_interval_ms }
    if ($run.robot_only_seconds) { $robotWindow = [double]$run.robot_only_seconds }
  }
  $video = $null; $alone = $null
  $csv = Join-Path $dir 'robot-replies.csv'
  if (Test-Path -LiteralPath $csv) {
    $rows = @(Import-Csv -LiteralPath $csv)
    $video = Measure-Replies @($rows | Where-Object { $_.phase -eq 'video-and-robot' }) $window $tick
    $alone = Measure-Replies @($rows | Where-Object { $_.phase -eq 'robot-only' }) $robotWindow $tick
  }
  $m = [ordered]@{}
  foreach ($n in $MeasureNames) { $m[$n] = $(if ($video -and $video.Contains($n)) { $video[$n] }) }

  $csv = Join-Path $dir 'video-frames.csv'
  if (Test-Path -LiteralPath $csv) {
    $frames = @(Import-Csv -LiteralPath $csv | Where-Object { (Parse-Number $_.seconds) -le $window })
    $t = [double[]]@($frames | ForEach-Object { Parse-Number $_.seconds })
    $m.frames = $t.Count
    if ($t.Count) {
      $gaps = [double[]]@(for ($i = 1; $i -lt $t.Count; $i++) { $t[$i] - $t[$i - 1] })
      $m.first_frame_s = [math]::Round($t[0], 3)
      if ($window -gt $t[0]) { $m.frames_per_second = [math]::Round($t.Count / ($window - $t[0]), 1) }
      $m.frame_gap_p95_s = Percent $gaps 0.95 3
      $m.frame_gap_max_s = [math]::Round((@($gaps) + @($window - $t[-1]) | Measure-Object -Maximum).Maximum, 3)
    }
    $flashCsv = Join-Path $dir 'flashes.csv'
    if (Test-Path -LiteralPath $flashCsv) {
      $starts = [double[]]@(Import-Csv -LiteralPath $flashCsv | ForEach-Object { Parse-Number $_.seconds })
      $levels = [double[]]@($frames | ForEach-Object { Parse-Number $_.brightness })
      $ages = [double[]]@([Rules]::FlashAges($t, $levels, $starts) | Where-Object { $_ -ge 0 } | ForEach-Object { $_ * 1000 })
      $m.flashes_sent = $starts.Count; $m.flashes_seen = $ages.Count
      $m.frame_age_p50_ms = Percent $ages 0.5; $m.frame_age_p95_ms = Percent $ages 0.95
    }
  }
  return @{ name = (Split-Path -Leaf $dir); run = $run; check = $check; tick = $tick; window = $window; robot_window = $robotWindow; video = $m; robot_only = $alone }
}

function Check-Words([string]$check) {
  if ($check -eq [Rules]::StopPath) { return 'stops' }
  if ($check -eq '/') { return 'page checks' }
  return 'health checks'
}

function Or-None($v, [string]$unit = '') { if ($null -eq $v) { 'not recorded' } else { "$v$unit" } }

function Format-Replies($m, [string]$what, [double]$window) {
  "$what in $window s: $($m.sent) sent, $($m.answered) answered, $($m.lost) lost"
  "  reply p50 $(Or-None $m.reply_p50_ms ' ms'), p95 $(Or-None $m.reply_p95_ms ' ms'), p99 $(Or-None $m.reply_p99_ms ' ms'), max $(Or-None $m.reply_max_ms ' ms'); over 300 ms: $($m.replies_over_300_ms)"
  "  gaps over 600 ms between answered ones: $(Or-None $m.gaps_over_600_ms); longest gap: $(Or-None $m.longest_gap_ms ' ms')"
}

function Format-Measures($r) {
  $what = Check-Words $r.check
  $v = $r.video
  if ($null -ne $v.sent) { Format-Replies $v ($what + ' with video') $r.window }
  "video in $($r.window) s: $(Or-None $v.frames) frames, $(Or-None $v.frames_per_second) frames/s after the first; frame gap p95 $(Or-None $v.frame_gap_p95_s ' s'), max $(Or-None $v.frame_gap_max_s ' s'); first frame at $(Or-None $v.first_frame_s ' s')"
  if ($null -eq $v.flashes_sent) { 'frame age: not recorded' }
  else { "frame age p50 $(Or-None $v.frame_age_p50_ms ' ms'), p95 $(Or-None $v.frame_age_p95_ms ' ms'); $($v.flashes_seen) of $($v.flashes_sent) flashes seen" }
  if ($r.robot_only) { Format-Replies $r.robot_only ($what + ' alone') $r.robot_window }
}

# ---- verdict ----

# A verdict exists only for a full-length run of stop commands whose network label has a limit
# for every core measure. Anything else reads "measured, no verdict".
function Get-Verdict($r) {
  $none = @{ verdict = 'measured, no verdict'; lines = @() }
  if (-not (Test-Path -LiteralPath $ThresholdsPath) -or -not $r.run) { return $none }
  try { $all = Get-Content -LiteralPath $ThresholdsPath -Raw | ConvertFrom-Json }
  catch { $none.lines = @('The thresholds file is not readable JSON.'); return $none }
  $label = [string]$r.run.parts.network
  $entry = $all.PSObject.Properties | Where-Object { $_.Name -ceq $label } | Select-Object -First 1
  if (-not $entry) { return $none }
  if (-not $r.run.full_length) { $none.lines = @('No verdict for a shortened run.'); return $none }
  if ($r.check -ne [Rules]::StopPath) { $none.lines = @('No verdict: the limits are for stop commands.'); return $none }
  $lines = @(); $names = @(); $bad = @(); $outside = 0
  foreach ($p in $entry.Value.PSObject.Properties) {
    $limit = 0.0
    if ($MeasureNames -cnotcontains $p.Name -or $p.Name -like '*sent' -or -not [double]::TryParse("$($p.Value)", [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$limit)) { $bad += $p.Name; continue }
    $names += $p.Name
    $value = $r.video[$p.Name]
    $higher = $HigherIsBetter -ccontains $p.Name
    $within = $null -ne $value -and $(if ($higher) { $value -ge $limit } else { $value -le $limit })
    if (-not $within) { $outside++ }
    $lines += "Limit $($p.Name): $(Or-None $value) against $(if ($higher) { 'at least' } else { 'at most' }) $($p.Value): $(if ($within) { 'within' } else { 'outside' })"
  }
  $missing = @($CoreMeasures | Where-Object { $names -cnotcontains $_ })
  if ($bad.Count) { $lines += 'No verdict: limits not understood: ' + ($bad -join ', ') }
  if ($missing.Count) { $lines += 'No verdict: no limit for ' + ($missing -join ', ') }
  if ($bad.Count -or $missing.Count) { return @{ verdict = 'measured, no verdict'; lines = $lines } }
  return @{ verdict = $(if ($outside) { 'FAIL' } else { 'PASS' }); lines = $lines }
}

# ---- test run ----

# The camera address is fetched too, so it must not lead to the robot.
function Test-CameraUrl([string]$cameraUrl, [string]$robotHost) {
  $camera = [Uri]$cameraUrl
  if ([Uri]::UnescapeDataString($camera.AbsolutePath) -match '^/+cmd(/|$)') { throw 'Stopped: the camera URL names the robot command path.' }
  $robot = [Uri]('http://' + $robotHost)
  if ($camera.Port -ne $robot.Port) { return }
  $resolve = { param($name) try { [Net.Dns]::GetHostAddresses($name) | ForEach-Object { $_.ToString() } } catch { $name } }
  $robotAt = @(& $resolve $robot.Host)
  if (@(& $resolve $camera.Host | Where-Object { $robotAt -contains $_ }).Count) { throw 'Stopped: the camera URL points at the robot.' }
}

function Invoke-TestRun($s) {
  Need $s @('parts.camera', 'parts.laptop', 'parts.robot_board', 'network.label', 'network.kind', 'camera_url')
  $runName = 'run-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
  $runDir = Join-Path $ResultsRoot $runName
  $sampleDir = Join-Path $runDir 'sample-frames'
  $usb = $null; $vr = $null; $preview = $null; $flasher = $null; $p1 = $null; $p2 = $null
  try {
    $usb = Open-Usb $s
    $robotHost = Get-RobotHost $s $usb
    $url = [Rules]::CheckUrl($robotHost, $s['robot.test_check'])
    $check = [Rules]::CheckPath($s['robot.test_check'])
    Test-CameraUrl $s['camera_url'] $robotHost
    $what = Check-Words $check
    $motorOff = Ask-YesNo 'Is the robot motor battery switched OFF?'
    if ($motorOff -eq 'N') { Say '  Warning: switch the motor battery OFF before testing. A test run sends only stop and read requests.' }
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
    Say ('Part 1 of 2: ' + $RobotOnlySeconds + ' seconds of ' + $what + ' alone (GET ' + $check + ')')
    Say '  Now point the camera at the left half of this screen. In part 2 it turns black and flashes white about once a second.'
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
    Say ('Part 2 of 2: ' + $VideoSeconds + ' seconds of video plus ' + $what)
    Say '  Keep the camera on the flashing half of the screen.'
    $vr = New-Object VideoReader
    $p2 = New-Object Checker
    $sampleTimes = [double[]]@(2, 17, 32, 47, 62, 77, 92, 107 | Where-Object { $_ -lt $VideoSeconds })
    $vr.Start($s['camera_url'], $sampleDir, $sampleTimes)
    $p2.Start($url, $VideoSeconds, 'video-and-robot')
    $preview = New-Object Preview
    $preview.Start($vr, $p2)
    # The last flash leaves the full 2 s in which it may still be seen.
    $flasher = New-Object Flasher
    $flasher.Start($vr, $VideoSeconds - [Rules]::SeenWithin)
    $seen = 0; $lastSec = 0
    while ($vr.Elapsed() -lt $VideoSeconds) {
      Start-Sleep -Milliseconds 250
      $el = $vr.Elapsed()
      $snap = @($p2.Snapshot())
      for (; $seen -lt $snap.Count; $seen++) { if (-not $snap[$seen].Ok) { Say ('  [' + (Stamp $snap[$seen].T) + '] Missed reply: ' + $snap[$seen].Status) } }
      $sec = [int][math]::Floor($el)
      if ($sec -ne $lastSec -and $sec % 10 -eq 0) {
        $lastSec = $sec
        Say ('  [' + (Stamp $el) + '] frames: ' + $vr.Count + ', ' + $what + ' answered: ' + @($snap | Where-Object { $_.Ok }).Count + ' of ' + $snap.Count)
      }
    }
    $videoError = $vr.Error
    $vr.Stop()
    $flasher.Stop()
    $preview.Close()
    $p2.Join()
  } finally {
    if ($p1) { $p1.Stop() }
    if ($p2) { $p2.Stop() }
    if ($vr) { $vr.Stop() }
    if ($flasher) { $flasher.Stop() }
    if ($preview) { $preview.Close() }
    if ($usb) { $usb.Close() }
  }

  $frames = @($vr.Snapshot() | Where-Object { $_.T -le $VideoSeconds })
  $r1 = @($p1.Snapshot()); $r2 = @($p2.Snapshot())
  $usbLines = @()
  if ($usb) { $usbLines = @($usb.Snapshot()) }
  # Of the three requests only /health replies with an uptime, so only it can show a restart.
  $resets = [math]::Max((Count-Resets @($usbLines | ForEach-Object { $_.Text })), (Count-Resets @(($r1 + $r2) | ForEach-Object { $_.Body })))
  $qualities = @(Get-ChildItem -LiteralPath $sampleDir -Filter *.jpg | ForEach-Object { [Probe]::JpegQuality([IO.File]::ReadAllBytes($_.FullName)) } | Where-Object { $_ -ge 0 } | Sort-Object -Unique)
  $quality = if ($qualities.Count -eq 0) { 'unavailable' } elseif ($qualities.Count -eq 1) { '' + $qualities[0] } else { '' + $qualities[0] + ' to ' + $qualities[-1] }
  $full = ($RobotOnlySeconds -ge 30 -and $VideoSeconds -ge 120)

  ($r1 + $r2) | ForEach-Object { [pscustomobject]@{ phase = $_.Phase; seconds_into_phase = (Exact $_.T); status = $_.Status; reply_ms = $_.Ms; ok = $_.Ok } } |
    Export-Csv -NoTypeInformation -LiteralPath (Join-Path $runDir 'robot-replies.csv')
  Say '  Reading the brightness of each frame'
  $levels = [Rules]::BrightnessOf([Frame[]]$frames)
  $prev = 0.0
  $frameRows = @(for ($i = 0; $i -lt $frames.Count; $i++) {
    $f = $frames[$i]
    [pscustomobject]@{ seconds = (Exact $f.T); gap_since_previous = (Exact ($f.T - $prev)); bytes = $f.Bytes; socket_read = $f.Read; brightness = (Exact $levels[$i]) }
    $prev = $f.T
  })
  $frameCsv = Join-Path $runDir 'video-frames.csv'
  if ($frameRows.Count) { $frameRows | Export-Csv -NoTypeInformation -LiteralPath $frameCsv }
  else { '"seconds","gap_since_previous","bytes","socket_read","brightness"' | Set-Content -LiteralPath $frameCsv -Encoding UTF8 }
  # The ages are worked out from the rounded values the files hold, as re-scoring does.
  $starts = [double[]]@($flasher.Starts() | ForEach-Object { Parse-Number (Exact $_) })
  $ages = [Rules]::FlashAges([double[]]@($frameRows | ForEach-Object { Parse-Number $_.seconds }), [double[]]@($frameRows | ForEach-Object { Parse-Number $_.brightness }), $starts)
  $flashRows = @(for ($i = 0; $i -lt $starts.Count; $i++) { [pscustomobject]@{ seconds = (Exact $starts[$i]); age_ms = $(if ($ages[$i] -ge 0) { [math]::Round($ages[$i] * 1000) } else { '' }) } })
  $flashCsv = Join-Path $runDir 'flashes.csv'
  if ($flashRows.Count) { $flashRows | Export-Csv -NoTypeInformation -LiteralPath $flashCsv }
  else { '"seconds","age_ms"' | Set-Content -LiteralPath $flashCsv -Encoding UTF8 }
  if ($usbLines.Count) { $usbLines | ForEach-Object { (Num $_.T) + ' ' + $_.Text } | Set-Content -LiteralPath (Join-Path $runDir 'usb.txt') -Encoding UTF8 }

  $labels = [ordered]@{ camera = $s['parts.camera']; network = $s['network.label']; laptop = $s['parts.laptop']; robot_board = $s['parts.robot_board'] }
  $run = [ordered]@{
    run = $runName; verdict = ''; full_length = $full; parts = $labels; network_kind = $s['network.kind']
    check = $check; check_interval_ms = [Checker]::TickMs; address_source = $s['robot.address_source']
    motor_battery_off = $motorOff; mobile_data_off = $dataOff; laptop_facts = $facts
    resolution = $(if ($vr.Width) { "$($vr.Width)x$($vr.Height)" } else { 'none' }); jpeg_quality = $quality
    connect_s = [math]::Round($vr.ConnectT, 3); robot_only_seconds = $RobotOnlySeconds; video_seconds = $VideoSeconds
    skipped_ticks = $p2.Skipped; robot_resets = $resets; usb_monitored = [bool]$usb; video_error = $videoError
  }
  $runJson = Join-Path $runDir 'run.json'
  $run | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $runJson -Encoding UTF8
  $measured = Get-Measures $runDir
  $judged = Get-Verdict $measured
  $run.verdict = $judged.verdict
  $run.measures = $measured.video
  $run.robot_only = $measured.robot_only
  $run | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $runJson -Encoding UTF8

  $lines = @("HarveyRobot test run: $($judged.verdict)", "Run: $runName")
  $lines += "Parts: camera [$($labels.camera)], network [$($labels.network), $($s['network.kind'])], laptop [$($labels.laptop)], robot board [$($labels.robot_board)]"
  $lines += "Motor battery OFF: $motorOff. Mobile data off: $dataOff. Laptop connectivity: $($facts.connectivity). Laptop hotspot: $($facts.hotspot)$(if ($facts.hotspot_band) { ', band ' + $facts.hotspot_band })."
  $lines += "Laptop: $($facts.model); Wi-Fi $($facts.wifi_adapter); driver $($facts.wifi_driver)"
  $lines += "Video: connected at $(if ($vr.ConnectT -ge 0) { (Num $vr.ConnectT) + ' s' } else { 'never' }), $($run.resolution), JPEG quality $quality"
  $lines += "Check: GET $check every $([Checker]::TickMs) ms, $($p2.Skipped) ticks skipped with video"
  $lines += Format-Measures $measured
  $lines += $PercentileNote
  $lines += "ESP32 restarts seen: $resets$(if (-not $usb) { ' (USB not monitored)' })"
  if ($resets -gt 0) { $lines += 'Note: the ESP32 restarted during this run.' }
  if ($videoError) { $lines += "Note: $videoError" }
  if (-not $full) { $lines += 'Note: shortened run.' }
  $lines += $judged.lines
  $lines | Set-Content -LiteralPath (Join-Path $runDir 'summary.txt') -Encoding UTF8

  if ($full) {
    $status = if ($judged.verdict -eq 'PASS') { 'verified' } elseif ($measured.video.frames -gt 0 -and $measured.video.answered -gt 0) { 'works' } else { 'failed' }
    Update-Parts $labels $status $runName
  }

  Say ''
  foreach ($l in $lines) { Say (' ' + $l) }
  Say ''
  $color = switch ($judged.verdict) { 'PASS' { 'Green' } 'FAIL' { 'Red' } default { 'Gray' } }
  Write-Host (' RESULT: ' + $judged.verdict) -ForegroundColor $color
  Say (' Results are in: ' + $runDir)
}

# ---- wheels-up test ----

function Format-Test($commands, [string]$step, [string]$title) {
  $forward = @($commands | Where-Object { $_.Step -eq $step -and $_.Path -eq [Rules]::ForwardPath })
  if (-not $forward.Count) { return "${title}: not run" }
  "${title}: $($forward.Count) forward sent, $(@($forward | Where-Object { $_.Ok }).Count) answered, the last at $(Num $forward[-1].Sent) s"
}

function Invoke-WheelsUp($s) {
  if ([Console]::IsInputRedirected) { throw 'Stopped: the wheels-up test needs a keyboard, so that any key can stop the wheels.' }
  # The address comes first, so that nothing has to be typed between WHEELS UP and the motion.
  Need $s @('robot.address_source')
  $usb = $null
  try {
    if ($s['robot.address_source'] -eq 'usb') { $usb = Open-Usb $s }
    $robotHost = Get-RobotHost $s $usb
  } finally {
    if ($usb) { $usb.Close() }
  }
  $test = New-Object WheelsUp -ArgumentList $robotHost

  Say ''
  Write-Host ' WARNING: this test spins the wheels.' -ForegroundColor Yellow
  $before = @(
    @{ ask = 'Are all four wheels raised clear of the surface?'; record = 'All four wheels raised' }
    @{ ask = 'Is your hand on the motor battery switch?'; record = 'Hand on the motor battery switch' }
    @{ ask = "Is the robot's control page closed on every device?"; record = 'Control page closed everywhere' }
    @{ ask = 'Is the motor battery switch ON?'; record = 'Motor battery switch ON' }
  )
  foreach ($q in $before) {
    if ((Ask-YesNo $q.ask) -eq 'N') { throw 'Stopped: nothing was sent to the robot.' }
  }
  Say ' Any key pressed in this window stops the wheels at once and ends the test. Keep this window in front.'
  if ((Read-Text '  Type WHEELS UP to start').Trim() -cne 'WHEELS UP') { throw 'Stopped: WHEELS UP was not typed, so nothing was sent to the robot.' }

  $name = 'wheels-up-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
  $dir = Join-Path $ResultsRoot $name
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  $after = @()
  $write = {
    $commands = @($test.Snapshot())
    $commands | ForEach-Object {
      [pscustomobject]@{ step = $_.Step; request = $_.Path; sent_s = (Exact $_.Sent); reply_s = $(if ($_.Replied -ge 0) { Exact $_.Replied } else { '' }); status = $_.Status }
    } | Export-Csv -NoTypeInformation -LiteralPath (Join-Path $dir 'commands.csv')
    $outcome = if ($test.Completed) { 'both tests sent' }
      elseif ($test.KeyStopped) { 'ended by a key press' }
      elseif ($test.Unanswered) { 'ended, the first stop was not answered' }
      elseif ($test.Error) { 'ended by an error: ' + $test.Error }
      else { 'ended early by an error or an interrupt' }
    $lines = @("HarveyRobot wheels-up test: $outcome", "Run: $name", "Address source: $($s['robot.address_source'])")
    $lines += 'Before sending: ' + (($before | ForEach-Object { $_.record + ': Y' }) -join ', ') + ', WHEELS UP typed'
    $lines += Format-Test $commands 'stop test' 'Stop test'
    $lines += Format-Test $commands 'watchdog test' 'Watchdog test'
    foreach ($c in @($commands | Where-Object { $_.Path -eq [Rules]::StopPath })) {
      $reply = if ($c.Replied -ge 0) { "answered $($c.Status) after $([math]::Round(($c.Replied - $c.Sent) * 1000)) ms" } else { $c.Status }
      $lines += "Stop ($($c.Step)): sent at $(Num $c.Sent) s, $reply"
    }
    $lines += $after
    $lines += 'Times are seconds from the start of the test. Every request is in commands.csv.'
    $lines | Set-Content -LiteralPath (Join-Path $dir 'summary.txt') -Encoding UTF8
  }

  try {
    # Ctrl+C then arrives as a key, which the test answers with a stop.
    [Console]::TreatControlCAsInput = $true
    $test.Start()
    $shown = ''
    while (-not $test.Done) {
      if ($test.Phase -cne $shown) { $shown = $test.Phase; Say ('  ' + $shown) }
      Start-Sleep -Milliseconds 20
    }
  } finally {
    $test.Stop()
    [Console]::TreatControlCAsInput = $false
    Write-Host ' Switch the motor battery OFF now.' -ForegroundColor Yellow
    & $write
  }

  if ($test.KeyStopped) { Say '  A key was pressed: the stop was sent and the test ended.' }
  if ($test.Unanswered) { Write-Host '  The robot did not answer the first stop, so no forward was sent.' -ForegroundColor Red }
  if ($test.Error) { Write-Host ('  The test ended by an error, after a stop was sent: ' + $test.Error) -ForegroundColor Red }
  # Keys pressed to stop the wheels must not answer the questions.
  [void][WheelsUp]::KeyPressed()
  if ($test.StopTestDone) { $after += 'Stopped at once after the stop: ' + (Ask-YesNo 'Stop test: did the wheels stop at once after the stop?') }
  if ($test.Completed) { $after += 'Stopped by itself within about 1 s, red LED blinking fast: ' + (Ask-YesNo 'Watchdog test: did the wheels stop by themselves within about 1 s, with the red LED blinking fast?') }
  $off = Ask-YesNo 'Is the motor battery switched OFF now?'
  if ($off -eq 'N') { Write-Host ' Switch the motor battery OFF before you touch the robot.' -ForegroundColor Yellow }
  $after += "Motor battery switched OFF at the end: $off"
  & $write
  Say (' Results are in: ' + $dir)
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
          $h = [Checker]::Once([Rules]::CheckUrl($robotHost, '/health'))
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

function Show-Compare([string]$dirA, [string]$dirB) {
  $a = Get-Measures $dirA; $b = Get-Measures $dirB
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
  $rows += Row 'check' ('GET ' + $a.check) ('GET ' + $b.check)
  if ($a.check -ne $b.check) { $other += 'check' }
  if ($a.run -and $b.run) {
    $fa = $a.run.laptop_facts; $fb = $b.run.laptop_facts
    # A different machine or adapter under the same label is still a swapped laptop.
    if (($differ -notcontains 'laptop') -and ($fa.model -ne $fb.model -or $fa.wifi_adapter -ne $fb.wifi_adapter)) { $differ += 'laptop' }
    foreach ($k in 'network_kind', 'resolution', 'jpeg_quality', 'motor_battery_off', 'mobile_data_off') {
      $rows += Row ($k.Replace('_', ' ')) $a.run.$k $b.run.$k
      if ("$($a.run.$k)" -ne "$($b.run.$k)") { $other += $k.Replace('_', ' ') }
    }
    $rows += Row 'Wi-Fi driver' $fa.wifi_driver $fb.wifi_driver
    $pa = ($fa.power_saving | ConvertTo-Json -Compress); $pb = ($fb.power_saving | ConvertTo-Json -Compress)
    if ($fa.wifi_driver -ne $fb.wifi_driver) { $other += 'Wi-Fi driver' }
    if ($pa -ne $pb) { $other += 'adapter power saving' }
    $rows += Row 'verdict' $a.run.verdict $b.run.verdict
  }
  foreach ($n in $MeasureNames) { $rows += Row $n (Or-None $a.video[$n]) (Or-None $b.video[$n]) }
  ($rows | Format-Table item, first, second -AutoSize -Wrap | Out-String).TrimEnd() | Write-Host
  Say ''
  if ($unknown.Count) { Say 'Parts unknown: at least one run records no part labels.' }
  elseif ($differ.Count) { Say ('Parts that differ: ' + ($differ -join ', ')) }
  else { Say 'Parts that differ: none' }
  if ($other.Count) { Say ('Settings that differ: ' + ($other -join ', ')) }
  if ($differ.Count -gt 1) { Write-Host 'WARNING: more than one part differs, so a change in the result cannot be tied to one of them.' -ForegroundColor Yellow }
}

# Full-length runs side by side by network label. Runs with different checks are not pooled:
# a page check once a second and a stop command ten times a second time different things.
function Show-Setups {
  $runs = @(Get-RunDirs | ForEach-Object { Get-Measures $_.FullName })
  $full = @($runs | Where-Object { $_.run -and $_.run.full_length })
  if ($runs.Count -gt $full.Count) { Say ("$($runs.Count - $full.Count) runs left out: shortened, or with no record of their length and labels.") }
  if (-not $full.Count) { Say 'No full-length run in the results folder.'; return }
  foreach ($g in ($full | Group-Object -CaseSensitive { "$($_.run.parts.network)`n$($_.check)" } | Sort-Object Name)) {
    $first = $g.Group[0]
    Say ''
    Say ('Network ' + $first.run.parts.network + ', ' + (Check-Words $first.check) + ' (GET ' + $first.check + '): ' + $g.Count + ' full runs')
    $rows = foreach ($n in $MeasureNames) {
      $v = [double[]]@($g.Group | ForEach-Object { $_.video[$n] } | Where-Object { $null -ne $_ })
      $median = 'not recorded'; $worst = 'not recorded'
      if ($v.Count) {
        $median = [math]::Round([Rules]::Percentile($v, 0.5), 3)
        $m = $v | Measure-Object -Minimum -Maximum
        $worst = if ($n -like '*sent') { '-' } elseif ($HigherIsBetter -ccontains $n) { $m.Minimum } else { $m.Maximum }
      }
      [pscustomobject]@{ measure = $n; median = "$median"; worst = "$worst"; runs = $v.Count }
    }
    ($rows | Format-Table measure, median, worst, runs -AutoSize | Out-String).TrimEnd() | Write-Host
  }
  Say ''
  Say ('Each figure is for one run''s video window. ' + $PercentileNote)
}

function Get-RunDirs {
  if (-not (Test-Path -LiteralPath $ResultsRoot)) { return @() }
  return @(Get-ChildItem -LiteralPath $ResultsRoot -Directory -Filter 'run-*' | Sort-Object Name)
}

function Invoke-Compare {
  $view = ''
  while ('1', '2' -notcontains $view) { $view = Read-Key1 '  [1] Two runs  [2] Setups (full runs by network label)' }
  if ($view -eq '2') { Show-Setups; return }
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
  Say 'Offline self-check: saved files re-scored. Nothing is contacted.'
  Say $PercentileNote
  foreach ($d in $dirs) {
    $r = Get-Measures $d
    if ($null -eq $r.video.frames -and $null -eq $r.video.sent) { Say ($r.name + ': no saved replies or frames'); continue }
    Say ''
    Say ($r.name + ': GET ' + $r.check + ', one every ' + $r.tick + ' ms')
    foreach ($l in (Format-Measures $r)) { Say ('  ' + $l) }
    $judged = Get-Verdict $r
    foreach ($l in $judged.lines) { Say ('  ' + $l) }
    Say ('  Verdict: ' + $judged.verdict)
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
  Say '  [C] Check (stage A or B)  [T] Test run  [W] Wheels-up test (spins the wheels)  [R] Robot Wi-Fi settings  [M] Compare runs  [S] Setup  [Q] Quit'
  $k = ''
  while ('C', 'T', 'W', 'R', 'M', 'S', 'Q' -notcontains $k) { $k = Read-Key1 'Choose' }
  if ($k -eq 'Q') { break }
  if ($k -eq 'S') { continue }
  try {
    if ($k -eq 'C') {
      $stage = ''
      while ('A', 'B' -notcontains $stage) { $stage = Read-Key1 'Stage A (before the robot joins) or B (robot joined, on USB)' }
      Invoke-Check $setup $stage
    }
    if ($k -eq 'T') { Invoke-TestRun $setup }
    if ($k -eq 'W') { Invoke-WheelsUp $setup }
    if ($k -eq 'R') { Invoke-RobotWifi $setup }
    if ($k -eq 'M') { Invoke-Compare }
  } catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
  }
}
