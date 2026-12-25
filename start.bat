@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHON=python"
if exist ".venv\Scripts\python.exe" set "PYTHON=%CD%\.venv\Scripts\python.exe"
"%PYTHON%" --version || goto failed
if /i "%~1"=="--legacy-ui" goto launch
if not "%~1"=="" if /i not "%~1"=="--dev" goto usage
if not exist "frontend\node_modules\vite\bin\vite.js" goto missing
node --version || goto failed
"%PYTHON%" app.py --dev --start-vite
goto result

:launch
"%PYTHON%" app.py %*
:result
if errorlevel 1 goto failed
exit /b 0

:missing
echo Run npm install --prefix frontend first.
goto failed
:usage
echo Usage: start.bat [--dev ^| --legacy-ui]
:failed
echo Startup failed. Check the messages above.
pause
exit /b 1
