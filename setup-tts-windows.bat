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
    echo Piper is not installed yet. Run .\setup-tts-windows.bat first.
    pause
    exit /b 1
  )
  echo Starting Piper TTS server on http://127.0.0.1:5000 with voice "%VOICE%"...
  "%VENV_DIR%\Scripts\python.exe" -m piper.http_server --host 127.0.0.1 --port 5000 --data-dir "%VOICES_DIR%" -m "%VOICE%"
  exit /b %errorlevel%
)

if not exist "%VOICES_DIR%" (
  mkdir "%VOICES_DIR%"
  if errorlevel 1 (
    echo Failed to create %VOICES_DIR%.
    pause
    exit /b 1
  )
)

if not exist "%VENV_DIR%\Scripts\python.exe" (
  set "PY_CMD="
  where py >nul 2>&1 && (
    for %%V in (3.12 3.13 3.14 3.11 3.10) do (
      if not defined PY_CMD py -%%V -c "import sys" >nul 2>&1 && set "PY_CMD=py -%%V"
    )
  )
  if not defined PY_CMD set "PY_CMD=python"
  %PY_CMD% -c "import sys; raise SystemExit(0 if (3,10) <= sys.version_info[:2] < (3,15) else 1)" >nul 2>&1
  if errorlevel 1 (
    echo ERROR: piper-tts requires Python 3.10 to 3.14 ^(onnxruntime has no wheel for Python 3.15 yet^).
    echo Install Python 3.12 from python.org and re-run .\setup-tts-windows.bat.
    pause
    exit /b 1
  )
  echo Creating isolated Python venv at %VENV_DIR% using %PY_CMD% ...
  %PY_CMD% -m venv "%VENV_DIR%"
  if errorlevel 1 (
    echo Failed to create virtual environment.
    pause
    exit /b 1
  )
)

echo Installing lightweight piper-tts[http] ...
"%VENV_DIR%\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 (
  echo Failed to upgrade pip.
  pause
  exit /b 1
)
"%VENV_DIR%\Scripts\python.exe" -m pip install "piper-tts[http]"
if errorlevel 1 (
  echo Failed to install piper-tts. Make sure you are using Python 3.10-3.14.
  pause
  exit /b 1
)

echo Downloading voice "%VOICE%" into %VOICES_DIR% ...
"%VENV_DIR%\Scripts\python.exe" -m piper.download_voices --data-dir "%VOICES_DIR%" "%VOICE%"
if errorlevel 1 (
  echo Failed to download voice "%VOICE%".
  pause
  exit /b 1
)

echo.
echo Piper TTS is ready!
echo Start the local server with:
echo   .\setup-tts-windows.bat --start %VOICE%
echo Then in LocalDesk AI -^> Settings -^> Voice Output / TTS select "Piper / Indus HTTP Server".
pause
