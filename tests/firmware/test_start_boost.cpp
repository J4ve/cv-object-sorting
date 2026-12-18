// Host test of the start boost in the real HarveyRobot.ino (included below), with
// simulated time and pins. Intent: the boost gives full power when a motor starts
// from rest or changes direction, then the requested speed; it never blocks, never
// restarts on the page's repeated same-direction commands, and a stop command or
// the 600 ms watchdog stops the motors at any moment, the boost included.
#include <iostream>
#include "HarveyRobot.ino"

static int failures = 0;
#define CHECK(cond) do { if (!(cond)) { ++failures; \
  std::cout << "FAIL line " << __LINE__ << ": " #cond "\n"; } } while (0)

static void cmd(char d, int s = 220) {
  server.request("/cmd", {{"d", std::string(1, d)}, {"s", std::to_string(s)}});
}
// Advance simulated time one millisecond at a time, running loop() each step.
static void run(unsigned long ms) {
  for (unsigned long i = 0; i < ms; i++) { board.now++; loop(); }
}
static int left()  { return board.duty[LEFT_EN]; }
static int right() { return board.duty[RIGHT_EN]; }
static bool stopped() {
  return left() == 0 && right() == 0 && !isMoving &&
         board.level[LEFT_IN1] == LOW && board.level[LEFT_IN2] == LOW &&
         board.level[RIGHT_IN1] == LOW && board.level[RIGHT_IN2] == LOW;
}
static void rest() { cmd('S'); run(1000); }  // back at rest, as after any stop

static void coldStartBoostsThenDropsToRequestedSpeed() {
  rest();
  cmd('F', 220);
  CHECK(left() == BOOST_PWM && right() == BOOST_PWM);
  CHECK(board.level[LEFT_IN1] == HIGH && board.level[RIGHT_IN1] == HIGH);
  run(BOOST_MS - 1);
  CHECK(left() == BOOST_PWM && right() == BOOST_PWM);
  run(1);
  CHECK(left() == 220 && right() == 220);
  CHECK(isMoving);
}

static void repeatedSameDirectionNeverRestartsBoost() {
  rest();
  cmd('F', 220);
  run(180);  // the page resends every 180 ms
  CHECK(left() == 220);
  for (int i = 0; i < 5; i++) {
    cmd('F', 220);
    CHECK(left() == 220 && right() == 220);
    run(180);
  }
  rest();
  cmd('F', 220);  // a resend inside the boost must not extend it
  run(100);
  cmd('F', 220);
  CHECK(left() == BOOST_PWM);
  run(50);
  CHECK(left() == 220);
}

static void speedChangeWhileHoldingDoesNotBoost() {
  rest();
  cmd('F', 200);
  run(BOOST_MS);
  cmd('F', 150);
  CHECK(left() == 150 && right() == 150);
}

static void stopDuringBoostStopsImmediatelyAndStaysStopped() {
  rest();
  cmd('F', 220);
  run(50);
  CHECK(left() == BOOST_PWM);
  cmd('S');
  CHECK(stopped());
  run(BOOST_MS * 2);  // the old boost must not resurface
  CHECK(stopped());
  cmd('F', 220);  // and the next start boosts again
  CHECK(left() == BOOST_PWM);
}

static void watchdogDuringBoostStopsAndDoesNotApplySpeed() {
  rest();
  cmd('F', 220);
  board.now += WATCHDOG_MS + 1;  // the loop was stalled past both deadlines
  loop();
  CHECK(stopped());
  CHECK(watchdogTripped);
  run(BOOST_MS * 2);
  CHECK(stopped());
  cmd('F', 220);  // after a watchdog stop the next start gets a whole boost
  run(BOOST_MS - 1);
  CHECK(left() == BOOST_PWM);
  run(1);
  CHECK(left() == 220);
}

static void watchdogAfterBoostStillStops() {
  rest();
  cmd('F', 220);
  run(WATCHDOG_MS);
  CHECK(left() == 220);
  run(2);
  CHECK(stopped());
}

static void directionChangeBoostsAgain() {
  rest();
  cmd('F', 220);
  run(BOOST_MS + 10);
  CHECK(left() == 220);
  cmd('L', 220);
  CHECK(right() == BOOST_PWM && left() == 0);
  CHECK(board.level[RIGHT_IN1] == HIGH);
  run(BOOST_MS);
  CHECK(right() == 220 && left() == 0);
  cmd('B', 220);
  CHECK(left() == BOOST_PWM && board.level[LEFT_IN2] == HIGH && board.level[RIGHT_IN2] == HIGH);
  run(BOOST_MS);
  cmd('R', 220);
  CHECK(left() == BOOST_PWM && right() == 0 && board.level[LEFT_IN1] == HIGH);
  run(BOOST_MS);
  CHECK(left() == 220 && right() == 0);
}

