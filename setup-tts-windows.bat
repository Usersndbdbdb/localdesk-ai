@echo off
setlocal
cd /d "%~dp0"

set "VENV_DIR=%~dp0.tts-venv"
set "VOICES_DIR=%~dp0voices"
set "VOICE=en_US-lessac-medium"
set "START_ONLY=0"

if "%~1"=="--start" (
  set "START_ONLY=1"
  if not "%~2"=="" set "VOICE=%~2"
) else if not "%~1"=="" (
  set "VOICE=%~1"
)

if "%START_ONLY%"=="1" (
  if not exist "%VENV_DIR%\Scripts\python.exe" (
    echo Piper is not installed yet. Run setup-tts-windows.bat first.
    pause
    exit /b 1
  )
  echo Starting Piper TTS server on http://127.0.0.1:5000 with voice "%VOICE%"...
  "%VENV_DIR%\Scripts\python.exe" -m piper.http_server --host 127.0.0.1 --port 5000 --data-dir "%VOICES_DIR%" -m "%VOICE%"
  exit /b %errorlevel%
)

if not exist "%VOICES_DIR%" mkdir "%VOICES_DIR%"
if not exist "%VENV_DIR%\Scripts\python.exe" (
  echo Creating isolated Python venv at %VENV_DIR% ...
  python -m venv "%VENV_DIR%"
)

echo Installing lightweight piper-tts[http] ...
"%VENV_DIR%\Scripts\pip.exe" install --upgrade pip
"%VENV_DIR%\Scripts\pip.exe" install "piper-tts[http]"

echo Downloading voice "%VOICE%" into %VOICES_DIR% ...
"%VENV_DIR%\Scripts\python.exe" -m piper.download_voices --data-dir "%VOICES_DIR%" "%VOICE%"

echo.
echo Piper TTS is ready!
echo Start the local server with:
echo   setup-tts-windows.bat --start %VOICE%
echo Then in LocalDesk AI -^> Settings -^> Voice / TTS select "Piper HTTP Server (Offline)".
pause
