<#
Deploy Personal AI Twin to Google Cloud (lean setup).

  Cloud Run      one service: FastAPI backend + React dashboard
  Cloud SQL      smallest Postgres 16 instance (db-f1-micro) for your data
  Secret Manager API keys from your local .env (never baked into the image)

Redis is skipped: the app falls back to in-memory locks. max-instances is 1
because live call sessions are kept in memory.

By default the service is PRIVATE (your Gmail/Calendar data is behind it and
the app has no login of its own). Open it through the proxy:
    gcloud run services proxy personal-ai-twin --region <region> --port 8080
then browse http://localhost:8080. Pass -Public only if you need Twilio
webhooks to reach it, and understand anyone with the URL can then use it.

Prerequisites: Google Cloud CLI installed, `gcloud auth login` done, and a
project with billing enabled.

Usage:
    .\scripts\deploy_gcp.ps1 -ProjectId my-project-id
    .\scripts\deploy_gcp.ps1 -ProjectId my-project-id -Region asia-south1 -Public
#>
param(
    [Parameter(Mandatory = $true)][string]$ProjectId,
    [string]$Region = "asia-south1",
    [string]$Service = "personal-ai-twin",
    [string]$SqlInstance = "personal-ai-twin-db",
    [switch]$Public
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

function Invoke-Gcloud {
    # Run gcloud and stop the script if it fails
    & gcloud @args
    if ($LASTEXITCODE -ne 0) { throw "gcloud $($args -join ' ') failed" }
}

function Read-DotEnv([string]$Path) {
    # Parse KEY=VALUE lines from .env (ignores comments and blank lines, strips quotes)
    $values = @{}
    foreach ($line in Get-Content $Path) {
        if ($line -match '^\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$') {
            $values[$Matches[1]] = $Matches[2].Trim('"').Trim("'")
        }
    }
    return $values
}

function Set-Secret([string]$Name, [string]$Value) {
    # Create the secret on first run, otherwise add a new version
    $tmp = New-TemporaryFile
    try {
        [IO.File]::WriteAllText($tmp, $Value)   # no trailing newline
        & gcloud secrets describe $Name --project $ProjectId 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) {
            Invoke-Gcloud secrets versions add $Name --data-file $tmp --project $ProjectId
        } else {
            Invoke-Gcloud secrets create $Name --data-file $tmp --replication-policy automatic --project $ProjectId
        }
    } finally {
        Remove-Item $tmp -Force
    }
}

Write-Host "==> Using project $ProjectId in $Region"
Invoke-Gcloud config set project $ProjectId

Write-Host "==> Enabling APIs (first run takes a minute)"
Invoke-Gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com `
    secretmanager.googleapis.com sqladmin.googleapis.com

# ---------------------------------------------------------------- Cloud SQL
Write-Host "==> Cloud SQL instance $SqlInstance"
& gcloud sql instances describe $SqlInstance --project $ProjectId 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "    creating (takes ~5-10 minutes)..."
    Invoke-Gcloud sql instances create $SqlInstance --database-version POSTGRES_16 `
        --tier db-f1-micro --edition enterprise --region $Region --storage-size 10GB
    Invoke-Gcloud sql databases create personal_ai_twin --instance $SqlInstance
}

# A fresh DB password each run keeps the secret and the SQL user in step
$DbPassword = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 32 | ForEach-Object { [char]$_ })
& gcloud sql users describe app --instance $SqlInstance --project $ProjectId 2>$null | Out-Null
if ($LASTEXITCODE -eq 0) {
    Invoke-Gcloud sql users set-password app --instance $SqlInstance --password $DbPassword
} else {
    Invoke-Gcloud sql users create app --instance $SqlInstance --password $DbPassword
}
$Connection = "${ProjectId}:${Region}:${SqlInstance}"
$Socket = "/cloudsql/$Connection"

