@echo off
setlocal EnableExtensions
title HarveyRobot
rem Double-click this to run the HarveyRobot sorting loop from this repository's own code.
rem The first run on a computer sets the loop up here (tools\robot-loop\install.py with this
rem folder as --dest): a Python environment in .venv-detector, the YOLO26n weights, and
rem src\robot\profile.json and runs.json. Then it asks for watch (the default, sends the robot
rem nothing) or live (can move the wheels), and starts tools\robot-loop\HarveyRobot-watch.cmd or
rem HarveyRobot-live.cmd from this folder, which open the live view in the browser.
cd /d "%~dp0"
set "PY=%~dp0.venv-detector\Scripts\python.exe"
if exist "%PY%" if exist "src\robot\profile.json" goto menu

echo ==========================================================================
echo  First run here: setting up the robot loop in %~dp0
echo  It needs the Internet once and can take 10 minutes. Leave this window open.
echo ==========================================================================
set "BASE="
py -3.12 --version >nul 2>&1 && set "BASE=py -3.12"
if not defined BASE python -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))" >nul 2>&1 && set "BASE=python"
if not defined BASE (
  echo PROBLEM: Python 3.12 is not installed. Install it from python.org, then run this again.
  goto end
)
rem The trailing dot keeps the folder's last backslash from escaping the closing quote.
%BASE% tools\robot-loop\install.py --dest "%~dp0."
if errorlevel 1 (
  echo.
  echo PROBLEM: The setup stopped before it finished; the lines above say why.
  echo Run this again when the computer is online. It starts the setup over.
  goto end
)
if not exist "%PY%" goto end

:menu
set "CODE="
for /f "delims=" %%c in ('git -C "%~dp0." log -1 "--format=%%h %%cd" "--date=format:%%b %%d %%H:%%M" 2^>nul') do set "CODE=%%c"
echo ==========================================================================
echo  HarveyRobot sorting loop, from %~dp0
if defined CODE echo  Code: commit %CODE%
echo.
echo  Press Enter  WATCH: the camera and the live view only.
echo               Nothing is sent to the robot. The wheels cannot move.
echo.
echo  Type live    LIVE: CAN MOVE THE WHEELS. The motor warning comes first.
echo.
echo  The live view opens in the browser. Its Start button starts a fresh run
echo  and Stop stops it. In this window, type arm, stop, or quit to end.
echo ==========================================================================
set "ANSWER="
set /p "ANSWER=Press Enter for watch, or type live: "
rem Read with delayed expansion, so a typed quote or ampersand is only text.
setlocal EnableDelayedExpansion
if /i "!ANSWER!"=="live" (set "PICK=live") else (set "PICK=watch")
endlocal & set "PICK=%PICK%"
if "%PICK%"=="live" goto live
echo Starting WATCH: nothing is sent to the robot.
call "%~dp0tools\robot-loop\HarveyRobot-watch.cmd"
goto :eof

:live
call "%~dp0tools\robot-loop\HarveyRobot-live.cmd"
goto :eof

:end
echo.
echo Press any key to close this window.
pause >nul
