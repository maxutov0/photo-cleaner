@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "UV_VERSION=0.14.0"
set "UV_SHA256=4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f"
set "TOOLS=%~dp0.tools"
set "UV=%TOOLS%\uv-%UV_VERSION%\uv.exe"
set "UV_CACHE_DIR=%TOOLS%\cache"
set "UV_PYTHON_INSTALL_DIR=%TOOLS%\python"
set "UV_PYTHON_PREFERENCE=only-managed"

set "ARCH=%PROCESSOR_ARCHITECTURE%"
if defined PROCESSOR_ARCHITEW6432 set "ARCH=%PROCESSOR_ARCHITEW6432%"
if /i not "%ARCH%"=="AMD64" (
  echo This tool needs 64-bit Windows on an Intel or AMD processor. Found: %ARCH%
  goto :fail
)
for /f "tokens=2 delims=[]" %%v in ('ver') do for /f "tokens=2 delims=. " %%m in ("%%v") do set "WINMAJOR=%%m"
if %WINMAJOR% LSS 10 (
  echo This tool needs Windows 10 or 11.
  goto :fail
)

if not exist "%UV%" (
  echo Downloading uv %UV_VERSION%...
  powershell -NoProfile -ExecutionPolicy Bypass -File "tools\get-uv.ps1" "%UV_VERSION%" "%UV_SHA256%" "%TOOLS%\uv-%UV_VERSION%"
  if errorlevel 1 goto :fail
)

echo Preparing. The first start downloads about 300 MB.
"%UV%" sync --frozen --quiet
if errorlevel 1 goto :fail
"%UV%" run --frozen --no-sync python -m photo_cleaner %*
if errorlevel 1 goto :fail
exit /b 0

:fail
echo.
echo Failed. Copy the text above and send it to Claude.
if not defined CI pause
exit /b 1
