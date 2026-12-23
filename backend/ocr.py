"""Cross-platform offline Screen Capture + OCR for LocalDesk AI.

Zero external Python dependencies:
- Windows: Built-in Windows.Media.Ocr.OcrEngine (WinRT via Windows PowerShell 5.1) + GDI screen capture,
  with optional Tesseract CLI fallback.
- Linux: grim (Wayland) / scrot / maim / gnome-screenshot / ImageMagick import + Tesseract CLI.
- macOS: screencapture + Tesseract CLI.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}
MAX_IMAGE_BYTES = 25 * 1024 * 1024

_TESS_LANG_MAP = {
    "en": "eng",
    "en-us": "eng",
    "en-gb": "eng",
    "en-in": "eng",
    "hi": "hin",
    "hi-in": "hin",
    "es": "spa",
    "fr": "fra",
    "de": "deu",
    "ja": "jpn",
    "zh": "chi_sim",
}

_WIN_PS_CAPTURE_AND_OCR = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$mode = $env:LOCALDESK_OCR_MODE
$imgPath = $env:LOCALDESK_OCR_IMAGE
$langTag = $env:LOCALDESK_OCR_LANG
$doCapture = ($mode -eq 'screen' -or $mode -eq 'active_window')
$doOcr = ($env:LOCALDESK_OCR_RUN_OCR -ne '0')

if ($doCapture) {
    Add-Type -AssemblyName System.Drawing
    Add-Type -AssemblyName System.Windows.Forms
    try {
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class LocalDeskWin32 {
    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
}
"@ -ErrorAction SilentlyContinue
        [void][LocalDeskWin32]::SetProcessDPIAware()
    } catch {}

    $bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    $x = $bounds.X
    $y = $bounds.Y
    $w = $bounds.Width
    $h = $bounds.Height

    if ($mode -eq 'active_window') {
        try {
            $hwnd = [LocalDeskWin32]::GetForegroundWindow()
            $rect = New-Object LocalDeskWin32+RECT
            if ($hwnd -ne [IntPtr]::Zero -and [LocalDeskWin32]::GetWindowRect($hwnd, [ref]$rect)) {
                $rw = $rect.Right - $rect.Left
                $rh = $rect.Bottom - $rect.Top
                if ($rect.Left -gt -10000 -and $rect.Top -gt -10000 -and $rw -gt 20 -and $rh -gt 20) {
                    $x = $rect.Left
                    $y = $rect.Top
                    $w = $rw
                    $h = $rh
                }
            }
        } catch {}
    }

    $bmp = $null
    $gfx = $null
    try {
        $bmp = New-Object System.Drawing.Bitmap($w, $h)
        $gfx = [System.Drawing.Graphics]::FromImage($bmp)
        $gfx.CopyFromScreen($x, $y, 0, 0, (New-Object System.Drawing.Size($w, $h)))
        $bmp.Save($imgPath, [System.Drawing.Imaging.ImageFormat]::Png)
    } finally {
        if ($gfx -ne $null) { $gfx.Dispose() }
        if ($bmp -ne $null) { $bmp.Dispose() }
    }
}

if (-not $doOcr) {
    exit 0
}

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and
    $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await-WinRT {
    param($WinRtOp, [Type]$ResultType)
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtOp))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$engine = $null
if ($langTag -and $langTag.ToLower() -ne 'auto') {
    try {
        $lang = New-Object Windows.Globalization.Language($langTag)
        if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($lang)) {
            $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
        }
    } catch {}
}
if ($engine -eq $null) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if ($engine -eq $null) {
    throw 'Windows OCR engine is unavailable (install a language pack with OCR support in Windows Settings).'
}

$stream = $null
$softBmp = $null
try {
    $file = Await-WinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync($imgPath)) ([Windows.Storage.StorageFile])
    $stream = Await-WinRT ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $softBmp = Await-WinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $ocrResult = Await-WinRT ($engine.RecognizeAsync($softBmp)) ([Windows.Media.Ocr.OcrResult])
    if ($ocrResult -and $ocrResult.Lines) {
        $lines = @()
        foreach ($line in $ocrResult.Lines) {
            if ($line.Text) { $lines += $line.Text }
        }
        [Console]::Out.Write(($lines -join "`n"))
    }
} finally {
    if ($softBmp -ne $null) { $softBmp.Dispose() }
    if ($stream -ne $null) { $stream.Dispose() }
}
"""


