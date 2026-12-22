<#
Starts the whole project in Docker and opens a password-protected public link.

  .\scripts\share_demo.ps1         start everything and print the link + password
  .\scripts\share_demo.ps1 -Stop   close the public link (the app keeps running on this PC)

The link and the password are new every time.
#>
param([switch]$Stop)

$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)

function Close-Tunnel {
    docker compose --profile tunnel rm --stop --force tunnel
    if ($LASTEXITCODE -ne 0) { throw 'Could not stop the tunnel. Quit Docker Desktop to be sure the link is closed.' }
}

function Get-HttpStatus([string]$Url, [string]$Login) {
    $curlArgs = @('-s', '-o', 'NUL', '-w', '%{http_code}', '--max-time', '20')
    if ($Login) { $curlArgs += @('-u', $Login) }
    return (& curl.exe @curlArgs $Url)
}

docker info --format '{{.ServerVersion}}' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Docker is not running. Open Docker Desktop, wait until it says "running", then try again.' }

Close-Tunnel
if ($Stop) { Write-Host 'Public link closed.' -ForegroundColor Green; return }

# New random password, stored only as a salted hash that nginx can check.
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
$bytes = New-Object byte[] 12; $rng.GetBytes($bytes)
$password = [BitConverter]::ToString($bytes).Replace('-', '').ToLower()
$salt = New-Object byte[] 8; $rng.GetBytes($salt)
$digest = [Security.Cryptography.SHA1]::Create().ComputeHash([Text.Encoding]::ASCII.GetBytes($password) + $salt)
New-Item -ItemType Directory -Force '.tunnel' | Out-Null
[IO.File]::WriteAllText((Join-Path (Get-Location) '.tunnel\htpasswd'), 'demo:{SSHA}' + [Convert]::ToBase64String($digest + $salt) + "`n")

Write-Host 'Starting the app (the first time takes several minutes)...'
docker compose up -d --build
if ($LASTEXITCODE -ne 0) { throw 'Docker could not start the app. See the messages above.' }

$api = 'http://localhost:3000/api/v1/health'
for ($i = 0; $i -lt 60 -and (Get-HttpStatus $api) -ne '200'; $i++) { Start-Sleep 2 }
if ((Get-HttpStatus $api) -ne '200') { throw 'The app did not become ready. Run: docker compose logs backend' }

docker compose --profile tunnel up -d --no-deps tunnel
if ($LASTEXITCODE -ne 0) { throw 'Could not start the Cloudflare tunnel.' }

$url = $null
for ($i = 0; $i -lt 30 -and -not $url; $i++) {
    Start-Sleep 2
    # cloudflared logs to stderr; cmd merges it so PowerShell 5.1 does not treat it as an error.
    $log = (cmd /c 'docker logs personal_ai_twin_tunnel 2>&1') -join "`n"
    if ($log -match 'https://[a-z0-9]+(-[a-z0-9]+)+\.trycloudflare\.com') { $url = $Matches[0] }
}
if (-not $url) { Close-Tunnel; throw 'Cloudflare did not give a link. Check your internet and try again.' }

# Cloudflare can take 2-20 minutes to publish a new name (cloudflared issue #1835).
# Ask public DNS first: looking it up locally too early makes this PC remember "not found".
$hostName = ([Uri]$url).Host
Write-Host "Cloudflare is preparing the link. This is usually a few minutes, sometimes 20..."
$published = $false
for ($i = 0; $i -lt 150 -and -not $published; $i++) {
    $answer = (& curl.exe -s --max-time 10 "https://dns.google/resolve?name=$hostName&type=A") -join ''
    $published = $answer -match '"Answer"'
    if (-not $published) { Start-Sleep 10 }
}
if (-not $published) { Close-Tunnel; throw 'Cloudflare did not publish the link within 25 minutes, so it was closed. Try again later.' }

# Only hand out the link after proving that it asks for the password.
$status = ''
for ($i = 0; $i -lt 90; $i++) {
    $status = Get-HttpStatus "$url/api/v1/health"
    if ($status -in '200', '401') { break }
    Start-Sleep 2
}
if ($status -eq '200') { Close-Tunnel; throw 'The link opened without a password, so it was closed.' }
if ($status -ne '401') {
    Close-Tunnel
    throw "The link could not be checked (last answer: $status), so it was closed. Try again."
}
$withLogin = Get-HttpStatus "$url/api/v1/health" "demo:$password"
if ($withLogin -ne '200') { Close-Tunnel; throw "The password did not work on the link (answer: $withLogin), so it was closed. Try again." }

Write-Host ''
Write-Host "  Link:      $url" -ForegroundColor Green
Write-Host '  User:      demo'
Write-Host "  Password:  $password"
Write-Host ''
Write-Host 'Anyone with this password can read your synced emails and calendar.' -ForegroundColor Yellow
Write-Host 'Close the link when you finish:  .\scripts\share_demo.ps1 -Stop'
