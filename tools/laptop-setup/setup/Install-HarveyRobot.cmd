@echo off
rem Starts the laptop setup kept in tools\laptop-setup, so it is the first file seen after unzipping.
rem Anything after the file name goes to it, such as --camera-url.
call "%~dp0tools\laptop-setup\Install-HarveyRobot.cmd" %*
