param(
    [switch]$Seed,
    [switch]$DryRun,
    [switch]$Minimized
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$LogDir = Join-Path $ProjectRoot "logs"
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$LogFile = Join-Path $LogDir ("digest_{0}.log" -f (Get-Date -Format "yyyyMMdd"))

Start-Transcript -Path $LogFile -Append | Out-Null
$startedChromePid = $null

try {
    if (-not ("FocusHelper" -as [type])) {
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class FocusHelper {
    [DllImport("user32.dll")]
    public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr hWnd);
}
"@
    }
}
catch {
}

function Restore-UserFocus {
    param([IntPtr]$Hwnd)
    if ($Hwnd -ne [IntPtr]::Zero -and ("FocusHelper" -as [type])) {
        try {
            [FocusHelper]::SetForegroundWindow($Hwnd) | Out-Null
        }
        catch {
        }
    }
}

function Load-DotEnv {
    param([string]$EnvPath)
    if (-not (Test-Path $EnvPath)) {
        return
    }
    foreach ($line in Get-Content -Path $EnvPath -Encoding UTF8) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith("#")) {
            continue
        }
        $idx = $trimmed.IndexOf("=")
        if ($idx -lt 1) {
            continue
        }
        $key = $trimmed.Substring(0, $idx).Trim()
        $val = $trimmed.Substring($idx + 1).Trim().Trim('"').Trim("'")
        [Environment]::SetEnvironmentVariable($key, $val, "Process")
    }
}

function Find-ChromeExecutable {
    $candidates = @(
        (Join-Path $env:ProgramFiles "Google\Chrome\Application\chrome.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Google\Chrome\Application\chrome.exe"),
        (Join-Path $env:LocalAppData "Google\Chrome\Application\chrome.exe")
    )
    foreach ($path in $candidates) {
        if ($path -and (Test-Path $path)) {
            return $path
        }
    }
    $cmd = Get-Command "chrome.exe" -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    throw "chrome.exe not found. Please install Google Chrome or add it to PATH."
}

function Test-CdpReady {
    param([string]$CdpBaseUrl)
    $normalized = $CdpBaseUrl.Replace("://localhost:", "://127.0.0.1:")
    foreach ($candidate in @($normalized, $CdpBaseUrl) | Select-Object -Unique) {
        try {
            $verUrl = ($candidate.TrimEnd("/")) + "/json/version"
            $null = Invoke-RestMethod -Uri $verUrl -Method Get -TimeoutSec 2
            return $true
        }
        catch {
        }
    }
    return $false
}

try {
    Write-Host ("[{0}] Starting Audiogames Digest run..." -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))

    $prevHwnd = [IntPtr]::Zero
    if ("FocusHelper" -as [type]) {
        $prevHwnd = [FocusHelper]::GetForegroundWindow()
    }

    Load-DotEnv (Join-Path $ProjectRoot ".env")

    if (-not $env:FETCHER_TYPE) {
        $env:FETCHER_TYPE = "playwright"
    }
    if (-not $env:PLAYWRIGHT_CDP_URL) {
        $env:PLAYWRIGHT_CDP_URL = "http://127.0.0.1:9222"
    }

    if ($env:FETCHER_TYPE -eq "playwright" -and $env:PLAYWRIGHT_CDP_URL) {
        if (-not (Test-CdpReady -CdpBaseUrl $env:PLAYWRIGHT_CDP_URL)) {
            $chromeExe = Find-ChromeExecutable
            $chromeProfile = Join-Path $ProjectRoot "data\chrome_cdp"
            New-Item -ItemType Directory -Path $chromeProfile -Force | Out-Null

            $warmupUrl = "https://forum.audiogames.net/forum/25/new-releases-room/"
            $winStyle = if ($Minimized) { "Minimized" } else { "Normal" }
            Write-Host "Starting Chrome CDP session ($winStyle) with warmup URL..."
            $chromeArgs = @(
                "--remote-debugging-port=9222",
                "--user-data-dir=$chromeProfile",
                "--no-first-run",
                "--no-default-browser-check",
                $warmupUrl
            )
            $proc = Start-Process -FilePath $chromeExe `
                -ArgumentList $chromeArgs `
                -WindowStyle $winStyle `
                -PassThru
            $startedChromePid = $proc.Id
            Write-Host "Started Chrome PID: $startedChromePid"

            Start-Sleep -Seconds 1
            Restore-UserFocus -Hwnd $prevHwnd

            $ready = $false
            for ($i = 0; $i -lt 15; $i++) {
                Start-Sleep -Seconds 1
                if (Test-CdpReady -CdpBaseUrl $env:PLAYWRIGHT_CDP_URL) {
                    $ready = $true
                    break
                }
            }
            if (-not $ready) {
                throw "Timed out waiting 15s for Chrome CDP at $($env:PLAYWRIGHT_CDP_URL)."
            }
            Write-Host "Chrome CDP endpoint is ready. Waiting 8s for initial page warmup..."
            Start-Sleep -Seconds 8
            Restore-UserFocus -Hwnd $prevHwnd
        }
        else {
            Write-Host "Using existing Chrome CDP session at $($env:PLAYWRIGHT_CDP_URL)."
        }
    }

    $pyArgs = @("-m", "src.main")
    if ($Seed) {
        $pyArgs += "--seed"
    }
    if ($DryRun) {
        $pyArgs += "--dry-run"
    }

    Write-Host ("Running: python {0}" -f ($pyArgs -join " "))
    & python @pyArgs
    if ($LASTEXITCODE -ne 0) {
        throw "python -m src.main failed with exit code $LASTEXITCODE"
    }

    Write-Host ("[{0}] Digest run completed successfully." -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))
}
finally {
    if ($null -ne $startedChromePid) {
        Write-Host "Stopping Chrome PID $startedChromePid started by this script..."
        Stop-Process -Id $startedChromePid -Force -ErrorAction SilentlyContinue
    }
    Stop-Transcript | Out-Null
}