<#
.SYNOPSIS
    Removes MusicMatch for the current Windows user. Keeps your data unless -RemoveData is given.

.DESCRIPTION
    Removes the "musicmatch" command (uv tool uninstall), the Start-menu shortcuts and the
    private FFmpeg copy in %LOCALAPPDATA%\MusicMatch\ffmpeg. The catalog database, playlists,
    logs, staging area and the .env with your Gemini API key stay where they are, so a later
    install picks them up again.

    With -RemoveData the whole data folder goes to the Recycle Bin (restorable), after you type
    the confirmation word. uv and the Python it downloaded are shared tools and are left alone;
    remove them with "uv python uninstall --all" and by deleting uv if you no longer need it.
    Your music files are never touched.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\MusicMatch\uninstall.ps1"

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\MusicMatch\uninstall.ps1" -RemoveData
#>
[CmdletBinding()]
param(
    # Also move the data folder (catalog, playlists, .env, logs) to the Recycle Bin.
    [switch]$RemoveData,
    # With -RemoveData: skip the typed confirmation (for scripted use).
    [switch]$Yes
)

$ErrorActionPreference = "Stop"

function Write-Step([string]$Message) { Write-Host "`n==> $Message" -ForegroundColor Cyan }
function Write-Ok([string]$Message) { Write-Host "    $Message" -ForegroundColor Green }
function Write-Note([string]$Message) { Write-Host "    $Message" -ForegroundColor Yellow }

function Get-DataDir {
    # Must match musicmatch.config.resolve_app_paths for an installed copy (ADR 0022).
    if ($env:MUSICMATCH_HOME) { return $env:MUSICMATCH_HOME }
    $local = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { Join-Path $HOME "AppData\Local" }
    return Join-Path $local "MusicMatch"
}

function Send-ToRecycleBin([string]$Path) {
    Add-Type -AssemblyName Microsoft.VisualBasic
    [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory(
        $Path,
        [Microsoft.VisualBasic.FileIO.UIOption]::OnlyErrorDialogs,
        [Microsoft.VisualBasic.FileIO.RecycleOption]::SendToRecycleBin)
}

$dataDir = Get-DataDir

Write-Step "Removing the musicmatch command"
if (Get-Command uv -ErrorAction SilentlyContinue) {
    # Windows PowerShell 5.1 turns redirected stderr of a native command into a terminating
    # error under "Stop" ("No tools installed" is printed on stderr).
    $ErrorActionPreference = "Continue"
    $tools = (uv tool list 2>&1 | Out-String)
    $ErrorActionPreference = "Stop"
    if ($tools -match "(?m)^musicmatch ") {
        uv tool uninstall musicmatch
        if ($LASTEXITCODE -ne 0) { throw "uv tool uninstall failed (exit code $LASTEXITCODE)." }
        Write-Ok "Removed."
    } else {
        Write-Note "MusicMatch is not installed as a uv tool; nothing to remove."
    }
} else {
    Write-Note "uv not found; skipping."
}

Write-Step "Removing Start-menu shortcuts"
$startMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
foreach ($name in "MusicMatch.lnk", "Uninstall MusicMatch.lnk") {
    $link = Join-Path $startMenu $name
    if (Test-Path -LiteralPath $link) { Remove-Item -LiteralPath $link -Force; Write-Ok "Removed $name" }
}

Write-Step "Removing the private FFmpeg copy"
$ffmpeg = Join-Path $dataDir "ffmpeg"
if (Test-Path -LiteralPath $ffmpeg) { Remove-Item -LiteralPath $ffmpeg -Recurse -Force; Write-Ok "Removed $ffmpeg" }
else { Write-Note "None installed." }

if (-not $RemoveData) {
    Write-Step "Done. Your data was kept in $dataDir"
    Write-Ok "Reinstalling MusicMatch picks it up again. To delete it too, run this script with -RemoveData."
    return
}

Write-Step "Removing your data"
if (-not (Test-Path -LiteralPath $dataDir)) { Write-Note "No data folder at $dataDir."; return }
Write-Note "This moves $dataDir to the Recycle Bin: catalog, playlists, logs and the .env with your API key."
Write-Note "Your music files are not affected."
if (-not $Yes) {
    $answer = Read-Host "    Type DELETE to confirm"
    if ($answer -cne "DELETE") { Write-Ok "Cancelled; your data was kept."; return }
}
Send-ToRecycleBin $dataDir
Write-Ok "Moved to the Recycle Bin: $dataDir"
