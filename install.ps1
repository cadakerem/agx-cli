# ==============================================================================
# AGX — Universal Installer for Windows PowerShell
# Installs AGX dependencies and registers global 'agx' and 'agy-free' CLI binaries.
# ==============================================================================

[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

Write-Host "⚡ AGX (Antigravity-X) — Windows Installer" -ForegroundColor Cyan
Write-Host ""

# 1. Resolve AGX Directory
$AgxDir = $PSScriptRoot
if (-not $AgxDir -or -not (Test-Path (Join-Path $AgxDir "cli.py"))) {
    if (Test-Path (Join-Path (Get-Location).Path "cli.py")) {
        $AgxDir = (Get-Location).Path
    } elseif (Test-Path (Join-Path (Get-Location).Path "agx\cli.py")) {
        $AgxDir = Join-Path (Get-Location).Path "agx"
    }
}

# 2. Detect Python 3.10+
$PythonCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $PythonCmd) {
    $PythonCmd = Get-Command py -ErrorAction SilentlyContinue
}

if (-not $PythonCmd) {
    Write-Host "❌ Error: Python 3.10 or higher is required but not found in PATH." -ForegroundColor Red
    Write-Host "Please install Python from https://www.python.org/ or Windows Store."
    exit 1
}

$PyExe = $PythonCmd.Source
$PyVersion = & $PyExe -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')"
Write-Host "✔ Found Python: $PyExe (v$PyVersion)" -ForegroundColor Green

# 3. Install Requirements
Write-Host "● Installing AGX dependencies (openai, prompt_toolkit, rich)..." -ForegroundColor Cyan
$ReqPath = Join-Path $AgxDir "requirements.txt"
& $PyExe -m pip install -r $ReqPath --quiet

Write-Host "✔ Core dependencies verified." -ForegroundColor Green

# 4. Register Global CLI Commands (~/.local/bin)
$BinDir = Join-Path $env:USERPROFILE ".local\bin"
if (-not (Test-Path $BinDir)) {
    New-Item -ItemType Directory -Path $BinDir -Force | Out-Null
}

$CliPy = Join-Path $AgxDir "cli.py"

# agx.cmd
$AgxCmd = Join-Path $BinDir "agx.cmd"
$CmdContent = "@echo off`r`n`"$PyExe`" `"$CliPy`" %*"
[System.IO.File]::WriteAllText($AgxCmd, $CmdContent, [System.Text.Encoding]::ASCII)

# agx.ps1
$AgxPs1 = Join-Path $BinDir "agx.ps1"
$Ps1Content = "& `"$PyExe`" `"$CliPy`" `$args"
[System.IO.File]::WriteAllText($AgxPs1, $Ps1Content, [System.Text.Encoding]::UTF8)

# agy-free.cmd
$AgyFreeCmd = Join-Path $BinDir "agy-free.cmd"
Copy-Item -Path $AgxCmd -Destination $AgyFreeCmd -Force

# agy-free.ps1
$AgyFreePs1 = Join-Path $BinDir "agy-free.ps1"
Copy-Item -Path $AgxPs1 -Destination $AgyFreePs1 -Force

Write-Host "✔ Registered executable commands:" -ForegroundColor Green
Write-Host "   • $AgxCmd"
Write-Host "   • $AgxPs1"
Write-Host "   • $AgyFreeCmd"
Write-Host "   • $AgyFreePs1"

# 5. Check PATH Environment Variable
$UserPath = [Environment]::GetEnvironmentVariable("Path", [EnvironmentVariableTarget]::User)
if ($UserPath -notlike "*$BinDir*") {
    $NewPath = "$BinDir;$UserPath"
    [Environment]::SetEnvironmentVariable("Path", $NewPath, [EnvironmentVariableTarget]::User)
    $env:Path = "$BinDir;$env:Path"
    Write-Host "✔ Added $BinDir to User PATH environment variable." -ForegroundColor Green
}

Write-Host ""
Write-Host "🎉 AGX installation complete!" -ForegroundColor Green
Write-Host "You can now run AGX from any terminal using:"
Write-Host "  agx         # Interactive pair-programming terminal" -ForegroundColor Cyan
Write-Host "  agy-free    # Antigravity-Free alias" -ForegroundColor Cyan
Write-Host "  agx -h      # View all available CLI flags" -ForegroundColor Cyan
Write-Host ""
