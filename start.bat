@echo off
setlocal EnableDelayedExpansion
title Douyin Thai Subtitle Studio
cd /d "%~dp0"

set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"

echo ==================================================
echo   Douyin Thai Subtitle Studio - Windows Pack
echo ==================================================
echo.

REM 1. Auto-install uv (also manages Python 3.12 automatically)
where uv >nul 2>&1
if errorlevel 1 (
  echo [1/4] Dang cai dat uv (tu dong quan ly Python 3.12)...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
  set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%PATH%"
  where uv >nul 2>&1
  if errorlevel 1 (
    echo [LOI] Khong cai duoc uv. Hay kiem tra mang va chay lai start.bat.
    pause
    exit /b 1
  )
) else (
  echo [1/4] Da co uv.
)

REM 2. Auto-install FFmpeg via winget if missing
where ffmpeg >nul 2>&1
if errorlevel 1 (
  echo [2/4] Dang cai dat FFmpeg...
  where winget >nul 2>&1
  if not errorlevel 1 (
    winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements
    for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')"`) do set "PATH=%%P;%USERPROFILE%\.local\bin;%LOCALAPPDATA%\Microsoft\WinGet\Links"
  )
  where ffmpeg >nul 2>&1
  if errorlevel 1 (
    echo [CANH BAO] Chua tim thay ffmpeg trong PATH. Neu xuat video bao loi, hay dong cua so nay va mo lai start.bat.
  )
) else (
  echo [2/4] Da co FFmpeg.
)

REM 3. Sync Python 3.12 + AI libraries (FunASR, OpenCC, Faster-Whisper, FastAPI)
echo [3/4] Dang dong bo moi truong Python & thu vien AI...
uv sync
if errorlevel 1 (
  echo [LOI] Dong bo thu vien that bai.
  pause
  exit /b 1
)

REM 4. Auto-install Playwright Chromium once for HarfBuzz Thai subtitles & Douyin scan
if not exist ".venv\.chromium_installed" (
  echo [4/4] Dang cai trinh duyet Chromium (chi tai 1 lan dau)...
  uv run playwright install chromium
  if not errorlevel 1 (
    echo ok > ".venv\.chromium_installed"
  )
) else (
  echo [4/4] Da co Chromium.
)

echo.
echo Dang khoi dong app tai http://127.0.0.1:8000 ...
echo (Giu cua so den nay mo trong khi su dung app)
echo.
start "" /b powershell -NoProfile -Command "foreach ($i in 1..600) { try { (New-Object Net.Sockets.TcpClient('127.0.0.1', 8000)).Close(); Start-Process 'http://127.0.0.1:8000'; break } catch { Start-Sleep -Milliseconds 500 } }"
uv run uvicorn backend.api.app:app --host 127.0.0.1 --port 8000
pause
