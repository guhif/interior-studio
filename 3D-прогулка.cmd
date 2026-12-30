@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "INTERIOR_STUDIO_ROOT=%ROOT%"
if exist "%ROOT%\.venv\Scripts\python.exe" (
    "%ROOT%\.venv\Scripts\python.exe" "%ROOT%\tools\interior.py" view %*
) else (
    python "%ROOT%\tools\interior.py" view %*
)
if %ERRORLEVEL% NEQ 0 pause
exit /b %ERRORLEVEL%
