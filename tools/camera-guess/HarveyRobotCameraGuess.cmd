@echo off
rem Shows the five-class model's top guess on 5 frames from the robot's phone camera.
rem Reads the camera only. It never contacts the robot board.
title HarveyRobot camera guess
set "PY=%~dp0..\..\.venv\Scripts\python.exe"
set "MESSAGES=%~dp0results\last-run-messages.txt"
if not exist "%PY%" (
  echo PROBLEM: The Python environment is missing: %PY%
  echo Set it up first with install.py, see README.md next to this file.
  goto end
)
if not exist "%~dp0results" mkdir "%~dp0results"
rem TensorFlow's start-up notices go to a file, not the window, where their WARNING lines
rem look like a failure. The program prints its own PROBLEM line for every failure it sees,
rem and exits 0 to 3; any other exit code means it crashed and could not say why.
"%PY%" "%~dp0camera_guess.py" --ask %* 2>"%MESSAGES%"
set "CODE=%ERRORLEVEL%"
if %CODE% GEQ 0 if %CODE% LEQ 3 goto end
echo.
echo PROBLEM: The program stopped unexpectedly (exit code %CODE%). No pictures were saved.
echo Its last messages are in %MESSAGES%
:end
echo.
echo Press any key to close this window.
pause >nul
