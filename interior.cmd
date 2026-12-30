@echo off
setlocal
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "INTERIOR_STUDIO_ROOT=%ROOT%"
set "MI_DEFAULT_VARIANT=scalar_rgb"
if exist "%ROOT%\.venv\Scripts\python.exe" (
    "%ROOT%\.venv\Scripts\python.exe" "%ROOT%\tools\interior.py" %*
) else (
    python "%ROOT%\tools\interior.py" %*
)
exit /b %ERRORLEVEL%
