@echo off
rem 一键打包脚本：PyInstaller (--onedir) + 便携 ZIP + 可选 Inno Setup 安装器
setlocal
cd /d "%~dp0"
set APP_VER=3.2.0

echo [1/4] Installing build dependencies...
python -m pip install -r requirements-build.txt -q || goto :fail

echo [2/4] Building --onedir bundle with PyInstaller...
pyinstaller --clean --noconfirm Airseam.spec || goto :fail

echo [3/4] Creating portable zip archive...
powershell -NoProfile -Command "Compress-Archive -Path 'dist\Airseam' -DestinationPath 'dist\Airseam-v%APP_VER%-win64-portable.zip' -Force" || goto :fail

echo [4/4] Building Windows installer (if Inno Setup 6 installed)...
set ISCC_EXE=
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC_EXE=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC_EXE=%ProgramFiles%\Inno Setup 6\ISCC.exe"
for %%I in (iscc.exe) do if not "%%~$PATH:I"=="" set "ISCC_EXE=%%~$PATH:I"

if defined ISCC_EXE (
  "%ISCC_EXE%" /DMyAppVersion=%APP_VER% installer\Airseam.iss || goto :fail
  echo Installer OK: %~dp0dist\Airseam-v%APP_VER%-win64-setup.exe
) else (
  echo Inno Setup 6 not found, skipped .exe installer step.
)

echo.
echo Build OK: %~dp0dist\Airseam\Airseam.exe
exit /b 0

:fail
echo.
echo BUILD FAILED.
exit /b 1
