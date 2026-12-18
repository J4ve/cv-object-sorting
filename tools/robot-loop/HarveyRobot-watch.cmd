@echo off
title HarveyRobot watch (no robot contact)
rem Runs the go-to-item policy on the phone camera and shows the page on this computer.
rem It opens no connection to the robot and sends it nothing. Each move shows as "would send".
set "ROOT=%~dp0..\.."
set "PY=%ROOT%\.venv-detector\Scripts\python.exe"
if not exist "%PY%" (
  echo PROBLEM: The Python environment is missing: %PY%
  echo Set it up first with install.py, see README.md next to this file.
  goto end
)
if not exist "%ROOT%\src\robot\profile.json" (
  echo PROBLEM: The profile is missing: %ROOT%\src\robot\profile.json
  goto end
)
rem The id goes to run.py in an environment variable, so nothing typed here is parsed as a command.
set "HARVEYROBOT_TEST_ID="
set /p "HARVEYROBOT_TEST_ID=Test id for this run (letters, digits, - _ . ; Enter skips): "
pushd "%ROOT%"
"%PY%" src\robot\run.py watch --policy src.robot.goto_item:policy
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
