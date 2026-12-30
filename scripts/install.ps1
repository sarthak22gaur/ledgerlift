# Install or update LedgerLift for this user, then open it. In PowerShell:
#
#   irm https://github.com/sarthak22gaur/ledgerlift/releases/latest/download/install.ps1 | iex
#
# Your ledger is in a folder of its own, which this script never touches.
# scripts/build_release.py fills in the @...@ values for one release.
# Windows PowerShell 5.1 has to be able to run this, and it needs plain ASCII.

& {
    # In here, so that the user's own session keeps its settings. `exit` would close its window.
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'  # the progress bar makes downloads very slow
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor 3072  # TLS 1.2

    function Fail($message) { throw "LedgerLift was not installed: $message" }

    function Download($url, $file) {
        try { Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $file }
        catch { Fail "$url could not be downloaded. Nothing was changed." }
    }

    $wheel = '@WHEEL@'
    $sha256 = '@SHA256@'
    $release = 'https://github.com/sarthak22gaur/ledgerlift/releases/download/@TAG@'
    if ($env:LEDGERLIFT_RELEASE_URL) { $release = $env:LEDGERLIFT_RELEASE_URL }
    if ($wheel.StartsWith('@')) { Fail 'this copy of install.ps1 is not from a release.' }

    # Windows can't replace the files of a running copy.
    $data = $env:LEDGERLIFT_HOME
    if (-not $data) { $data = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'LedgerLift' }
    $record = Join-Path $data 'running.json'
    if (Test-Path -LiteralPath $record) {
        $running = $false
        try {
            $port = (Get-Content -Raw -LiteralPath $record | ConvertFrom-Json).port
            Invoke-RestMethod -TimeoutSec 5 -Uri "http://127.0.0.1:$port/api/status" | Out-Null
            $running = $true
        } catch { }  # left by a copy that was killed
        if ($running) {
            Fail 'it is running. Press Ctrl+C in its window, then run this again. Nothing was changed.'
        }
    }

    $folder = Join-Path ([IO.Path]::GetTempPath()) ('ledgerlift-' + [Guid]::NewGuid())
    New-Item -ItemType Directory -Path $folder | Out-Null
    try {
        Write-Host 'Downloading LedgerLift...'
        $file = Join-Path $folder $wheel
        Download "$release/$wheel" $file
        if ((Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash -ne $sha256) {
            Fail 'the download is incomplete or damaged. Nothing was changed. Try again.'
        }

        $own = Join-Path (Join-Path $env:USERPROFILE '.local') 'bin'
        $uv = Join-Path $own 'uv.exe'
        if (Get-Command uv -CommandType Application -ErrorAction SilentlyContinue) {
            $uv = 'uv'
        } elseif (-not (Test-Path -LiteralPath $uv)) {
            Write-Host 'Installing uv, which installs and updates LedgerLift...'
            $script = Join-Path $folder 'uv.ps1'
            Download 'https://astral.sh/uv/install.ps1' $script
            $before = $env:UV_INSTALL_DIR
            $env:UV_INSTALL_DIR = $own
            try { & (Get-Process -Id $PID).Path -NoProfile -ExecutionPolicy Bypass -File $script }
            finally { $env:UV_INSTALL_DIR = $before }
            if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $uv)) { Fail 'uv could not be installed.' }
        }

        & $uv tool install --force --reinstall --python 3.13 $file
        if ($LASTEXITCODE -ne 0) {
            Fail 'see the message above. An earlier version, if you had one, is still installed.'
        }
    } finally {
        Remove-Item -Recurse -Force -LiteralPath $folder -ErrorAction SilentlyContinue
    }

    # So that a new window finds the ledgerlift command.
    if (-not (Get-Command ledgerlift -ErrorAction SilentlyContinue)) { & $uv tool update-shell }

    Write-Host 'Starting LedgerLift. Next time, open a new PowerShell window and run: ledgerlift'
    & (Join-Path (& $uv tool dir --bin) 'ledgerlift.exe')
}
