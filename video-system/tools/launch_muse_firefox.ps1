<#
.SYNOPSIS
Launch the dedicated 1-window MuseFleet Firefox profile with 10 cookie-isolated containers (muse-01..muse-10) and vertical tabs.
#>
$ErrorActionPreference = "Stop"

$firefoxExe = Join-Path $env:LOCALAPPDATA "Microsoft\WindowsApps\firefox.exe"
$profileDir = Join-Path $env:LOCALAPPDATA "Packages\Mozilla.Firefox_n80bbvh6b1yt2\LocalCache\Roaming\Mozilla\Firefox\Profiles\MuseFleet"

if (-not (Test-Path $firefoxExe)) {
    throw "Firefox executable not found at $firefoxExe"
}
if (-not (Test-Path $profileDir)) {
    throw "MuseFleet profile directory not found at $profileDir"
}

$sessionFile = Join-Path $profileDir "sessionstore.jsonlz4"
$argsList = @("-no-remote", "-profile", $profileDir)
if (-not (Test-Path $sessionFile)) {
    $argsList += @(
        "https://vidfac.gacdero.vn/muse",
        "about:preferences#containers",
        "https://addons.mozilla.org/en-US/firefox/addon/multi-account-containers/"
    )
}

Start-Process -FilePath $firefoxExe -ArgumentList $argsList