class OCRError(Exception):
    """Raised when screen capture or OCR fails or required OS tools are missing."""


def _find_win_powershell() -> str | None:
    """Prefer Windows PowerShell 5.1 (includes System.Runtime.WindowsRuntime)."""
    return shutil.which("powershell.exe") or shutil.which("powershell")


def _find_tesseract() -> str | None:
    found = shutil.which("tesseract")
    if found:
        return found
    if platform.system() == "Windows":
        for cand in (
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Tesseract-OCR" / "tesseract.exe",
        ):
            if cand.is_file():
                return str(cand)
    return None


def _find_posix_screenshot_tool() -> str | None:
    system = platform.system()
    if system == "Darwin":
        return shutil.which("screencapture")
    candidates = ("grim", "scrot", "maim", "gnome-screenshot", "import")
    for cmd in candidates:
        if cmd == "grim" and not os.environ.get("WAYLAND_DISPLAY"):
            continue
        if shutil.which(cmd):
            return cmd
    for cmd in candidates:
        if shutil.which(cmd):
            return cmd
    return None


def _normalize_tesseract_lang(language: str) -> str | None:
    raw = str(language or "").strip().lower()
    if not raw or raw in ("auto", "detect"):
        return None
    if raw in _TESS_LANG_MAP:
        return _TESS_LANG_MAP[raw]
    prefix = raw.split("-")[0]
    if prefix in _TESS_LANG_MAP:
        return _TESS_LANG_MAP[prefix]
    if len(raw) == 3 and raw.isalpha():
        return raw
    return None


def _normalize_win_lang(language: str) -> str:
    raw = str(language or "").strip()
    if not raw or raw.lower() in ("auto", "detect"):
        return "auto"
    if raw.lower() == "eng":
        return "en-US"
    if raw.lower() == "hin":
        return "hi-IN"
    return raw


def detect_ocr_capabilities() -> dict[str, Any]:
    """Report available screen capture and OCR engines on the host PC."""
    system = platform.system()
    tesseract = _find_tesseract()
    if system == "Windows":
        ps = _find_win_powershell()
        engine = "windows_ocr" if ps else ("tesseract" if tesseract else "none")
        screenshot_tool = "powershell_gdi" if ps else "none"
        ready = engine != "none" and screenshot_tool != "none"
        hint = (
            "Windows built-in OCR (Windows.Media.Ocr) and screen capture are ready with zero extra downloads."
            if ps
            else "Install Tesseract OCR (winget install UB-Mannheim.TesseractOCR) or ensure Windows PowerShell 5.1 is available."
        )
    elif system == "Darwin":
        sc = _find_posix_screenshot_tool()
        engine = "tesseract" if tesseract else "none"
        screenshot_tool = sc or "none"
        ready = engine != "none" and screenshot_tool != "none"
        hint = (
            "macOS screencapture + Tesseract OCR ready."
            if ready
            else "Install Tesseract OCR to enable screen reading: brew install tesseract"
        )
    else:
        sc = _find_posix_screenshot_tool()
        engine = "tesseract" if tesseract else "none"
        screenshot_tool = sc or "none"
        ready = engine != "none" and screenshot_tool != "none"
        if ready:
            hint = f"Offline screen OCR ready ({screenshot_tool} + tesseract)."
        else:
            missing = []
            if not sc:
                missing.append("scrot (X11) or grim (Wayland)")
            if not tesseract:
                missing.append("tesseract-ocr")
            hint = f"Missing {', '.join(missing)}. Install with: sudo apt install tesseract-ocr scrot (or grim on Wayland)."

    return {
        "os": system,
        "ready": ready,
        "ocr_engine": engine,
        "screenshot_tool": screenshot_tool,
        "tesseract_installed": bool(tesseract),
        "hint": hint,
    }


