param(
    [string]$TargetUrl = "https://forum.audiogames.net/forum/25/new-releases-room/"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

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

$chromeExe = Find-ChromeExecutable
$chromeProfile = Join-Path $ProjectRoot "data\chrome_cdp"
New-Item -ItemType Directory -Path $chromeProfile -Force | Out-Null

$chromeArgs = @(
    "--remote-debugging-port=9222",
    "--user-data-dir=$chromeProfile",
    "--no-first-run",
    "--no-default-browser-check",
    $TargetUrl
)

Write-Host "Opening Chrome with profile '$chromeProfile'..."
Write-Host "Target URL: $TargetUrl"
$proc = Start-Process -FilePath $chromeExe -ArgumentList $chromeArgs -PassThru

try {
    Write-Host ""
    Write-Host "1) 열린 크롬 창에서 게시판이 정상 표시되는지 확인(필요 시 사람 확인 통과)해 주세요."
    $null = Read-Host "2) 확인을 마쳤으면 여기 터미널에서 Enter 키를 눌러 주세요"
}
finally {
    if ($proc -and -not $proc.HasExited) {
        Write-Host "Saving session and closing Chrome PID $($proc.Id)..."
        $null = $proc.CloseMainWindow()
        Start-Sleep -Seconds 2
        if (-not $proc.HasExited) {
            Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        }
    }
}

$answer = Read-Host "이어서 바로 다이제스트(scripts\run_digest.ps1)를 실행할까요? [Y/n]"
if ([string]::IsNullOrWhiteSpace($answer) -or $answer.Trim().ToLower() -in @("y", "yes")) {
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "run_digest.ps1")
}
else {
    Write-Host "세션이 저장되었습니다. 필요할 때 scripts\run_digest.ps1 을 실행해 주세요."
}
