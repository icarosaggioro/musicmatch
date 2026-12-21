<#
.SYNOPSIS
    Installs or upgrades MusicMatch for the current Windows user. No administrator rights needed.

.DESCRIPTION
    Interim installer (ADR 0022; a full setup.exe is tracked in issue #33). It:
      1. installs uv (the Python package manager) if it is missing;
      2. installs MusicMatch as a uv tool, on a uv-managed Python (3.12 or newer), with the dependency
         versions locked in scripts/install-constraints.txt (generated from uv.lock);
      3. puts the "musicmatch" command on the user PATH;
      4. downloads FFmpeg (gyan.dev release essentials build, SHA-256 verified) into the
         per-user data folder, unless ffmpeg is already on PATH;
      5. creates Start-menu shortcuts for MusicMatch and for its uninstaller.
    Running it again upgrades in place. User data (catalog, playlists, .env with the Gemini key)
    lives in %LOCALAPPDATA%\MusicMatch and is never touched by an install or upgrade.

.EXAMPLE
    # From any PowerShell window (downloads and runs the latest version from main):
    powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/icarosaggioro/musicmatch/main/scripts/install.ps1 | iex"

.EXAMPLE
    # A specific branch or tag:
    & ([scriptblock]::Create((irm https://raw.githubusercontent.com/icarosaggioro/musicmatch/main/scripts/install.ps1))) -Ref v0.3.0

.EXAMPLE
    # From a local checkout (development):
    powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -Source .
#>
[CmdletBinding()]
param(
    # Git branch, tag or commit to install from GitHub. Ignored when -Source is given.
    [string]$Ref = $(if ($env:MUSICMATCH_REF) { $env:MUSICMATCH_REF } else { "main" }),
    # A local checkout folder (or a source archive URL) to install instead of GitHub.
    [string]$Source = "",
    # Skip the FFmpeg download (M4A/AAC, Opus, WMA and AIFF then need a system FFmpeg).
    [switch]$NoFFmpeg,
    # Download FFmpeg again even when the private copy already exists.
    [switch]$UpdateFFmpeg,
    # Do not create Start-menu shortcuts.
    [switch]$NoShortcut,
    # Do not add the uv tool folder to the user PATH (the command then needs its full path).
    [switch]$NoPathUpdate
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"  # Invoke-WebRequest is many times slower with a progress bar
# Windows PowerShell 5.1 defaults to TLS 1.0/1.1, which GitHub and gyan.dev refuse.
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$Repo = "icarosaggioro/musicmatch"
$UvVersion = "0.12.24"
$PythonRequest = ">=3.12,<3.15"
$FFmpegUrl = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"

function Write-Step([string]$Message) { Write-Host "`n==> $Message" -ForegroundColor Cyan }
function Write-Ok([string]$Message) { Write-Host "    $Message" -ForegroundColor Green }
function Write-Note([string]$Message) { Write-Host "    $Message" -ForegroundColor Yellow }

function Get-DataDir {
    # Must match musicmatch.config.resolve_app_paths for an installed copy (ADR 0022).
    if ($env:MUSICMATCH_HOME) { return $env:MUSICMATCH_HOME }
    $local = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { Join-Path $HOME "AppData\Local" }
    return Join-Path $local "MusicMatch"
}

function Get-StartMenuDir {
    return Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
}

function Invoke-Native([string]$What) {
    # Native commands do not throw on failure; check the exit code explicitly.
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE)." }
}

function Get-Text([string]$Uri) {
    $content = (Invoke-WebRequest -Uri $Uri -UseBasicParsing).Content
    # Servers that answer application/octet-stream (astral.sh, gyan.dev) give bytes, not text.
    if ($content -is [byte[]]) { $content = [Text.Encoding]::UTF8.GetString($content) }
    return $content
}

function Assert-SafeArchive([string]$Zip, [string]$Destination) {
    # Older Microsoft.PowerShell.Archive versions (1.0.1.0 ships with Windows PowerShell 5.1) do not
    # reject entries such as "..\evil.dll" that would be written outside the destination (zip-slip).
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $root = [IO.Path]::GetFullPath($Destination).TrimEnd('\') + '\'
    $archive = [IO.Compression.ZipFile]::OpenRead($Zip)
    try {
        foreach ($entry in $archive.Entries) {
            $target = [IO.Path]::GetFullPath([IO.Path]::Combine($root, $entry.FullName))
            if (-not $target.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) {
                throw "Unsafe path in archive: '$($entry.FullName)'; nothing was installed."
            }
        }
    } finally {
        $archive.Dispose()
    }
}

function Install-Uv {
    Write-Step "Checking uv"
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if ($uv) {
        Write-Ok "uv found: $($uv.Source)"
        return
    }
    Write-Note "uv not found; installing uv $UvVersion (official installer from astral.sh)."
    if ($NoPathUpdate) { $env:UV_NO_MODIFY_PATH = "1" }
    $installer = Get-Text "https://astral.sh/uv/$UvVersion/install.ps1"
    & ([scriptblock]::Create($installer))
    # The installer updates the user PATH for new windows; make uv usable in this one too.
    # It installs to UV_INSTALL_DIR, else XDG_BIN_HOME, else ~\.local\bin.
    foreach ($dir in @($env:UV_INSTALL_DIR, $env:XDG_BIN_HOME, (Join-Path $HOME ".local\bin"))) {
        if ($dir -and (Test-Path -LiteralPath (Join-Path $dir "uv.exe"))) { $env:Path = "$dir;$env:Path"; break }
    }
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw "uv was installed but cannot be found on PATH." }
    Write-Ok "uv installed."
}

function Resolve-Source {
    # Returns @{ Requirement = <what uv installs>; Constraints = <local constraints file> }.
    $constraints = Join-Path ([IO.Path]::GetTempPath()) "musicmatch-install-constraints.txt"
    if ($Source -and (Test-Path -LiteralPath $Source -PathType Container)) {
        $folder = (Resolve-Path -LiteralPath $Source).Path
        Copy-Item -LiteralPath (Join-Path $folder "scripts\install-constraints.txt") -Destination $constraints -Force
        return @{ Requirement = $folder; Constraints = $constraints; Label = $folder }
    }
    $archive = if ($Source) { $Source } else { "https://github.com/$Repo/archive/$Ref.zip" }
    Set-Content -LiteralPath $constraints -Value (Get-Text "https://raw.githubusercontent.com/$Repo/$Ref/scripts/install-constraints.txt") -Encoding ASCII
    return @{ Requirement = "musicmatch @ $archive"; Constraints = $constraints; Label = $archive }
}

function Install-App {
    $src = Resolve-Source
    Write-Step "Installing MusicMatch from $($src.Label)"
    Write-Note "uv downloads Python and the dependencies the first time; this can take a few minutes."
    # --reinstall re-reads the source (an upgrade); --force replaces a "musicmatch" command left by
    # an earlier install from a git clone (uv tool install --editable).
    uv tool install --managed-python --python $PythonRequest --constraints $src.Constraints --reinstall --force $src.Requirement
    Invoke-Native "uv tool install"
    Remove-Item -LiteralPath $src.Constraints -ErrorAction SilentlyContinue

    $bin = (uv tool dir --bin).Trim()
    Invoke-Native "uv tool dir --bin"
    if ($NoPathUpdate) {
        Write-Note "PATH left unchanged (-NoPathUpdate)."
    } else {
        uv tool update-shell | Out-Null
        Invoke-Native "uv tool update-shell"
    }
    if (($env:Path -split ";") -notcontains $bin) { $env:Path = "$bin;$env:Path" }
    $exe = Join-Path $bin "musicmatch.exe"
    if (-not (Test-Path -LiteralPath $exe)) { throw "MusicMatch was installed but $exe is missing." }
    Write-Ok "Command installed: $exe"
    return $exe
}

function Install-FFmpeg([string]$DataDir) {
    Write-Step "Checking FFmpeg (needed for M4A/AAC, Opus, WMA and AIFF)"
    if ($NoFFmpeg) { Write-Note "Skipped (-NoFFmpeg)."; return }
    $target = Join-Path $DataDir "ffmpeg"
    $private = Join-Path $target "bin\ffmpeg.exe"
    $system = Get-Command ffmpeg -ErrorAction SilentlyContinue
    if ($system -and -not $UpdateFFmpeg) { Write-Ok "Using the FFmpeg on PATH: $($system.Source)"; return }
    if ((Test-Path -LiteralPath $private) -and -not $UpdateFFmpeg) { Write-Ok "Already installed: $private"; return }

    $work = Join-Path ([IO.Path]::GetTempPath()) ("musicmatch-ffmpeg-" + [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $work | Out-Null
    try {
        $zip = Join-Path $work "ffmpeg.zip"
        Write-Note "Downloading $FFmpegUrl (about 100 MB)..."
        Invoke-WebRequest -Uri $FFmpegUrl -OutFile $zip -UseBasicParsing
        $expected = ((Get-Text "$FFmpegUrl.sha256") -split "\s+")[0].Trim().ToLowerInvariant()
        $actual = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
        if (-not $expected -or $expected -ne $actual) {
            throw "FFmpeg checksum mismatch (expected '$expected', got '$actual'); nothing was installed."
        }
        Write-Ok "Checksum verified (SHA-256 $actual)."
        $unpacked = Join-Path $work "unpacked"
        Assert-SafeArchive $zip $unpacked
        Expand-Archive -LiteralPath $zip -DestinationPath $unpacked
        $build = Get-ChildItem -LiteralPath $unpacked -Directory | Select-Object -First 1
        if (-not $build -or -not (Test-Path -LiteralPath (Join-Path $build.FullName "bin\ffmpeg.exe"))) {
            throw "Unexpected FFmpeg archive layout; nothing was installed."
        }
        if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Recurse -Force }
        New-Item -ItemType Directory -Path $target -Force | Out-Null
        Copy-Item -LiteralPath (Join-Path $build.FullName "bin") -Destination $target -Recurse
        Get-ChildItem -LiteralPath $build.FullName -File | Copy-Item -Destination $target  # LICENSE, README
        Write-Ok "FFmpeg installed: $private (MusicMatch finds it without configuration)."
    } catch {
        # FFmpeg is optional: MP3, FLAC, Vorbis OGG and WAV work without it.
        Write-Warning "FFmpeg was not installed: $($_.Exception.Message)"
        Write-Note "Run the installer again later, or install FFmpeg yourself and put it on PATH."
    } finally {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Save-Uninstaller([string]$DataDir) {
    # Keeps a copy of uninstall.ps1 next to the data, for the Start-menu shortcut.
    $dest = Join-Path $DataDir "uninstall.ps1"
    if ($Source -and (Test-Path -LiteralPath $Source -PathType Container)) {
        Copy-Item -LiteralPath (Join-Path (Resolve-Path -LiteralPath $Source).Path "scripts\uninstall.ps1") -Destination $dest -Force
    } else {
        $text = Get-Text "https://raw.githubusercontent.com/$Repo/$Ref/scripts/uninstall.ps1"
        Set-Content -LiteralPath $dest -Value $text -Encoding ASCII
    }
    return $dest
}

function New-Shortcut([string]$Path, [string]$Target, [string]$Arguments, [string]$Description) {
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($Path)
    $link.TargetPath = $Target
    $link.Arguments = $Arguments
    $link.WorkingDirectory = $HOME
    $link.Description = $Description
    $link.Save()
}

function Install-Shortcuts([string]$Exe, [string]$Uninstaller) {
    Write-Step "Creating Start-menu shortcuts"
    if ($NoShortcut) { Write-Note "Skipped (-NoShortcut)."; return }
    $dir = Get-StartMenuDir
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    New-Shortcut (Join-Path $dir "MusicMatch.lnk") $Exe "" "MusicMatch: local music library with an AI agent"
    $powershell = Join-Path $PSHOME "powershell.exe"
    New-Shortcut (Join-Path $dir "Uninstall MusicMatch.lnk") $powershell `
        "-NoProfile -ExecutionPolicy Bypass -File `"$Uninstaller`"" "Removes MusicMatch and keeps your data"
    Write-Ok "Start menu: MusicMatch, Uninstall MusicMatch ($dir)"
}

if (-not [Environment]::Is64BitOperatingSystem) { throw "MusicMatch needs 64-bit Windows." }

Write-Host "MusicMatch installer (per-user, no administrator rights needed)" -ForegroundColor Cyan
$dataDir = Get-DataDir
New-Item -ItemType Directory -Path $dataDir -Force | Out-Null

Install-Uv
$exe = Install-App
Install-FFmpeg $dataDir
$uninstaller = Save-Uninstaller $dataDir
Install-Shortcuts $exe $uninstaller

Write-Step "Done"
& $exe --paths
Write-Host ""
Write-Ok "Start MusicMatch from the Start menu, or type 'musicmatch' in a NEW terminal window."
Write-Ok "The first start asks for your Gemini API key (you can skip it; slash commands work without it)."
Write-Ok "To upgrade, run this installer again. Your data stays in $dataDir."
