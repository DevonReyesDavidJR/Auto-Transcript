@echo off
setlocal
cd /d "%~dp0"

where uv >nul 2>&1
if errorlevel 1 (
  echo [LOI] Chua cai uv. Tai nhanh bang PowerShell:
  echo   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  pause
  exit /b 1
)

where ffmpeg >nul 2>&1
if errorlevel 1 (
  echo [CANH BAO] Chua tim thay ffmpeg trong PATH. Cai nhanh bang: winget install Gyan.FFmpeg
)

echo [1/3] Dong bo thu vien Python...
uv sync
if errorlevel 1 (
  pause
  exit /b 1
)

if not exist "frontend\dist\index.html" (
  echo [2/3] Build giao dien web...
  pushd frontend
  call npm install
  call npm run build
  popd
)

echo [3/3] Khoi dong Douyin Thai Subtitle Studio tai http://127.0.0.1:8000
start "" http://127.0.0.1:8000
uv run uvicorn backend.api.app:app --host 127.0.0.1 --port 8000 --reload --reload-dir backend
pause