# ---------------------------------------------------------- Secret Manager
Write-Host "==> Uploading secrets from .env to Secret Manager"
$envValues = Read-DotEnv (Join-Path $RepoRoot ".env")
$SecretKeys = @(
    "SECRET_KEY", "TOKEN_ENCRYPTION_KEY", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET",
    "GEMINI_API_KEY", "DEEPGRAM_API_KEY", "CARTESIA_API_KEY",
    "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN"
)
$secretMappings = @()
foreach ($key in $SecretKeys) {
    if ($envValues[$key]) {
        Set-Secret $key $envValues[$key]
        $secretMappings += "$key=${key}:latest"
    } else {
        Write-Host "    (skipping ${key}: not set in .env)"
    }
}
Set-Secret "DATABASE_URL" "postgresql+asyncpg://app:$DbPassword@/personal_ai_twin?host=$Socket"
Set-Secret "DATABASE_SYNC_URL" "postgresql+psycopg2://app:$DbPassword@/personal_ai_twin?host=$Socket"
$secretMappings += "DATABASE_URL=DATABASE_URL:latest", "DATABASE_SYNC_URL=DATABASE_SYNC_URL:latest"

# Cloud Run runs as the default compute service account; let it read the secrets
$ProjectNumber = (& gcloud projects describe $ProjectId --format "value(projectNumber)")
$RunAccount = "$ProjectNumber-compute@developer.gserviceaccount.com"
Invoke-Gcloud projects add-iam-policy-binding $ProjectId --member "serviceAccount:$RunAccount" `
    --role roles/secretmanager.secretAccessor --condition None --quiet | Out-Null
Invoke-Gcloud projects add-iam-policy-binding $ProjectId --member "serviceAccount:$RunAccount" `
    --role roles/cloudsql.client --condition None --quiet | Out-Null

# ---------------------------------------------------------------- Cloud Run
# Private mode is used through `gcloud run services proxy` on localhost:8080,
# so Google sign-in must come back to that address.
$plainVars = @(
    "APP_ENV=production", "DEBUG=False",
    "OWNER_NAME=$($envValues['OWNER_NAME'])", "OWNER_EMAIL=$($envValues['OWNER_EMAIL'])",
    "OWNER_PHONE=$($envValues['OWNER_PHONE'])", "LIVEKIT_URL=$($envValues['LIVEKIT_URL'])"
)
if (-not $Public) {
    $plainVars += "FRONTEND_URL=http://localhost:8080", "GOOGLE_REDIRECT_URI=http://localhost:8080/auth/google/callback"
}
$access = if ($Public) { "--allow-unauthenticated" } else { "--no-allow-unauthenticated" }

Write-Host "==> Building with Cloud Build and deploying $Service (takes a few minutes)"
Invoke-Gcloud run deploy $Service --source . --region $Region $access `
    --max-instances 1 --memory 1Gi --timeout 3600 `
    --add-cloudsql-instances $Connection `
    --set-env-vars ($plainVars -join ",") `
    --set-secrets ($secretMappings -join ",")

$Url = (& gcloud run services describe $Service --region $Region --format "value(status.url)")

if ($Public) {
    # Public mode: Google sign-in returns straight to the Cloud Run URL
    Invoke-Gcloud run services update $Service --region $Region `
        --update-env-vars "FRONTEND_URL=$Url,GOOGLE_REDIRECT_URI=$Url/auth/google/callback"
    $RedirectUri = "$Url/auth/google/callback"
    $OpenAt = $Url
} else {
    $RedirectUri = "http://localhost:8080/auth/google/callback"
    $OpenAt = "run: gcloud run services proxy $Service --region $Region --port 8080  then open http://localhost:8080"
}

Write-Host ""
Write-Host "Deployed: $Url"
Write-Host "Open the dashboard: $OpenAt"
Write-Host "In Google Cloud Console > APIs & Services > Credentials, add this Authorized redirect URI"
Write-Host "to your OAuth client, then click 'Connect Google' in Settings once: $RedirectUri"
