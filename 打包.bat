@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_windows.ps1" %*
set "build_exit=%ERRORLEVEL%"
if "%build_exit%"=="0" (
    echo Build completed. Check the dist folder.
) else (
    echo Build failed with exit code %build_exit%.
)
if "%~1"=="" pause
exit /b %build_exit%
