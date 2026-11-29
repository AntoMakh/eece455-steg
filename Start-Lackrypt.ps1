param(
    [ValidateRange(1, 65535)][int]$Port = 8000,
    [string]$Python = $env:LACKRYPT_PYTHON,
    [switch]$Lan,
    [string]$BindAddress = '127.0.0.1',
    [string[]]$PublicUrl = @(),
    [string]$TlsCert,
    [string]$TlsKey
)

$ErrorActionPreference = 'Stop'
$taskRepoRoot = $PSScriptRoot
$taskServer = Join-Path $taskRepoRoot 'web\server.py'
$taskScheme = if ($Lan -or $TlsCert) { 'https' } else { 'http' }
$taskUrl = "${taskScheme}://127.0.0.1:$Port"

try {
    $taskHealth = if ($taskScheme -eq 'http' -and $BindAddress -eq '127.0.0.1' -and $PublicUrl.Count -eq 0) {
        Invoke-RestMethod -Uri "$taskUrl/api/health" -TimeoutSec 2
    }
    if ($taskHealth.service -eq 'lackrypt') {
        Write-Output "Lackrypt is already running: $taskUrl"
        exit 0
    }
} catch {
    # A stopped server is normal. Start it below without touching other processes.
}

if (-not $Python) {
    $taskVenv = Join-Path $taskRepoRoot '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $taskVenv) {
        try {
            & $taskVenv -c 'pass' *> $null
            if ($LASTEXITCODE -eq 0) { $Python = $taskVenv }
        } catch {
            # A moved Python runtime can leave a stale virtual environment.
        }
    }
    if (-not $Python) {
        $taskCommand = Get-Command python.exe -ErrorAction SilentlyContinue
        if ($taskCommand) { $Python = $taskCommand.Source }
    }
}
if (-not $Python -or -not (Test-Path -LiteralPath $Python)) {
    throw 'Python was not found. Install the project dependencies, then run .\Start-Lackrypt.ps1 -Python C:\path\to\python.exe'
}

$taskSource = Join-Path $taskRepoRoot 'src'
$env:PYTHONPATH = if ($env:PYTHONPATH) { "$taskSource;$env:PYTHONPATH" } else { $taskSource }
$env:PYTHONDONTWRITEBYTECODE = '1'
Write-Output "Starting Lackrypt: $taskUrl"
Write-Output 'Keep this terminal open while using the app. Press Ctrl+C to stop it.'
$taskServerArguments = @('--port', $Port, '--host', $BindAddress)
if ($Lan) { $taskServerArguments += '--lan' }
foreach ($taskOrigin in $PublicUrl) { $taskServerArguments += @('--public-url', $taskOrigin) }
if ($TlsCert) { $taskServerArguments += @('--tls-cert', $TlsCert) }
if ($TlsKey) { $taskServerArguments += @('--tls-key', $TlsKey) }
& $Python -u $taskServer @taskServerArguments
exit $LASTEXITCODE