def _low_priority_preexec() -> None:
    if hasattr(os, "nice"):
        try:
            os.nice(10)
        except OSError:
            pass


def _tesseract_preexec() -> Any:
    if platform.system() != "Windows" and hasattr(os, "nice"):
        return _low_priority_preexec
    return None


def _run_tesseract(image_path: Path, language: str = "en") -> str:
    tess = _find_tesseract()
    if not tess:
        raise OCRError(
            "Tesseract OCR is not installed. "
            "On Linux: `sudo apt install tesseract-ocr`. "
            "On macOS: `brew install tesseract`. "
            "On Windows: `winget install UB-Mannheim.TesseractOCR`."
        )
    argv = [tess, str(image_path), "stdout", "--psm", "3"]
    tess_lang = _normalize_tesseract_lang(language)
    if tess_lang:
        argv.extend(["-l", tess_lang])

    preexec = _tesseract_preexec()
    proc = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        timeout=30,
        preexec_fn=preexec,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        # If the requested language pack isn't installed, retry with default English/installed pack
        if tess_lang and ("Error opening data file" in err or "Failed loading language" in err):
            retry = subprocess.run(
                [tess, str(image_path), "stdout", "--psm", "3"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                timeout=30,
                preexec_fn=preexec,
            )
            if retry.returncode == 0:
                return (retry.stdout or "").strip()
        raise OCRError(f"Tesseract OCR failed: {err[:400] or f'exit {proc.returncode}'}")
    return (proc.stdout or "").strip()


def _run_windows_ps_ocr(image_path: Path, mode: str, language: str = "en", run_ocr: bool = True) -> str:
    ps = _find_win_powershell()
    if not ps:
        raise OCRError("Windows PowerShell 5.1 (powershell.exe) not found.")
    env = dict(os.environ)
    env["LOCALDESK_OCR_MODE"] = mode
    env["LOCALDESK_OCR_IMAGE"] = str(image_path)
    env["LOCALDESK_OCR_LANG"] = _normalize_win_lang(language)
    env["LOCALDESK_OCR_RUN_OCR"] = "1" if run_ocr else "0"
    try:
        proc = subprocess.run(
            [ps, "-NoProfile", "-NonInteractive", "-STA", "-Command", _WIN_PS_CAPTURE_AND_OCR],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=30,
        )
    except subprocess.TimeoutExpired as exc:
        raise OCRError("Windows screen OCR timed out after 30 seconds.") from exc

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise OCRError(f"Windows OCR failed: {err[:500] or f'exit {proc.returncode}'}")
    return (proc.stdout or "").strip()


def _capture_posix_screenshot(out_path: Path, active_window: bool = False) -> str:
    tool = _find_posix_screenshot_tool()
    if not tool:
        if platform.system() == "Darwin":
            raise OCRError("macOS screencapture command not found.")
        raise OCRError(
            "No screenshot tool found. Install `scrot` (X11) or `grim` (Wayland): "
            "`sudo apt install scrot tesseract-ocr`."
        )

    if platform.system() == "Darwin":
        argv = [tool, "-x", str(out_path)]
    elif tool == "grim":
        argv = [tool, str(out_path)]
    elif tool == "scrot":
        argv = [tool, "-u", str(out_path)] if active_window else [tool, str(out_path)]
    elif tool == "maim":
        argv = [tool, str(out_path)]
        if active_window and shutil.which("xdotool"):
            wid_proc = subprocess.run(
                ["xdotool", "getactivewindow"],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=5,
            )
            wid = (wid_proc.stdout or "").strip()
            if wid_proc.returncode == 0 and wid.isdigit():
                argv = [tool, "-i", wid, str(out_path)]
    elif tool == "gnome-screenshot":
        argv = [tool, "-w", "-f", str(out_path)] if active_window else [tool, "-f", str(out_path)]
    else:  # ImageMagick import
        argv = [tool, "-window", "root", str(out_path)]

    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=15,
        )
    except subprocess.TimeoutExpired as exc:
        raise OCRError(f"Screenshot tool '{tool}' timed out.") from exc

    if proc.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise OCRError(f"Screen capture failed ({tool}): {err[:400] or f'exit {proc.returncode}'}")
    return tool


