param(
    [switch]$NoZip
)

$ErrorActionPreference = "Stop"

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PackageJsonPath = Join-Path $ProjectRoot "package.json"
$PackageJson = Get-Content -LiteralPath $PackageJsonPath -Raw -Encoding UTF8 | ConvertFrom-Json
$Version = if ($PackageJson.version) { [string]$PackageJson.version } else { "0.0.0" }
$PackageName = "cnblogs-markdown-publisher-$Version-windows-portable"
$ReleaseRoot = Join-Path $ProjectRoot "release"
$PackageDir = Join-Path $ReleaseRoot $PackageName
$ZipPath = Join-Path $ReleaseRoot "$PackageName.zip"

New-Item -ItemType Directory -Force -Path $ReleaseRoot | Out-Null
$ResolvedReleaseRoot = (Resolve-Path -LiteralPath $ReleaseRoot).Path

if (Test-Path -LiteralPath $PackageDir) {
    $ResolvedPackageDir = (Resolve-Path -LiteralPath $PackageDir).Path
    if (-not $ResolvedPackageDir.StartsWith($ResolvedReleaseRoot, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to remove a package directory outside release root: $ResolvedPackageDir"
    }
    Remove-Item -LiteralPath $PackageDir -Recurse -Force
}

New-Item -ItemType Directory -Force -Path $PackageDir | Out-Null

$RequiredDirectories = @(
    "cnblog_tool",
    "dist-electron",
    "dist-renderer",
    "docs"
)

foreach ($Directory in $RequiredDirectories) {
    $Source = Join-Path $ProjectRoot $Directory
    if (-not (Test-Path -LiteralPath $Source)) {
        throw "Required directory missing: $Source"
    }
    Copy-Item -LiteralPath $Source -Destination (Join-Path $PackageDir $Directory) -Recurse -Force
}

$Files = @(
    "package.json",
    "package-lock.json",
    "pyproject.toml",
    "README.md",
    "config.example.json",
    "index.html",
    "tsconfig.json",
    "tsconfig.electron.json",
    "vite.config.ts"
)

foreach ($File in $Files) {
    $Source = Join-Path $ProjectRoot $File
    if (Test-Path -LiteralPath $Source) {
        Copy-Item -LiteralPath $Source -Destination (Join-Path $PackageDir $File) -Force
    }
}

Get-ChildItem -LiteralPath $PackageDir -Recurse -Force -Directory |
    Where-Object { $_.Name -in @("__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".pyright") } |
    Remove-Item -Recurse -Force

Get-ChildItem -LiteralPath $PackageDir -Recurse -Force -File |
    Where-Object { $_.Extension -in @(".pyc", ".pyo", ".log", ".tmp") } |
    Remove-Item -Force

$Launcher = @'
@echo off
setlocal EnableExtensions

set "APP_DIR=%~dp0"
set "VENV_DIR=%APP_DIR%.venv"
set "VENV_PYTHON=%VENV_DIR%\Scripts\python.exe"

cd /d "%APP_DIR%"

echo ============================================================
echo  cnblogs-markdown-publisher packaged launcher
echo ============================================================
echo.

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
    echo [INFO] Creating Python virtual environment...
    %BASE_PYTHON% -m venv "%VENV_DIR%"
    if errorlevel 1 goto fail
)

"%VENV_PYTHON%" -c "from PIL import Image; import cnblog_tool.electron_bridge" >nul 2>&1
if errorlevel 1 (
    echo [INFO] Installing Python dependencies...
    "%VENV_PYTHON%" -m pip install --upgrade pip
    if errorlevel 1 goto fail
    "%VENV_PYTHON%" -m pip install -e .
    if errorlevel 1 goto fail
)

if not exist "%APP_DIR%node_modules\electron\" (
    echo [INFO] Installing Node runtime dependencies...
    call npm.cmd install --include=dev --no-audit --no-fund
    if errorlevel 1 goto fail
)

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONNOUSERSITE=1"
set "CNBLOGS_PYTHON=%VENV_PYTHON%"
set "ELECTRON_RENDERER_MODE=built"

echo [INFO] Starting packaged app...
call npm.cmd run start
if errorlevel 1 goto fail
exit /b 0

:fail
echo.
echo [ERROR] Startup failed.
pause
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
'@

Set-Content -LiteralPath (Join-Path $PackageDir "start-packaged.bat") -Value $Launcher -Encoding ASCII

$BuildInfo = @(
    "name=$PackageName",
    "version=$Version",
    "builtAt=$((Get-Date).ToString('yyyy-MM-dd HH:mm:ss zzz'))",
    "nodePackage=$($PackageJson.name)",
    "start=start-packaged.bat"
)
Set-Content -LiteralPath (Join-Path $PackageDir "build-info.txt") -Value $BuildInfo -Encoding UTF8

if (-not $NoZip) {
    if (Test-Path -LiteralPath $ZipPath) {
        Remove-Item -LiteralPath $ZipPath -Force
    }
    Compress-Archive -Path (Join-Path $PackageDir "*") -DestinationPath $ZipPath -Force
}

Write-Host "[OK] Package directory: $PackageDir"
if (-not $NoZip) {
    Write-Host "[OK] Zip archive: $ZipPath"
}
