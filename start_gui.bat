@echo off
setlocal

set "APP_DIR=%~dp0"
set "VENV_PYTHON=%APP_DIR%.venv\Scripts\python.exe"

if not exist "%APP_DIR%cnblog_tool\gui.py" (
    echo [ERROR] Cannot find cnblog_tool\gui.py
    echo Script directory: %APP_DIR%
    pause
    exit /b 1
)

if exist "%VENV_PYTHON%" (
    "%VENV_PYTHON%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
    if errorlevel 1 (
        echo [INFO] Virtual environment Python is older than 3.10. Recreating it now...
        call "%APP_DIR%setup_venv.bat" --no-pause
        if errorlevel 1 (
            if not "%~1"=="--check" pause
            exit /b 1
        )
    )
    set "PYTHON_CMD=%VENV_PYTHON%"
) else (
    echo [INFO] Virtual environment not found. Creating it now...
    call "%APP_DIR%setup_venv.bat" --no-pause
    if errorlevel 1 (
        if not "%~1"=="--check" pause
        exit /b 1
    )
    set "PYTHON_CMD=%VENV_PYTHON%"
)

cd /d "%APP_DIR%"

%PYTHON_CMD% -c "import cnblog_tool.gui as g; print(f'GUI runtime ready: PyQt{g.QT_MAJOR}')" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] PyQt is not available.
    echo Please run:
    echo   cd /d "%APP_DIR%"
    echo   setup_venv.bat
    if not "%~1"=="--check" pause
    exit /b 1
)

if "%~1"=="--check" (
    %PYTHON_CMD% -c "import cnblog_tool.gui as g; print(f'GUI runtime ready: PyQt{g.QT_MAJOR}')"
    exit /b %errorlevel%
)

echo Starting cnblog-tool GUI...
%PYTHON_CMD% -m cnblog_tool.gui

if errorlevel 1 (
    echo.
    echo [ERROR] GUI exited with code %errorlevel%.
    pause
)
