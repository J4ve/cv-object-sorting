@echo off
rem The top-level watch launcher of the portable zip. It runs the loop with the Python inside this
rem folder, found next to this file, so the folder works wherever it is unzipped or moved.
setlocal
set "HARVEYROBOT_PY=%~dp0python\python.exe"
rem Nothing of another Python on this laptop may take part: no PYTHONHOME, PYTHONPATH or user packages.
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
call "%~dp0tools\robot-loop\HarveyRobot-watch.cmd" %*
