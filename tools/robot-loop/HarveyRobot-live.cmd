@echo off
title HarveyRobot sorting live (CAN MOVE THE WHEELS)
rem Runs the sort-by-class mission (go to the item, name it with the five-class model, go to its
rem class's sign) and can drive the robot's wheels. Read the warning first.
set "ROOT=%~dp0..\.."
set "PY=%ROOT%\.venv-detector\Scripts\python.exe"
rem --no-prompt, which HarveyRobot.cmd passes, skips the key press and the test id: the loop still
rem starts disarmed, and the live view shows the motor warning above its Watch and Start buttons.
set "ASK=yes"
if /i "%~1"=="--no-prompt" set "ASK="
echo ==========================================================================
echo  WARNING: THE LIVE LOOP CAN MOVE HARVEYROBOT'S MOTORS.
echo  The robot may be on the ground and connected to this laptop by cable.
echo  Keep a hand on the motor battery switch. A press on the robot's own
echo  control page takes over the wheels while held; the loop drives again
echo  about 1 s after release. The loop moves nothing until you type arm,
echo  or press Start on the live view. Type stop, press Enter, or press
echo  Stop on the live view, to stop.
echo ==========================================================================
echo.
if not exist "%PY%" (
  echo PROBLEM: The Python environment is missing: %PY%
  echo Set it up first with install.py, see README.md next to this file.
  goto end
)
if not exist "%ROOT%\models\five_class\five_class_efficientnet_b0.pt" (
  echo PROBLEM: The five-class item model is missing: %ROOT%\models\five_class
  echo Set it up first with install.py, see README.md next to this file.
  goto end
)
if not exist "%ROOT%\src\robot\profile.json" (
  echo PROBLEM: The profile is missing: %ROOT%\src\robot\profile.json
  goto end
)
if defined ASK pause
rem The id goes to run.py in an environment variable, so nothing typed here is parsed as a command.
set "HARVEYROBOT_TEST_ID="
if defined ASK set /p "HARVEYROBOT_TEST_ID=Test id for this run (letters, digits, - _ . ; Enter skips): "
pushd "%ROOT%"
"%PY%" src\robot\run.py live --policy src.robot.sort_mission:policy --open
echo.
echo Copying the run's log and pictures off this computer (its recorded frames stay here)...
"%PY%" tools\robot-loop\copy_runs.py
echo.
echo Making the run's video and key-moment pictures in "HarveyRobot test photos" on the desktop (they stay here)...
"%PY%" tools\robot-loop\make_photos.py --latest
popd
:end
echo.
echo Press any key to close this window.
pause >nul
