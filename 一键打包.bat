@echo off
setlocal EnableExtensions

set "APP_DIR=%~dp0"
set "VENV_DIR=%APP_DIR%.venv"
set "VENV_PYTHON=%VENV_DIR%\Scripts\python.exe"
set "NO_PAUSE="
set "SKIP_TESTS="
set "NO_ZIP="

:parse_args
if "%~1"=="" goto args_done
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"
if /I "%~1"=="--skip-tests" set "SKIP_TESTS=1"
if /I "%~1"=="--no-zip" set "NO_ZIP=1"
shift
goto parse_args
:args_done

cd /d "%APP_DIR%"

echo ============================================================
echo  cnblogs-markdown-publisher one-click package
echo ============================================================
echo.

if not exist "%APP_DIR%package.json" (
    echo [ERROR] package.json not found.
    echo [ERROR] Script directory: %APP_DIR%
    goto fail
)

if not exist "%APP_DIR%pyproject.toml" (
    echo [ERROR] pyproject.toml not found.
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

where powershell.exe >nul 2>&1
if errorlevel 1 (
    echo [ERROR] PowerShell was not found.
    goto fail
)

if not exist "%VENV_PYTHON%" (
    echo [INFO] Creating Python virtual environment...
    %BASE_PYTHON% -m venv "%VENV_DIR%"
    if errorlevel 1 goto fail
) else (
    "%VENV_PYTHON%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
    if errorlevel 1 (
        echo [INFO] Existing virtual environment is broken or too old. Rebuilding it...
        rmdir /s /q "%VENV_DIR%" >nul 2>&1
        if exist "%VENV_DIR%" (
            echo [ERROR] Failed to remove old virtual environment: %VENV_DIR%
            goto fail
        )
        %BASE_PYTHON% -m venv "%VENV_DIR%"
        if errorlevel 1 goto fail
    )
)

echo [INFO] Installing Python dependencies...
"%VENV_PYTHON%" -m pip install --upgrade pip
if errorlevel 1 goto fail
if defined SKIP_TESTS (
    "%VENV_PYTHON%" -m pip install -e .
    if errorlevel 1 goto fail
) else (
    "%VENV_PYTHON%" -m pip install -e ".[dev]"
    if errorlevel 1 goto fail
)

if not exist "%APP_DIR%node_modules\" (
    echo [INFO] Installing Node dependencies...
    if exist "%APP_DIR%package-lock.json" (
        call npm.cmd ci
    ) else (
        call npm.cmd install
    )
    if errorlevel 1 goto fail
)

if not defined SKIP_TESTS (
    echo [INFO] Running Python tests...
    "%VENV_PYTHON%" -m pytest
    if errorlevel 1 goto fail

    echo [INFO] Running TypeScript typecheck...
    call npm.cmd run typecheck
    if errorlevel 1 goto fail
) else (
    echo [INFO] Skipping tests and typecheck.
)

echo [INFO] Building Electron and renderer assets...
call npm.cmd run build
if errorlevel 1 goto fail

set "PACKAGE_ARGS="
if defined NO_ZIP set "PACKAGE_ARGS=-NoZip"

echo [INFO] Creating release package...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%APP_DIR%scripts\package-release.ps1" %PACKAGE_ARGS%
if errorlevel 1 goto fail

echo.
echo [OK] Package created under: %APP_DIR%release
if not defined NO_PAUSE pause
exit /b 0

:fail
echo.
echo [ERROR] Package failed.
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
