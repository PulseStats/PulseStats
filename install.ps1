<#
PulseStats installer for Windows: MySQL + PulseStats (daemon, web API and website) with Docker Desktop.

  .\install.ps1                  interactive: asks for the ports, writes .env, downloads and starts everything
  .\install.ps1 -Yes             the defaults, no questions (website :8080, game servers :27132)
  .\install.ps1 -WebPort 80 -GamePort 27132 -LocalOnly -Yes
  .\install.ps1 -Build           builds the image from the code in this folder instead of downloading the last release

Run it again at any time, that is also how you upgrade: an existing .env is kept (your passwords are never replaced),
the last release is downloaded and the containers are restarted. The options you give are applied to it.
It needs no checkout: alone in an empty folder, it downloads the compose files it uses.

If PowerShell refuses to run scripts: powershell -ExecutionPolicy Bypass -File .\install.ps1
#>
param(
    [ValidateRange(0, 65535)][int]$WebPort = 0,      # 0: not given
    [ValidateRange(0, 65535)][int]$GamePort = 0,
    [switch]$LocalOnly,
    [switch]$Build,
    [switch]$Yes
)
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
$FilesUrl = "https://raw.githubusercontent.com/PulseStats/PulseStats/main"
$LocalImage = "pulsestats:local"

function Write-Step([string]$Text) { Write-Host "  > $Text" -ForegroundColor Cyan }
function Write-Warn([string]$Text) { Write-Host "  ! $Text" -ForegroundColor Yellow }
function Stop-Install([string]$Text) { Write-Host "  x $Text" -ForegroundColor Red; exit 1 }

function Read-Answer([string]$Question, [string]$Default) {
    if ($Yes) { return $Default }
    $answer = Read-Host "  $Question [$Default]"
    if ([string]::IsNullOrWhiteSpace($answer)) { return $Default }
    return $answer.Trim()
}

function New-Password {
    $chars = [char[]]"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
    $bytes = New-Object byte[] 24
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    return -join ($bytes | ForEach-Object { $chars[$_ % $chars.Length] })
}

Write-Host "PulseStats installer" -ForegroundColor White

# ---- 1. Docker -----------------------------------------------------------------------------------------------------
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Stop-Install "Docker is not installed. Install Docker Desktop first: https://docs.docker.com/desktop/setup/install/windows-install/"
}
docker compose version *> $null
if ($LASTEXITCODE -ne 0) { Stop-Install "'docker compose' is missing: update Docker Desktop." }
docker info *> $null
if ($LASTEXITCODE -ne 0) { Stop-Install "Docker is installed but not running: start Docker Desktop and wait until it says it is running." }
Write-Step "Docker is ready"

# ---- 2. the compose files: here already in a checkout --------------------------------------------------------------
foreach ($name in "docker-compose.yml", "docker-compose.external-db.yml", ".env.example") {
    if (Test-Path $name) { continue }
    try {
        Invoke-WebRequest -Uri "$FilesUrl/$name" -OutFile "$name.part" -UseBasicParsing
    } catch {
        Stop-Install "could not download $FilesUrl/$name"
    }
    Move-Item "$name.part" $name
    Write-Step "downloaded $name"
}
if ($Build -and -not (Test-Path Dockerfile)) { Stop-Install "-Build needs the code: git clone https://github.com/PulseStats/PulseStats.git" }

# ---- 3. .env -------------------------------------------------------------------------------------------------------
function Get-EnvValue([string]$Key, [string]$Default) {
    $line = Get-Content .env | Where-Object { $_ -match "^$Key=" } | Select-Object -Last 1
    if (-not $line) { return $Default }
    $value = $line.Substring($Key.Length + 1)
    if ([string]::IsNullOrWhiteSpace($value)) { return $Default }
    return $value
}

# UTF-8 without a BOM: Docker Compose would read a BOM as part of the first variable's name
function Write-Env([string[]]$Lines) {
    [System.IO.File]::WriteAllLines((Join-Path $PSScriptRoot ".env"), $Lines, (New-Object System.Text.UTF8Encoding $false))
}

function Set-EnvValue([string]$Key, [string]$Value) {      # change that line of .env, or add it
    if ((Get-EnvValue $Key "") -eq $Value) { return }
    $lines = @(Get-Content .env)
    if ($lines -match "^$Key=") {
        $lines = $lines | ForEach-Object { if ($_ -match "^$Key=") { "$Key=$Value" } else { $_ } }
    } else {
        $lines += "$Key=$Value"
    }
    Write-Env $lines
    Write-Step "changed in .env: $Key=$Value"
}

