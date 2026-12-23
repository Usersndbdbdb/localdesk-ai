@echo off
setlocal
cd /d "%~dp0"

set "VENV_DIR=%~dp0.stt-venv"
set "MODELS_DIR=%~dp0stt-models"
set "MODEL=base.en"
set "START_ONLY=0"

if "%~1"=="--start" (
  set "START_ONLY=1"
  if not "%~2"=="" set "MODEL=%~2"
) else if not "%~1"=="" (
  set "MODEL=%~1"
)

if "%START_ONLY%"=="1" (
  if not exist "%VENV_DIR%\Scripts\python.exe" (
    echo Whisper STT is not installed yet. Run .\setup-stt-windows.bat first.
    pause
    exit /b 1
  )
  echo Starting Whisper STT server on http://127.0.0.1:5001 with model "%MODEL%"...
  "%VENV_DIR%\Scripts\python.exe" "%~dp0whisper_stt_server.py" --host 127.0.0.1 --port 5001 --model "%MODEL%" --download-root "%MODELS_DIR%"
  exit /b %errorlevel%
)

if not exist "%MODELS_DIR%" (
  mkdir "%MODELS_DIR%"
  if errorlevel 1 (
    echo Failed to create %MODELS_DIR%.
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
    echo ERROR: faster-whisper requires Python 3.10 to 3.14 ^(onnxruntime has no wheel for Python 3.15 yet^).
    echo Install Python 3.12 from python.org and re-run .\setup-stt-windows.bat.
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

echo Installing lightweight faster-whisper (CPU int8, no CUDA required)...
"%VENV_DIR%\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 (
  echo Failed to upgrade pip.
  pause
  exit /b 1
)
"%VENV_DIR%\Scripts\python.exe" -m pip install faster-whisper
if errorlevel 1 (
  echo Failed to install faster-whisper. Make sure you are using Python 3.10-3.14.
  pause
  exit /b 1
)

echo Pre-downloading Whisper model "%MODEL%" into %MODELS_DIR% ...
"%VENV_DIR%\Scripts\python.exe" -c "import sys; from faster_whisper import WhisperModel; WhisperModel(sys.argv[1], device='cpu', compute_type='int8', download_root=sys.argv[2]); print('Model ready!')" "%MODEL%" "%MODELS_DIR%"
if errorlevel 1 (
  echo Failed to download Whisper model "%MODEL%".
  pause
  exit /b 1
)

echo.
echo Offline Whisper STT is ready!
echo Start the local server with:
echo   .\setup-stt-windows.bat --start %MODEL%
echo Then in LocalDesk AI -^> Settings -^> Voice Input / Speech-to-Text select "Whisper HTTP Server (Offline)".
pause