static void fullSpeedAndZeroSpeedNeedNoBoost() {
  rest();
  cmd('F', 255);
  CHECK(left() == 255);
  rest();
  cmd('F', 0);
  run(BOOST_MS * 2);
  CHECK(left() == 0 && right() == 0);
}

static void boostEndsAcrossMillisWraparound() {
  static_assert(sizeof(unsigned long) == 4, "wraparound case assumes the ESP32's 32-bit millis");
  rest();
  board.now = 0xFFFFFFFFul - 50;  // the boost end falls after the counter wraps
  lastCmdTime = board.now;
  cmd('F', 220);
  CHECK(left() == BOOST_PWM);
  run(BOOST_MS - 1);
  CHECK(left() == BOOST_PWM);
  run(1);
  CHECK(left() == 220);
}

// Intent (captain): LEFT drives only the right wheel pair forward, RIGHT only the
// left pair forward, like a tank; the other side stays off, through the boost
// expiry and the watchdog too.
static bool sideOff(int en, int in1, int in2) {
  return board.duty[en] == 0 && board.level[in1] == LOW && board.level[in2] == LOW;
}
static void turnsDriveOnlyTheOppositePairForward() {
  rest();
  cmd('L', 150);
  CHECK(sideOff(LEFT_EN, LEFT_IN1, LEFT_IN2));
  CHECK(board.level[RIGHT_IN1] == HIGH && board.level[RIGHT_IN2] == LOW);
  for (int i = 0; i < 40; i++) {  // boost expiry at 150 ms, then held with resends
    run(10);
    CHECK(sideOff(LEFT_EN, LEFT_IN1, LEFT_IN2));
    CHECK(right() == (i < 14 ? BOOST_PWM : 150));
    if (i % 18 == 17) cmd('L', 150);
  }
  rest();
  cmd('R', 150);
  CHECK(sideOff(RIGHT_EN, RIGHT_IN1, RIGHT_IN2));
  CHECK(board.level[LEFT_IN1] == HIGH && board.level[LEFT_IN2] == LOW);
  run(BOOST_MS + 20);
  CHECK(sideOff(RIGHT_EN, RIGHT_IN1, RIGHT_IN2) && left() == 150);
  run(WATCHDOG_MS);  // the stop timer stops both and nothing re-enables a side
  CHECK(stopped());
  run(BOOST_MS * 2);
  CHECK(stopped());
}

// Intent (captain: right wheels never run backward): Reverse must put the right
// pair's direction pins at IN1 low, IN2 (GPIO25) high with its enable on, and hold
// that through boost expiry and resends. A fault here would be a code cause; the
// robot's behavior at GPIO25 itself is a wiring or board matter this cannot see.
static void reverseHoldsRightIn2HighThroughBoostAndResends() {
  rest();
  board.duty[RIGHT_IN2] = 0;
  cmd('B', 150);
  for (int i = 0; i < 40; i++) {
    run(10);
    CHECK(board.level[RIGHT_IN1] == LOW && board.level[RIGHT_IN2] == HIGH);
    CHECK(right() == (i < 14 ? BOOST_PWM : 150) && left() == right());
    if (i % 18 == 17) cmd('B', 150);
  }
  CHECK(RIGHT_IN2 == 25 && board.duty[RIGHT_IN2] == 0);  // GPIO25 is only ever a digital level
}

int main() {
  setup();
  reverseHoldsRightIn2HighThroughBoostAndResends();
  turnsDriveOnlyTheOppositePairForward();
  coldStartBoostsThenDropsToRequestedSpeed();
  repeatedSameDirectionNeverRestartsBoost();
  speedChangeWhileHoldingDoesNotBoost();
  stopDuringBoostStopsImmediatelyAndStaysStopped();
  watchdogDuringBoostStopsAndDoesNotApplySpeed();
  watchdogAfterBoostStillStops();
  directionChangeBoostsAgain();
  fullSpeedAndZeroSpeedNeedNoBoost();
  boostEndsAcrossMillisWraparound();
  std::cout << (failures ? "FAILED: " : "all passed, failures: ") << failures << "\n";
  return failures ? 1 : 0;
}
