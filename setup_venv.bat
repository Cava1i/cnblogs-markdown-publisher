@echo off
setlocal

set "APP_DIR=%~dp0"
set "VENV_DIR=%APP_DIR%.venv"
set "VENV_PYTHON=%VENV_DIR%\Scripts\python.exe"
set "NO_PAUSE="
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"

cd /d "%APP_DIR%"

call :select_python
if not defined BASE_PYTHON (
    echo [ERROR] Cannot find Python 3.10 or newer.
    echo Please install Python 3.10+ or make it available through the Python launcher.
    goto fail
)

for /f "usebackq delims=" %%V in (`%BASE_PYTHON% -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')"`) do set "BASE_PYTHON_VERSION=%%V"
echo Using base Python: %BASE_PYTHON_VERSION%

if exist "%VENV_PYTHON%" (
    "%VENV_PYTHON%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
    if errorlevel 1 (
        echo [INFO] Existing virtual environment uses Python older than 3.10 or is broken. Recreating it...
        rmdir /s /q "%VENV_DIR%" >nul 2>&1
        if exist "%VENV_DIR%" (
            set "CNBLOG_VENV_DIR=%VENV_DIR%"
            powershell -NoProfile -ExecutionPolicy Bypass -Command "Remove-Item -LiteralPath $env:CNBLOG_VENV_DIR -Recurse -Force"
        )
        if exist "%VENV_DIR%" (
            echo [ERROR] Failed to remove old virtual environment.
            goto fail
        )
    )
)

if not exist "%VENV_PYTHON%" (
    echo Creating virtual environment: %VENV_DIR%
    %BASE_PYTHON% -m venv "%VENV_DIR%"
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        goto fail
    )
)

"%VENV_PYTHON%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Virtual environment must use Python 3.10 or newer.
    goto fail
)

echo Upgrading pip...
"%VENV_PYTHON%" -m pip install --upgrade pip
if errorlevel 1 (
    echo [ERROR] Failed to upgrade pip.
    goto fail
)

echo Installing cnblog-tool GUI dependencies...
"%VENV_PYTHON%" -m pip install -e ".[gui]"
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies.
    goto fail
)

echo.
echo Virtual environment is ready.
"%VENV_PYTHON%" -c "import cnblog_tool.gui as g; print(f'GUI runtime ready: PyQt{g.QT_MAJOR}')"
if errorlevel 1 (
    echo [ERROR] GUI dependency check failed.
    goto fail
)

if not defined NO_PAUSE pause
exit /b 0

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

:fail
if not defined NO_PAUSE pause
exit /b 1
