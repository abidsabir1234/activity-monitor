@echo off
REM Builds agent\dist\ActivityMonitorAgent.exe (single file, no Python needed on employee PCs).
REM The dashboard offers it for download under Settings once it exists.
setlocal
cd /d "%~dp0"
if not exist ".buildenv" (
  python -m venv .buildenv || exit /b 1
)
call .buildenv\Scripts\activate.bat
python -m pip install -q -r requirements.txt pyinstaller || exit /b 1
REM "python -m PyInstaller" instead of pyinstaller.exe: some Device Guard policies block the launcher.
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name ActivityMonitorAgent ^
  --hidden-import pystray._win32 ^
  --distpath dist --workpath build --specpath build ^
  agent.py || exit /b 1
echo.
echo Built: %~dp0dist\ActivityMonitorAgent.exe
