@echo off
setlocal EnableExtensions

set "APP_DIR=%~dp0"
set "VENV_DIR=%APP_DIR%.venv"
set "VENV_PYTHON=%APP_DIR%.venv\Scripts\python.exe"
set "NO_PAUSE="

:parse_args
if "%~1"=="" goto args_done
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"
shift
goto parse_args
:args_done

cd /d "%APP_DIR%"

echo ============================================================
echo  cnblogs-markdown-publisher Electron launcher
echo ============================================================
echo.

if not exist "%APP_DIR%package.json" (
    echo [ERROR] package.json not found.
    echo [ERROR] Script directory: %APP_DIR%
    goto fail
)

call :select_python
if not defined BASE_PYTHON (
    echo [ERROR] Python 3.10+ was not found.
    echo [ERROR] Please install Python 3.10+ first, then run this script again.
    goto fail
)

where npm.cmd >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Node.js / npm was not found.
    echo [ERROR] Please install Node.js 20+ first, then run this script again.
    goto fail
)

if not exist "%VENV_PYTHON%" (
    echo [INFO] Python virtual environment not found. Creating it now...
    %BASE_PYTHON% -m venv "%VENV_DIR%"
    if errorlevel 1 goto fail
) else (
    "%VENV_PYTHON%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
    if errorlevel 1 (
        echo [INFO] Existing virtual environment is broken or too old. Rebuilding it now...
        rmdir /s /q "%VENV_DIR%" >nul 2>&1
        if exist "%VENV_DIR%" (
            echo [ERROR] Failed to remove old virtual environment: %VENV_DIR%
            goto fail
        )
        %BASE_PYTHON% -m venv "%VENV_DIR%"
        if errorlevel 1 goto fail
    )
)

"%VENV_PYTHON%" -c "import cnblog_tool.electron_bridge" >nul 2>&1
if errorlevel 1 (
    echo [INFO] Installing Python bridge dependencies...
    "%VENV_PYTHON%" -m pip install --upgrade pip
    if errorlevel 1 goto fail
    "%VENV_PYTHON%" -m pip install -e .
    if errorlevel 1 goto fail
)

if not exist "%APP_DIR%node_modules\" (
    echo [INFO] Node dependencies not found. Running npm install...
    call npm.cmd install
    if errorlevel 1 goto fail
)

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONNOUSERSITE=1"
set "CNBLOGS_PYTHON=%VENV_PYTHON%"
if not defined ELECTRON_RENDERER_PORT set "ELECTRON_RENDERER_PORT=5174"

echo [INFO] Starting Electron workspace...
echo [INFO] Renderer: auto, preferred http://127.0.0.1:%ELECTRON_RENDERER_PORT%
echo [INFO] Python:   %CNBLOGS_PYTHON%
echo.
echo Close the Electron window or press Ctrl+C here to stop the app.
echo.

call npm.cmd run dev
if errorlevel 1 goto fail

exit /b 0

:fail
echo.
echo [ERROR] Startup failed.
if not defined NO_PAUSE pause
exit /b 1

:select_python
call :check_python "py -3.12"
call :check_python "py -3.11"
call :check_python "py -3.10"
call :check_python "py -3"
call :check_python "python"
exit /b 0

:check_python
if defined BASE_PYTHON exit /b 0
%~1 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 set "BASE_PYTHON=%~1"
exit /b 0
