@echo off
setlocal
cd /d "%~dp0" || exit /b 1
where.exe py.exe >nul 2>nul
if errorlevel 1 goto use_python
py.exe -3 -B server.py --open
goto done
:use_python
python.exe -B server.py --open
:done
set "rc=%errorlevel%"
if not "%rc%"=="0" (
  echo Check the README and your 64-bit Python 3.10+ installation.
  if "%~1"=="" pause
)
exit /b %rc%
