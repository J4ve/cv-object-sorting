// Host test of the buzzer in the real HarveyRobot.ino (included below), with
// simulated time and pins. Intent (wiring guide with the buzzer on GPIO23): GET /beep
// plays a 2200 Hz tone for 180 ms, stays silent 70 ms, then holds the pin HIGH for
// 180 ms, so a passive and an active buzzer both sound; it never blocks, and it
// leaves the motors, the 600 ms watchdog and the other pins alone.
#include <iostream>
#include "HarveyRobot.ino"

static int failures = 0;
#define CHECK(cond) do { if (!(cond)) { ++failures; \
  std::cout << "FAIL line " << __LINE__ << ": " #cond "\n"; } } while (0)

static void run(unsigned long ms) {
  for (unsigned long i = 0; i < ms; i++) { board.now++; loop(); }
}
static bool silent() { return board.toneHz[23] == 0 && board.level[23] == LOW; }

static void beepFollowsTheToneGapSteadyTiming() {
  board.now = 100000;
  server.request("/beep");
  CHECK(server.code == 200);
  CHECK(BUZZER_PIN == 23);
  CHECK(board.toneHz[23] == 2200);  // tone starts at once, without waiting for loop()
  run(179);
  CHECK(board.toneHz[23] == 2200);
  run(1);                           // 180 ms: tone ends, gap starts
  CHECK(board.toneHz[23] == 0 && board.level[23] == LOW);
  run(69);
  CHECK(board.toneHz[23] == 0 && board.level[23] == LOW);
  run(1);                           // 250 ms: steady HIGH for active buzzers
  CHECK(board.toneHz[23] == 0 && board.level[23] == HIGH);
  run(179);
  CHECK(board.level[23] == HIGH);
  run(1);                           // 430 ms: done
  CHECK(silent());
  run(1000);
  CHECK(silent());
}

static void beepLeavesMotorsAndWatchdogAlone() {
  server.request("/cmd", {{"d", "F"}, {"s", "220"}});
  CHECK(isMoving);
  run(300);
  server.request("/beep");
  CHECK(isMoving);                  // a beep is not a stop
  run(400);                         // 700 ms after /cmd: the watchdog still fires
  CHECK(!isMoving && board.duty[LEFT_EN] == 0 && board.duty[RIGHT_EN] == 0);
  run(100);                         // the beep (430 ms) is over
  CHECK(silent());
}

static void secondBeepRestartsTheSequence() {
  server.request("/beep");
  run(300);                         // inside the steady HIGH part
  CHECK(board.level[23] == HIGH);
  server.request("/beep");
  CHECK(board.toneHz[23] == 2200);
  run(180);
  CHECK(board.toneHz[23] == 0);
  run(1000);
  CHECK(silent());
}

int main() {
  setup();
  CHECK(silent());                  // setup leaves the buzzer off
  beepFollowsTheToneGapSteadyTiming();
  beepLeavesMotorsAndWatchdogAlone();
  secondBeepRestartsTheSequence();
  if (failures) { std::cout << failures << " check(s) failed\n"; return 1; }
  std::cout << "ok\n";
  return 0;
}
