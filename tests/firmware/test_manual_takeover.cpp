// Host test of the drive page taking over from the laptop's loop, in the real
// HarveyRobot.ino (included below) with simulated time and pins. Intent (the
// captain's ask, with the choice "takes over while held"): while the loop drives the
// robot, a press on the drive page controls the wheels while it is held, and the
// loop's commands drive again about 1 s after the press is let go. The 600 ms stop
// after the last obeyed command and the page's STOP keep working as before.
#include <iostream>
#include <map>
#include "HarveyRobot.ino"

static int failures = 0;
#define CHECK(cond) do { if (!(cond)) { ++failures; \
  std::cout << "FAIL line " << __LINE__ << ": " #cond "\n"; } } while (0)

static void run(unsigned long ms) {
  for (unsigned long i = 0; i < ms; i++) { board.now++; loop(); }
}

// What the wheel pins show now: F, B, L or R, or S when every pin is off.
static char wheels() {
  if (!isMoving && board.duty[LEFT_EN] == 0 && board.duty[RIGHT_EN] == 0 &&
      board.level[LEFT_IN1] == LOW && board.level[LEFT_IN2] == LOW &&
      board.level[RIGHT_IN1] == LOW && board.level[RIGHT_IN2] == LOW) return 'S';
  int left = board.level[LEFT_IN1] - board.level[LEFT_IN2];     // 1 forward, -1 back
  int right = board.level[RIGHT_IN1] - board.level[RIGHT_IN2];
  if (left > 0 && right > 0) return 'F';
  if (left < 0 && right < 0) return 'B';
  if (left < 0 && right > 0) return 'L';
  if (left > 0 && right < 0) return 'R';
  return '?';
}

// The laptop's loop, as src/robot/drive.py sends it. The reply must stay 200 "OK",
// obeyed or not: any other reply faults the loop.
static void loopSends(char d) {
  server.request("/cmd", {{"d", std::string(1, d)}, {"s", "150"}});
  CHECK(server.code == 200 && server.body == "OK");
}

// The drive page's fetch: buttons, keys and gamepad all go through it.
static void pageSends(char d) {
  server.request("/cmd", {{"d", std::string(1, d)}, {"s", "220"}, {"manual", "1"}});
  CHECK(server.code == 200 && server.body == "OK");
}

// ms milliseconds in which the loop sends loopDir every 100 ms (its tick) and, unless
// pageDir is 0, the page repeats a held pageDir every 180 ms. Counts the
// milliseconds the wheels spent in each state.
static std::map<char, int> drive(unsigned long ms, char loopDir, char pageDir) {
  std::map<char, int> seen;
  for (unsigned long i = 0; i < ms; i++) {
    if (pageDir && i % 180 == 0) pageSends(pageDir);
    if (i % 100 == 0) loopSends(loopDir);
    board.now++;
    loop();
    seen[wheels()]++;
  }
  return seen;
}

static void theLoopDrivesWhileThePageWasNeverPressed() {
  // Right after power-on: a robot that has never seen a press holds nothing back.
  CHECK((drive(500, 'L', 0) == std::map<char, int>{{'L', 500}}));
  loopSends('S');                   // the laptop's own Stop
  CHECK(wheels() == 'S');
}

static void aHeldPressTakesOverAndTheLoopDrivesAgain1sAfterRelease() {
  drive(300, 'L', 0);
  CHECK(wheels() == 'L');
  // The loop's moves and its stop decisions both wait while the press is held.
  CHECK((drive(1500, 'L', 'F') == std::map<char, int>{{'F', 1500}}));
  CHECK((drive(500, 'S', 'F') == std::map<char, int>{{'F', 500}}));
  pageSends('S');                   // let go: the page sends one stop
  CHECK(wheels() == 'S');
  CHECK((drive(999, 'L', 0) == std::map<char, int>{{'S', 999}}));
  loopSends('L');                   // 999 ms after release: still waiting
  CHECK(wheels() == 'S');
  run(1);
  loopSends('L');                   // 1000 ms after release: the loop drives again
  CHECK(wheels() == 'L');
  CHECK((drive(300, 'L', 0) == std::map<char, int>{{'L', 300}}));
}

static void aPageThatGoesQuietMidPressStillStopsAfter600ms() {
  run(2000);
  drive(300, 'L', 0);
  pageSends('F');                   // one press, then nothing more from the page
  // The loop's ignored commands must not keep the press alive.
  CHECK((drive(1000, 'L', 0) == std::map<char, int>{{'F', 600}, {'S', 400}}));
  CHECK(wheels() == 'S' && watchdogTripped);
  loopSends('L');                   // 1000 ms after the last press
  CHECK(wheels() == 'L');
}

static void theStopButtonStopsTheLoopsMoveAtOnce() {
  run(2000);
  drive(300, 'F', 0);
  CHECK(wheels() == 'F');
  pageSends('S');                   // STOP, Space or a released press
  CHECK(wheels() == 'S');
  CHECK((drive(999, 'F', 0) == std::map<char, int>{{'S', 999}}));
  run(1);
  loopSends('F');
  CHECK(wheels() == 'F');
}

int main() {
  setup();
  theLoopDrivesWhileThePageWasNeverPressed();
  aHeldPressTakesOverAndTheLoopDrivesAgain1sAfterRelease();
  aPageThatGoesQuietMidPressStillStopsAfter600ms();
  theStopButtonStopsTheLoopsMoveAtOnce();
  if (failures) { std::cout << failures << " check(s) failed\n"; return 1; }
  std::cout << "ok\n";
  return 0;
}