def ocr_image_file(image_path: Path, language: str = "en") -> tuple[str, str]:
    """Run offline OCR on an existing image file. Returns (extracted_text, engine_name)."""
    if os.path.islink(image_path):
        raise OCRError(f"Refusing to read symlink image path: {image_path}")
    if not image_path.is_file():
        raise OCRError(f"Image file not found: {image_path}")
    if image_path.suffix.lower() not in IMAGE_EXTENSIONS:
        raise OCRError(f"Unsupported image format '{image_path.suffix}'. Use PNG, JPG, BMP, WebP, or TIFF.")
    if image_path.stat().st_size > MAX_IMAGE_BYTES:
        raise OCRError("Image exceeds the 25 MB limit.")

    if platform.system() == "Windows" and _find_win_powershell():
        try:
            text = _run_windows_ps_ocr(image_path, mode="image", language=language, run_ocr=True)
            return text, "windows_ocr"
        except OCRError:
            if _find_tesseract():
                return _run_tesseract(image_path, language=language), "tesseract"
            raise

    return _run_tesseract(image_path, language=language), "tesseract"


def capture_and_ocr(
    target: str = "screen",
    image_path: str | None = None,
    workspace_dir: str = ".",
    language: str = "en",
    max_chars: int = 12000,
    allowed_dirs: list[str] | None = None,
) -> dict[str, Any]:
    """Capture screen / active window (or read an image file) and extract text via offline OCR."""
    mode = str(target or "screen").strip().lower()
    if mode not in ("screen", "active_window", "image"):
        raise OCRError(f"Invalid target '{target}'. Use 'screen', 'active_window', or 'image'.")

    limit = max(200, min(50000, int(max_chars or 12000)))

    if mode == "image":
        raw_path = str(image_path or "").strip()
        if not raw_path:
            raise OCRError("image_path is required when target='image'.")
        from backend.tools import resolve_allowed_path

        try:
            resolved = resolve_allowed_path(
                raw_path,
                workspace_dir=workspace_dir,
                allowed_dirs=allowed_dirs,
                must_exist=True,
            )
        except PermissionError as exc:
            raise OCRError(str(exc)) from exc
        except FileNotFoundError as exc:
            raise OCRError(f"Image file not found: {raw_path}") from exc
        text, engine = ocr_image_file(resolved, language=language)
    else:
        with tempfile.TemporaryDirectory(prefix="localdesk_ocr_") as td:
            tmp_png = Path(td) / "capture.png"
            if platform.system() == "Windows" and _find_win_powershell():
                try:
                    text = _run_windows_ps_ocr(tmp_png, mode=mode, language=language, run_ocr=True)
                    engine = "windows_ocr"
                except OCRError:
                    if tmp_png.is_file() and _find_tesseract():
                        text = _run_tesseract(tmp_png, language=language)
                        engine = "tesseract"
                    else:
                        raise
            else:
                _capture_posix_screenshot(tmp_png, active_window=(mode == "active_window"))
                text, engine = ocr_image_file(tmp_png, language=language)

    clean = (text or "").strip()
    truncated = len(clean) > limit
    if truncated:
        clean = clean[:limit].rstrip() + "\n... [truncated]"

    from backend.logs import log_event

    log_event("INFO", "ocr", f"Screen OCR completed ({mode}, engine={engine}, chars={len(clean)})")
    return {
        "text": clean,
        "engine": engine,
        "target": mode,
        "chars": len(clean),
        "truncated": truncated,
    }
