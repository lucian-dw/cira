$ErrorActionPreference = 'Stop'
if (-not $env:PYTHONUTF8) { $env:PYTHONUTF8 = '1' }
if (-not $env:PYTHONIOENCODING) { $env:PYTHONIOENCODING = 'utf-8' }
$desktopRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $desktopRoot
try {
    foreach ($desktopCandidate in @('py', 'python', 'python3')) {
        if (Get-Command $desktopCandidate -ErrorAction SilentlyContinue) {
            $desktopPrefix = @()
            if ($desktopCandidate -eq 'py') { $desktopPrefix = @('-3') }
            $ErrorActionPreference = 'Continue'
            & $desktopCandidate @desktopPrefix -c 'import sys, ensurepip; sys.exit(sys.version_info < (3,11))' 2>$null
            $ErrorActionPreference = 'Stop'
            if ($LASTEXITCODE -eq 0) {
                & $desktopCandidate @desktopPrefix "$PSScriptRoot\desktop_launcher.py" @args
                exit $LASTEXITCODE
            }
        }
    }
    $desktopUvCommand = Get-Command uv -ErrorAction SilentlyContinue
    if ($desktopUvCommand) {
        $desktopUv = $desktopUvCommand.Source
    } else {
        $desktopTools = Join-Path $desktopRoot '.cira-tools'
        $desktopUv = Join-Path $desktopTools 'uv.exe'
        if (-not (Test-Path -LiteralPath $desktopUv)) {
            New-Item -ItemType Directory -Force -Path $desktopTools | Out-Null
            $desktopArch = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'aarch64' } else { 'x86_64' }
            $desktopTarget = "$desktopArch-pc-windows-msvc"
            $desktopTemp = Join-Path $desktopTools ([Guid]::NewGuid().ToString())
            New-Item -ItemType Directory -Path $desktopTemp | Out-Null
            try {
                Write-Host 'Downloading the official uv launcher to prepare Python automatically...'
                [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
                Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/astral-sh/uv/releases/latest/download/uv-$desktopTarget.zip" -OutFile "$desktopTemp\uv.zip"
                Expand-Archive -LiteralPath "$desktopTemp\uv.zip" -DestinationPath $desktopTemp
                $desktopDownloaded = Get-ChildItem -LiteralPath $desktopTemp -Filter uv.exe -Recurse | Select-Object -First 1
                if (-not $desktopDownloaded) { throw 'The official uv archive did not contain uv.exe.' }
                Copy-Item -LiteralPath $desktopDownloaded.FullName -Destination $desktopUv
            } finally {
                Remove-Item -LiteralPath $desktopTemp -Recurse -Force
            }
        }
    }
    $env:CIRA_UV = $desktopUv
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $desktopRoot '.cira-tools\python'
    $env:UV_PYTHON_BIN_DIR = Join-Path $desktopRoot '.cira-tools\bin'
    $env:UV_CACHE_DIR = Join-Path $desktopRoot '.cira-tools\cache'
    & $desktopUv python install 3.12
    if ($LASTEXITCODE -ne 0) { throw 'Python download failed. Check the network connection and reopen Windows.cmd.' }
    $desktopPython = & $desktopUv python find --managed-python 3.12
    if ($LASTEXITCODE -ne 0) { throw 'Could not locate the downloaded Python 3.12.' }
    & $desktopPython "$PSScriptRoot\desktop_launcher.py" @args
    exit $LASTEXITCODE
} catch {
    Write-Host "CIRA could not start: $_"
    Write-Host 'Install Python 3.11+ from https://www.python.org/downloads/windows/ and reopen Windows.cmd if automatic setup is unavailable.'
    exit 1
}
