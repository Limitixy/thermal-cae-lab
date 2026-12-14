# Build the AutoSim Windows package: dist\AutoSim\AutoSim.exe
# For the full installer (setup.exe + portable zip) run packaging\build_installer.ps1.
# Usage (from anywhere):
#   powershell -ExecutionPolicy Bypass -File packaging\build_exe.ps1
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$spec = Join-Path $PSScriptRoot 'AutoSim.spec'

# Prefer the bundled DSH runtime, fall back to PATH.
$py = Join-Path $env:USERPROFILE '.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
if (-not (Test-Path -LiteralPath $py)) { $py = 'python' }
Write-Host "python: $py"
& $py -c "import sys; print(sys.version)"

# PyInstaller ships with the bundled runtime; only fetch it when missing.
& $py -c "import PyInstaller, sys; print('PyInstaller', PyInstaller.__version__)" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host 'PyInstaller missing, installing...'
    & $py -m pip install --upgrade pyinstaller
    if ($LASTEXITCODE -ne 0) { throw 'pip install pyinstaller failed (offline? install it first).' }
}

Push-Location $root
try {
    if (Test-Path -LiteralPath 'build') { Remove-Item -LiteralPath 'build' -Recurse -Force }
    if (Test-Path -LiteralPath 'dist') { Remove-Item -LiteralPath 'dist' -Recurse -Force }
    & $py -m PyInstaller $spec --noconfirm --clean --distpath 'dist' --workpath 'build'
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
} finally {
    Pop-Location
}

$exe = Join-Path $root 'dist\AutoSim\AutoSim.exe'
if (-not (Test-Path -LiteralPath $exe)) { throw "expected $exe was not produced." }
Write-Host ''
Write-Host "OK: $exe"
Write-Host 'Next: powershell -ExecutionPolicy Bypass -File packaging\build_installer.ps1'
