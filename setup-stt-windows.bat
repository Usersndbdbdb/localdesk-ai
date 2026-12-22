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

if not exist "%MODELS_DIR%" mkdir "%MODELS_DIR%"
if not exist "%VENV_DIR%\Scripts\python.exe" (
  echo Creating isolated Python venv at %VENV_DIR% ...
  python -m venv "%VENV_DIR%"
)

echo Installing lightweight faster-whisper (CPU int8, no CUDA required)...
"%VENV_DIR%\Scripts\pip.exe" install --upgrade pip
"%VENV_DIR%\Scripts\pip.exe" install faster-whisper

echo Pre-downloading Whisper model "%MODEL%" into %MODELS_DIR% ...
"%VENV_DIR%\Scripts\python.exe" -c "from faster_whisper import WhisperModel; WhisperModel(r'%MODEL%', device='cpu', compute_type='int8', download_root=r'%MODELS_DIR%'); print('Model ready!')"

echo.
echo Offline Whisper STT is ready!
echo Start the local server with:
echo   .\setup-stt-windows.bat --start %MODEL%
echo Then in LocalDesk AI -^> Settings -^> Voice Input / Speech-to-Text select "Whisper HTTP Server (Offline)".
pause
