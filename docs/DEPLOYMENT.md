# Deployment and verification

## Render Free submission

Use a payment-method-free Render workspace for the ₹0 submission. The root [Blueprint](../render.yaml) creates one Free Docker web service, uses `/readyz`, disables automatic redeploy, and declares no disk or additional resource. Render sets `PORT` and terminates HTTPS. The image binds in the container and uses the exact `RENDER_EXTERNAL_HOSTNAME` as its default trusted host. [Render Free restrictions](https://render.com/docs/free)

1. Publish the branch to your own repository using the instructions below. Connect that repository to the [Render Dashboard](https://dashboard.render.com/) and create a Blueprint from `render.yaml`. On the review screen, verify the plan is **Free** and only one web service is proposed.
2. If configuring it manually, select **Docker**, **Free**, and the repository's `main` branch. Set `LEDGERLOCK_BUILD_TARGET=render-free` and `LEDGERLOCK_ENABLE_LIVE=0`, leave the Docker command and disk unset, set `/readyz` as the health path, and turn automatic deploys off. Add `LEDGERLOCK_ALLOWED_HOSTS` only for an exact hostname override, including any custom domain used for health checks.
3. Wait for the service to be live. Paste the actual assigned HTTPS origin into the commands and confirm the public capabilities. Run the three deterministic fixtures in a fresh browser session.

```powershell
$App = 'https://ACTUAL-HOST.onrender.com'
if ((Invoke-RestMethod "$App/healthz").status -ne 'ok') { throw 'Health probe failed' }
if ((Invoke-RestMethod "$App/readyz").status -ne 'ready') { throw 'Service is not ready' }
if ((Invoke-RestMethod "$App/api/capabilities").live_ai -ne $false) { throw 'Live must be off for judges' }
```

Render Free can sleep after 15 minutes of inactivity. Cold starts can take about a minute. Instance replacement can discard SQLite, including reviews, sessions, and the app's local live quota. Start a new case if the judge session expires or an ephemeral instance disappears. Keep live disabled to avoid provider charges. A free service still has workspace build and bandwidth allowances. [Render cold starts and cost limits](https://render.com/docs/free)

## Persistent production

The default image requires `/var/data` at startup and drops to UID/GID `10001`. Mount durable storage for `/var/data/ledgerlock/investigations.sqlite`. Use a single instance and worker. The optional [persistent Blueprint](../deploy/render-persistent.yaml) is for an approved paid deployment. It is outside the ₹0 submission.

```powershell
docker build --load --tag ledgerlock-ai:production .
docker volume create ledgerlock-local
docker run --rm -p 127.0.0.1:10000:10000 -e LEDGERLOCK_ALLOWED_HOSTS=localhost `
  -v ledgerlock-local:/var/data ledgerlock-ai:production
```

In a separate terminal, verify `curl.exe --fail http://localhost:10000/readyz`. Put production behind HTTPS for browser writes. For local interactive testing use the development command in the [README](../README.md).

## Protected live AI

Live execution requires an authorized provider key. For a standalone authenticated smoke run, set process variables in a private terminal. Keep the NVIDIA API key out of source control and command-line arguments.

```powershell
$env:LEDGERLOCK_PROVIDER_URL = 'https://integrate.api.nvidia.com/v1/'
$env:LEDGERLOCK_PROVIDER_MODEL = 'nvidia/nemotron-3.5-lightning-30b-a3b'
$env:LEDGERLOCK_PROVIDER_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'NVIDIA API key' -AsSecureString)).Password
$env:LEDGERLOCK_MAX_OUTPUT_TOKENS = '4096'
$env:LEDGERLOCK_NVIDIA_REASONING_BUDGET = '1024'
$env:LEDGERLOCK_PROVIDER_TIMEOUT_S = '60'
$env:LEDGERLOCK_RUN_TIMEOUT_S = '300'
uv run --locked python -m ledgerlock.provider_smoke --investigation-only --scenario coordinated
```

For hosted operator access, set those variables in the hosting settings, put the provider key in the runtime secret settings, and create a private code and its digest locally:

```powershell
uv run --locked python -c 'import hashlib,secrets; code=secrets.token_urlsafe(32); print("Operator code",code); print("Digest",hashlib.sha256(code.encode()).hexdigest())'
```

Store the digest as `LEDGERLOCK_OPERATOR_CODE_SHA256` and then set `LEDGERLOCK_ENABLE_LIVE=1`. Share only the private invite with authorized judges. They sign in at `/operator` over HTTPS and then open the dashboard. The operator cookie does not replace case ownership. The provider is charged according to your own account terms. [NVIDIA NIM API](https://docs.api.nvidia.com/nim/reference/llm-apis)

## Local Render image and browser verification

```powershell
docker build --load --build-arg LEDGERLOCK_BUILD_TARGET=render-free --tag ledgerlock-ai:render-free .
docker run --rm --name ledgerlock-free-local --memory 512m --memory-swap 512m --cpus 0.1 `
  -p 127.0.0.1:10000:10000 -e LEDGERLOCK_ALLOWED_HOSTS=localhost ledgerlock-ai:render-free
```

Use `curl.exe --fail http://localhost:10000/readyz` and `docker exec ledgerlock-free-local cat /sys/fs/cgroup/memory.peak`. The latter returns the peak in bytes. For browser screenshots, run the local dashboard with live disabled and start Microsoft Edge with a fresh profile. The example uses Node.js 22 or later and the loopback debugging interface:

```powershell
$Edge = Join-Path ${env:ProgramFiles(x86)} 'Microsoft\Edge\Application\msedge.exe'
$EdgeProfile = Join-Path $PWD ('.ledgerlock\browser-' + (Get-Date -Format 'yyyyMMddHHmmss'))
Start-Process $Edge -WindowStyle Hidden -ArgumentList @('--headless=new','--remote-debugging-port=0',"`"--user-data-dir=$EdgeProfile`"",'about:blank')
# Wait for DevToolsActivePort to appear in the profile directory.
$DebugPort = Get-Content (Join-Path $EdgeProfile 'DevToolsActivePort') | Select-Object -First 1
node scripts/browser_smoke.mjs $DebugPort http://127.0.0.1:8157 docs/screenshots
```

In the standalone Docker verification, the Render Free image peaked at **99.83 MiB** under a **512 MiB** and **0.1 CPU** cap while running three serial cases and nine concurrent cases. The persistent image peaked at **56.14 MiB** in its case-and-review smoke. These are local deterministic measurements. The persistent smoke replaced the container on the same volume and retrieved its recorded review. Replacing the free container cleared its previous session.

## Publish the standalone repository

Create a new **empty public repository** in your GitHub namespace. Leave generated files unchecked to keep the verified initial commit. From the standalone directory, review the tracked files and the author recorded in that commit before publishing.

```powershell
Set-Location 'C:\Users\rubee\AI-Agent-Research\LedgerLock-Standalone'
git status --short
git log -1 --format=fuller
git remote add origin https://github.com/YOUR_GITHUB_OWNER/ledgerlock-ai.git
git remote get-url origin
git push -u origin main
```

If `origin` already exists, verify it points to the new repository before pushing. Never direct these commands at the existing LedgerLock repository. Retain [LICENSE](../LICENSE) and [ATTRIBUTION.md](../ATTRIBUTION.md) in the public distribution.
