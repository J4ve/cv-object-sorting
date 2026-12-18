@echo off
setlocal
title HarveyRobot laptop setup
rem Sets up the robot loop, its page on 127.0.0.1:8765 and the YOLO26n model on this laptop, from
rem the copy of the repository this file sits in. It needs no Python already installed.
rem It sends nothing to the robot, flashes nothing and asks for no password.
rem Anything after the file name goes to tools\robot-loop\install.py, such as --camera-url.
rem No parenthesized blocks below: a folder named like "cv-object-sorting-main (1)" would end one early.
set "CODE=1"
set "REPO=%~dp0..\.."
set "DEST=%USERPROFILE%\HarveyRobotLoop"
if defined HARVEYROBOT_LOOP_DIR set "DEST=%HARVEYROBOT_LOOP_DIR%"
set "DESKTOP="
for /f "usebackq delims=" %%D in (`powershell -NoProfile -Command "[Environment]::GetFolderPath('Desktop')"`) do set "DESKTOP=%%D"
if not defined DESKTOP set "DESKTOP=%USERPROFILE%\Desktop"
echo ==========================================================================
echo  HarveyRobot laptop setup
echo  Installs the robot loop, its page and the YOLO26n model into
echo    %DEST%
echo  and puts the watch and live launchers on the Desktop.
echo  It needs the Internet, downloads about 250 MB and uses about 1.3 GB of disk.
echo  It sends nothing to the robot, flashes nothing and asks for no password.
echo ==========================================================================
echo.
if not exist "%REPO%\tools\robot-loop\install.py" goto no_repo
echo Step 1 of 2: Python
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0get_python.ps1" -Folder "%DEST%\python"
if errorlevel 1 goto no_python
echo.
echo Step 2 of 2: the robot loop, PyTorch, Ultralytics and YOLO26n
rem No PYTHONHOME or PYTHONPATH of another Python on this laptop may leak into this one.
set "PYTHONHOME="
set "PYTHONPATH="
"%DEST%\python\python.exe" "%REPO%\tools\robot-loop\install.py" --dest "%DEST%" --launchers "%DESKTOP%" --code-version %*
if errorlevel 1 goto no_loop
set "CODE=0"
echo.
echo ==========================================================================
echo  Set up. Next:
echo  1. Join this laptop to the same Wi-Fi as the robot and the camera phone.
echo  2. Double-click HarveyRobot-watch.cmd on the Desktop. It reads the camera
echo     and sends nothing to the robot. Open http://127.0.0.1:8765/ in a browser.
echo  3. If a phone changed, use that page's "Swap a phone" link.
echo  HarveyRobot-live.cmd can move the wheels. Read its warning first.
echo ==========================================================================
goto end
:no_repo
echo PROBLEM: %REPO%\tools\robot-loop\install.py is missing.
echo Run this file from inside the downloaded cv-object-sorting folder, not on its own.
goto end
:no_python
echo PROBLEM: Python could not be set up. Nothing else was installed.
goto end
:no_loop
echo.
echo PROBLEM: The robot loop install stopped; see the lines above. Run this file again to retry.
:end
echo.
echo Press any key to close this window.
pause >nul
exit /b %CODE%
