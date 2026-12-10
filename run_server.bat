@echo off
title Activity Monitor Server
REM Starts the monitoring server + dashboard on port 8000.
REM Uses HTTPS automatically if backend\certs\cert.pem and key.pem exist (see backend\make_cert.bat).
REM Note: always "python -m ..." - some Device Guard policies block launchers like uvicorn.exe / pip.exe.
cd /d "%~dp0backend"

if not exist ".venv\Scripts\python.exe" (
  echo First start: installing, please wait...
  python -m venv .venv
  if errorlevel 1 goto :failed
  REM Pure-Python SQLAlchemy: some Windows Application Control policies block its compiled DLLs.
  set DISABLE_SQLALCHEMY_CEXT=1
  ".venv\Scripts\python.exe" -m pip install --no-binary sqlalchemy -r requirements.txt
  if errorlevel 1 goto :failed
)

set "PY=.venv\Scripts\python.exe"
REM --host 0.0.0.0 lets employee PCs on the network reach the server.
if exist "certs\cert.pem" if exist "certs\key.pem" (
  echo Starting with HTTPS:  https://localhost:8000   ^(keep this window open^)
  "%PY%" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --ssl-certfile certs\cert.pem --ssl-keyfile certs\key.pem
  goto :stopped
)
echo Starting:  http://localhost:8000   (keep this window open)
"%PY%" -m uvicorn app.main:app --host 0.0.0.0 --port 8000

:stopped
echo.
echo The server has stopped. If you did not close it yourself, read the message above.
pause
exit /b

:failed
echo.
echo Setup failed - read the message above.
pause