$NoProxy = "'[""127.0.0.1""]'"
if ((Test-Path .env) -and (Get-Item .env -Force).Length -gt 0) {      # an empty one: start again
    Write-Step ".env exists: keeping it (your passwords stay as they are, and the ports unless you gave others)"
    if ($WebPort -ne 0) { Set-EnvValue "PULSESTATS_WEB_PORT" "$WebPort" }
    if ($GamePort -ne 0) { Set-EnvValue "PULSESTATS_PORT" "$GamePort" }
    if ($LocalOnly) {
        Set-EnvValue "PULSESTATS_WEB_BIND" "127.0.0.1"
        # what this script wrote for "no reverse proxy": there is one now (see below)
        if ((Get-EnvValue "PULSESTATS_TRUSTED_PROXIES" "") -eq $NoProxy) { Set-EnvValue "PULSESTATS_TRUSTED_PROXIES" "" }
    }
} else {
    if ($WebPort -eq 0) { $WebPort = [int](Read-Answer "Port of the website" "8080") }
    if ($GamePort -eq 0) { $GamePort = [int](Read-Answer "Port the game servers connect to" "27132") }
    $bind = "0.0.0.0"
    if ($LocalOnly) {
        $bind = "127.0.0.1"
    } elseif ((Read-Answer "Will a reverse proxy (IIS, nginx, Caddy...) on this machine serve the website over HTTPS? y/N" "n") -match "^[yY]") {
        $bind = "127.0.0.1"
    }
    $values = @{
        "PULSESTATS_DB_PASSWORD"        = (New-Password)
        "MYSQL_ROOT_PASSWORD"           = (New-Password)
        "PULSESTATS_WEB_ADMIN_PASSWORD" = (New-Password)
        "PULSESTATS_WEB_PORT"           = "$WebPort"
        "PULSESTATS_WEB_BIND"           = $bind
        "PULSESTATS_PORT"               = "$GamePort"
    }
    # no reverse proxy in front: believe nobody's X-Forwarded-For (on Docker Desktop every client comes from the
    # gateway of the compose network, which the compose default trusts for a proxy on this machine)
    if ($bind -ne "127.0.0.1") { $values["PULSESTATS_TRUSTED_PROXIES"] = $NoProxy }
    $lines = Get-Content .env.example | ForEach-Object {
        $line = $_
        foreach ($key in $values.Keys) {
            if ($line -match "^$key=") { $line = "$key=$($values[$key])" }
        }
        $line
    }
    Write-Env $lines
    Write-Step "wrote .env with random passwords (keep it safe, never commit it)"
}

$WebPort = Get-EnvValue "PULSESTATS_WEB_PORT" "8080"
$GamePort = Get-EnvValue "PULSESTATS_PORT" "27132"
$AdminPassword = Get-EnvValue "PULSESTATS_WEB_ADMIN_PASSWORD" ""
New-Item -ItemType Directory -Force -Path geoip | Out-Null

# ---- 4. download (or build) and start ------------------------------------------------------------------------------
# no -f: COMPOSE_FILE in .env picks docker-compose.external-db.yml for a MySQL of your own
if ($Build -and (Get-EnvValue "PULSESTATS_IMAGE" "") -ne $LocalImage) {
    # kept in .env, so the next run builds again instead of replacing your code with the release
    [System.IO.File]::AppendAllText((Join-Path $PSScriptRoot ".env"), "`nPULSESTATS_IMAGE=$LocalImage`n")
}
if ((Get-EnvValue "PULSESTATS_IMAGE" "") -eq $LocalImage) {
    Write-Step "building the image from this folder (a few minutes the first time)"
    docker compose build pulsestats
    if ($LASTEXITCODE -ne 0) { Stop-Install "the image could not be built (see above)" }
} else {
    Write-Step "downloading PulseStats"
    docker compose pull pulsestats
    if ($LASTEXITCODE -ne 0) { Stop-Install "the image could not be downloaded. Try again, or build it here: .\install.ps1 -Build (needs the repository)" }
}
Write-Step "starting"
docker compose up -d --no-build
if ($LASTEXITCODE -ne 0) { Stop-Install "docker compose failed (see above)" }

# ---- 5. wait until the website answers -----------------------------------------------------------------------------
Write-Step "waiting for PulseStats to come up"
$ready = $false
for ($i = 0; $i -lt 90; $i++) {
    try {
        Invoke-WebRequest -Uri "http://127.0.0.1:$WebPort/api/health" -UseBasicParsing -TimeoutSec 3 | Out-Null
        $ready = $true
        break
    } catch {
        Start-Sleep -Seconds 2
    }
}
if (-not $ready) {
    Write-Warn "PulseStats did not answer within 3 minutes. Its logs:"
    docker compose logs --tail 40 pulsestats
    Stop-Install "see https://pulsestats.github.io/PulseStats-docs/help/troubleshooting/"
}

Write-Host ""
Write-Host "PulseStats is running." -ForegroundColor Green
Write-Host ""
Write-Host "  Website        http://localhost:$WebPort"
if ($AdminPassword) {
    Write-Host "  Sign in        admin / $AdminPassword   (change it after signing in)"
} else {
    Write-Host "  Sign in        admin / the generated password: docker compose exec pulsestats cat /app/updates/admin-password.txt"
}
Write-Host "  Game servers   connect to <this machine's IP>:$GamePort"
Write-Host ""
Write-Host "  Next:"
Write-Host "    1. Sign in, open Games: New game, then + Server on that game (copy its token: it is shown once)."
Write-Host "    2. On the server's page: Load a pack, the one of your game (css_default, source_default...)."
Write-Host "    3. Settings > PulseStats.WhitelistedIPs: add the game server's public IP, then: docker compose restart pulsestats"
Write-Host "    4. Install the SourceMod plugins on the game server and set sm_pulsestats_host / _port / _token."
Write-Host ""
Write-Host "  Every step explained: https://pulsestats.github.io/PulseStats-docs/getting-started/first-server/"
Write-Host "  Logs: docker compose logs -f pulsestats     Stop: docker compose down     Upgrade: .\install.ps1"
