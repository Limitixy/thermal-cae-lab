# Build the distributable installer and portable zip:
#   dist\AutoSim-Setup-<version>.exe        (single-file installer, per-user, no admin)
#   dist\AutoSim-<version>-portable.zip     (green build, unzip anywhere)
#
# The installer is a small C# boot program (packaging/installer/boot.cs) compiled
# with the .NET Framework 4.x csc.exe.  It embeds the staged payload as a zip
# resource, shows a progress window, extracts the payload, runs install.ps1 and
# removes the temp folder again.  compile with /win32manifest:asinvoker.manifest
# so a file named *Setup*.exe never trips Windows' UAC "installer detection".
#
# PyInstaller must be installed for the bundled DSH Python
# (packaging/build_exe.ps1 checks this).
#
# Usage (from the repository root or anywhere):
#   powershell -ExecutionPolicy Bypass -File packaging\build_installer.ps1 -Version 1.0.0
param(
    [string]$Version = '1.0.0',
    [switch]$SkipExeBuild
)
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$dist = Join-Path $root 'dist\AutoSim'
$work = Join-Path $root 'build\installer'
$stage = Join-Path $work 'stage'
$inst = Join-Path $PSScriptRoot 'installer'

# ---------------------------------------------------------------- EXE
if (-not $SkipExeBuild) {
    & (Join-Path $PSScriptRoot 'build_exe.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'build_exe.ps1 failed' }
}
if (-not (Test-Path -LiteralPath (Join-Path $dist 'AutoSim.exe'))) {
    throw "missing $dist\AutoSim.exe (run build_exe.ps1 first)"
}

# ---------------------------------------------------------------- stage
if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force }
New-Item -ItemType Directory -Path (Join-Path $stage 'AutoSim') -Force | Out-Null
Copy-Item -Path (Join-Path $dist '*') -Destination (Join-Path $stage 'AutoSim') -Recurse -Force

$utf8 = New-Object System.Text.UTF8Encoding($false)
Copy-Item -LiteralPath (Join-Path $inst 'install.cmd') -Destination $stage -Force
Copy-Item -LiteralPath (Join-Path $inst 'uninstall.cmd') -Destination $stage -Force

$text = [IO.File]::ReadAllText((Join-Path $inst 'install.ps1'), [Text.Encoding]::UTF8).Replace('__VERSION__', $Version)
[IO.File]::WriteAllBytes((Join-Path $stage 'install.ps1'), $utf8.GetBytes($text))

$text = [IO.File]::ReadAllText((Join-Path $inst 'uninstall.ps1'), [Text.Encoding]::UTF8)
[IO.File]::WriteAllBytes((Join-Path $stage 'uninstall.ps1'), $utf8.GetBytes($text))

$text = [IO.File]::ReadAllText((Join-Path $inst 'README-install.txt'), [Text.Encoding]::UTF8).Replace('__VERSION__', $Version)
[IO.File]::WriteAllBytes((Join-Path $stage 'README-install.txt'), $utf8.GetBytes($text))

# ---------------------------------------------------------------- payload
$payload = Join-Path $work 'payload.zip'
Compress-Archive -Path (Join-Path $stage '*') -DestinationPath $payload -CompressionLevel Optimal
if (-not (Test-Path -LiteralPath $payload)) { throw 'Compress-Archive failed to create the payload.' }

# ---------------------------------------------------------------- setup.exe
$fw = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
if (-not (Test-Path -LiteralPath $fw)) { $fw = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319' }
$csc = Join-Path $fw 'csc.exe'
if (-not (Test-Path -LiteralPath $csc)) {
    throw '.NET Framework 4.x C# compiler not found (csc.exe under %WINDIR%\Microsoft.NET\Framework*\v4.0.30319).'
}

$setup = Join-Path $root ("dist\AutoSim-Setup-$Version.exe")
& $csc /nologo /target:winexe /optimize+ `
    "/win32manifest:$inst\asinvoker.manifest" `
    "/r:$fw\System.Windows.Forms.dll" `
    "/r:$fw\System.Drawing.dll" `
    "/r:$fw\System.IO.Compression.FileSystem.dll" `
    "/resource:$payload,payload.zip" `
    "/out:$setup" `
    "$inst\boot.cs"
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $setup)) {
    throw 'csc failed to build AutoSim-Setup.exe'
}

# ---------------------------------------------------------------- portable zip
$zip = Join-Path $root ("dist\AutoSim-$Version-portable.zip")
if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
Compress-Archive -Path $dist -DestinationPath $zip -CompressionLevel Optimal

Get-Item $setup, $zip |
    Select-Object Name, @{n = 'MB'; e = { [math]::Round($_.Length / 1MB, 1) } } |
    Format-Table -AutoSize
