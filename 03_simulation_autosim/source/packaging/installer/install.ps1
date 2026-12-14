# AutoSim installer body (called by install.cmd from the extracted SFX payload).
# ASCII only: Windows PowerShell 5.1 reads BOM-less UTF-8 as ANSI.
$ErrorActionPreference = 'Stop'
$version = '__VERSION__'

$src = Join-Path $PSScriptRoot 'AutoSim'
$srcExe = Join-Path $src 'AutoSim.exe'
if (-not (Test-Path -LiteralPath $srcExe)) {
    throw "installer payload is incomplete: $srcExe not found"
}

$target = $env:AUTOSIM_INSTALL_DIR
if ([string]::IsNullOrWhiteSpace($target)) {
    if ($env:LOCALAPPDATA) {
        $target = Join-Path $env:LOCALAPPDATA 'Programs\AutoSim'
    } else {
        $target = Join-Path $env:USERPROFILE 'AutoSim'
    }
}
$target = [IO.Path]::GetFullPath($target).TrimEnd('\')

Write-Host ""
Write-Host "AutoSim $version"
Write-Host "Install location: $target"
Write-Host ""

# Stop a running copy so the files can be replaced (upgrade path).
Get-Process -Name AutoSim -ErrorAction SilentlyContinue |
    Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 400

if (Test-Path -LiteralPath $target) {
    Write-Host "Removing previous installation..."
    Remove-Item -LiteralPath $target -Recurse -Force
}
New-Item -ItemType Directory -Path $target -Force | Out-Null
Copy-Item -Path (Join-Path $src '*') -Destination $target -Recurse -Force

# Uninstaller + install notes live next to the app so "Apps & features" can call them.
foreach ($name in @('uninstall.cmd', 'uninstall.ps1', 'README-install.txt')) {
    $file = Join-Path $PSScriptRoot $name
    if (Test-Path -LiteralPath $file) {
        Copy-Item -LiteralPath $file -Destination $target -Force
    }
}

$exe = Join-Path $target 'AutoSim.exe'
if (-not (Test-Path -LiteralPath $exe)) {
    throw "copy failed: $exe not found"
}

if (-not $env:AUTOSIM_NO_SHORTCUTS) {
    $ws = New-Object -ComObject WScript.Shell
    $programs = [Environment]::GetFolderPath('Programs')
    if ($programs) {
        $lnk = $ws.CreateShortcut((Join-Path $programs 'AutoSim.lnk'))
        $lnk.TargetPath = $exe
        $lnk.WorkingDirectory = $target
        $lnk.IconLocation = "$exe,0"
        $lnk.Description = 'AutoSim pipeline'
        $lnk.Save()
    }
    $desktop = [Environment]::GetFolderPath('Desktop')
    if ($desktop) {
        $lnk = $ws.CreateShortcut((Join-Path $desktop 'AutoSim.lnk'))
        $lnk.TargetPath = $exe
        $lnk.WorkingDirectory = $target
        $lnk.IconLocation = "$exe,0"
        $lnk.Description = 'AutoSim pipeline'
        $lnk.Save()
    }

    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\AutoSim'
    New-Item -Path $key -Force | Out-Null
    $uninst = Join-Path $target 'uninstall.cmd'
    Set-ItemProperty -Path $key -Name DisplayName -Value 'AutoSim'
    Set-ItemProperty -Path $key -Name DisplayVersion -Value $version
    Set-ItemProperty -Path $key -Name Publisher -Value 'AutoSim'
    Set-ItemProperty -Path $key -Name InstallLocation -Value $target
    Set-ItemProperty -Path $key -Name DisplayIcon -Value $exe
    Set-ItemProperty -Path $key -Name UninstallString -Value ('cmd /c ""' + $uninst + '""')
    Set-ItemProperty -Path $key -Name NoModify -Value 1 -Type DWord
    Set-ItemProperty -Path $key -Name NoRepair -Value 1 -Type DWord
    $size = Get-ChildItem -LiteralPath $target -Recurse -File |
        Measure-Object -Property Length -Sum
    if ($size.Sum) {
        Set-ItemProperty -Path $key -Name EstimatedSize -Value ([int]($size.Sum / 1KB)) -Type DWord
    }
}

Write-Host "Installation complete."
if (-not $env:AUTOSIM_NO_LAUNCH) {
    Write-Host "Starting AutoSim..."
    Start-Process -FilePath $exe -WorkingDirectory $target
}
Write-Host ""
