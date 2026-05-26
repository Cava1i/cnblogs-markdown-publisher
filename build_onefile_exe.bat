@echo off
setlocal EnableExtensions

set "APP_DIR=%~dp0"
set "VENV_DIR=%APP_DIR%.venv"
set "VENV_PYTHON=%VENV_DIR%\Scripts\python.exe"
set "APP_NAME=cnblog-tool-gui"
set "BUILD_DIR=%APP_DIR%build"
set "DIST_DIR=%APP_DIR%dist"
set "ENTRY_FILE=%BUILD_DIR%\cnblog_gui_entry.py"
set "NO_PAUSE="

if /I "%~1"=="--no-pause" set "NO_PAUSE=1"

if not exist "%APP_DIR%cnblog_tool\gui.py" (
    echo [ERROR] Cannot find cnblog_tool\gui.py
    echo Script directory: %APP_DIR%
    if not defined NO_PAUSE pause
    exit /b 1
)

if exist "%VENV_PYTHON%" (
    "%VENV_PYTHON%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
    if errorlevel 1 (
        echo [INFO] Virtual environment Python is older than 3.10. Recreating it now...
        call "%APP_DIR%setup_venv.bat" --no-pause
        if errorlevel 1 (
            echo [ERROR] Failed to prepare virtual environment.
            if not defined NO_PAUSE pause
            exit /b 1
        )
    )
) else (
    echo [INFO] Virtual environment not found. Creating it now...
    call "%APP_DIR%setup_venv.bat" --no-pause
    if errorlevel 1 (
        echo [ERROR] Failed to prepare virtual environment.
        if not defined NO_PAUSE pause
        exit /b 1
    )
)

cd /d "%APP_DIR%"
set "PROJECT_ROOT=%CD%"

echo [INFO] Installing build dependencies...
"%VENV_PYTHON%" -m pip install --upgrade pip
if errorlevel 1 (
    echo [ERROR] Failed to upgrade pip.
    if not defined NO_PAUSE pause
    exit /b 1
)

"%VENV_PYTHON%" -m pip install -e ".[gui]" pyinstaller
if errorlevel 1 (
    echo [ERROR] Failed to install PyInstaller or GUI dependencies.
    if not defined NO_PAUSE pause
    exit /b 1
)

"%VENV_PYTHON%" -c "import cnblog_tool.gui as g; import PyInstaller; print(f'Build runtime ready: PyQt{g.QT_MAJOR}, PyInstaller {PyInstaller.__version__}')"
if errorlevel 1 (
    echo [ERROR] GUI build runtime is not available.
    if not defined NO_PAUSE pause
    exit /b 1
)

if not exist "%BUILD_DIR%" mkdir "%BUILD_DIR%"
> "%ENTRY_FILE%" echo from cnblog_tool.gui import main
>> "%ENTRY_FILE%" echo raise SystemExit(main())

tasklist /FI "IMAGENAME eq %APP_NAME%.exe" /NH | find /I "%APP_NAME%.exe" >nul
if not errorlevel 1 (
    echo [ERROR] %APP_NAME%.exe is running. Please close it before rebuilding.
    if not defined NO_PAUSE pause
    exit /b 1
)

echo.
echo [INFO] Building one-file EXE...
"%VENV_PYTHON%" -m PyInstaller --noconfirm --clean --onefile --windowed --name "%APP_NAME%" --distpath "%DIST_DIR%" --workpath "%BUILD_DIR%\pyinstaller" --specpath "%BUILD_DIR%" --paths "%PROJECT_ROOT%" --hidden-import PyQt5.sip --exclude-module PyQt6 --exclude-module PySide6 --exclude-module PySide2 "%ENTRY_FILE%"

if errorlevel 1 (
    echo.
    echo [ERROR] Build failed.
    if not defined NO_PAUSE pause
    exit /b 1
)

echo.
echo [OK] Build finished:
echo   %DIST_DIR%\%APP_NAME%.exe
echo.
echo Note: config.json is not bundled into the EXE.
echo The app stores configuration in %%APPDATA%%\cnblogs-markdown-publisher\.
if not defined NO_PAUSE pause
