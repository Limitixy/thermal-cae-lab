# AutoSim uninstaller body (copied to %TEMP% and run by uninstall.cmd).
param(
    [string]$Target = ''
)
$ErrorActionPreference = 'SilentlyContinue'

if ([string]::IsNullOrWhiteSpace($Target)) {
    $Target = Split-Path -Parent $PSCommandPath
}
$Target = ([IO.Path]::GetFullPath($Target)).TrimEnd('\')

Get-Process -Name AutoSim | Stop-Process -Force
Start-Sleep -Milliseconds 500

foreach ($lnk in @(
        (Join-Path ([Environment]::GetFolderPath('Programs')) 'AutoSim.lnk'),
        (Join-Path ([Environment]::GetFolderPath('Desktop')) 'AutoSim.lnk'))) {
    if (Test-Path -LiteralPath $lnk) { Remove-Item -LiteralPath $lnk -Force }
}
Remove-Item -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\AutoSim' -Recurse -Force

for ($i = 0; $i -lt 10; $i++) {
    Remove-Item -LiteralPath $Target -Recurse -Force
    if (-not (Test-Path -LiteralPath $Target)) { break }
    Start-Sleep -Milliseconds 500
}
if (Test-Path -LiteralPath $Target) {
    # Last resort: cmd's rmdir handles some locked/readonly leftovers better.
    & cmd /c "rd /s /q `"$Target`"" 2>$null
    Start-Sleep -Milliseconds 500
}
if (Test-Path -LiteralPath $Target) {
    Write-Host "Warning: some files in $Target could not be removed (close AutoSim and delete the folder manually)."
}

$cfg = Join-Path $env:APPDATA 'AutoSim'
if (Test-Path -LiteralPath $cfg) {
    $ans = Read-Host 'Delete AutoSim settings (AI key, API token) in %APPDATA%\AutoSim? [y/N]'
    if ($ans -match '^(y|yes)$') {
        Remove-Item -LiteralPath $cfg -Recurse -Force
    }
}

Remove-Item -LiteralPath $PSCommandPath -Force
Write-Host "AutoSim removed."
Start-Sleep -Milliseconds 800
