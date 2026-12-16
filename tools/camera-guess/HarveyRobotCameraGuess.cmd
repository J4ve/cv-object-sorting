@echo off
rem Shows the five-class model's top guess on 5 frames from the robot's phone camera.
rem Reads the camera only. It never contacts the robot board.
title HarveyRobot camera guess
set "PY=%~dp0..\..\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo The Python environment is missing: %PY%
  echo Set it up first with install.py, see README.md next to this file.
  goto end
)
"%PY%" "%~dp0camera_guess.py" --ask %*
:end
echo.
echo Press any key to close this window.
pause >nul
