@echo off
title LocalDesk AI
cd /d "%~dp0"
python localdesk.py --open
if errorlevel 1 (
  echo.
  echo Failed to launch LocalDesk AI. Make sure Python 3.10+ is installed and in PATH.
  pause
)
