// Start boost: full power for a moment when a motor starts from rest, then the
// requested speed. Pure logic with no Arduino calls so it can be tested on a PC.
// Never blocks: the sketch's loop() calls tick() and the 600 ms watchdog and
// stop commands reset it at any moment, the boost included.

// UNTESTED on the robot. 150 ms is a guess at "long enough to break gearbox
// static friction, short enough not to sag the battery for long with four
// motors starting at once", and it is below the page's 180 ms resend interval.
// Raise BOOST_MS (try 250) if cold starts still fail; lower it if the ESP32
// resets when the wheels start.
const unsigned long BOOST_MS  = 150;
const int           BOOST_PWM = 255;  // analogWrite maximum

struct StartBoost {
  char dir = 'S';              // last driving direction, 'S' when at rest
  bool boosting = false;
  int speed = 0;               // speed the command asked for
  unsigned long endAt = 0;

  // Returns the PWM duty to apply now. A direction different from the current
  // one (including from rest) starts a boost; the same direction does not.
  int command(char cmd, int spd, unsigned long now) {
    if (cmd != 'F' && cmd != 'B' && cmd != 'L' && cmd != 'R') {
      reset();
      return 0;
    }
    speed = spd;
    if (cmd != dir) {
      dir = cmd;
      boosting = spd > 0 && spd < BOOST_PWM;
      endAt = now + BOOST_MS;
    }
    return boosting ? BOOST_PWM : spd;
  }

  // True once, when a boost has just ended and speed should be applied.
  // The subtraction keeps working when millis() wraps around.
  bool tick(unsigned long now) {
    if (boosting && (long)(now - endAt) >= 0) {
      boosting = false;
      return true;
    }
    return false;
  }

  void reset() { dir = 'S'; boosting = false; speed = 0; }
};
