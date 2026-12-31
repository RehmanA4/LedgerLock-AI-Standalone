# Deployment and verification

## Render Free demo

The root [Blueprint](../render.yaml) creates one Free Docker web service, uses `/readyz`, disables automatic redeploy, and declares no disk or additional resource. Render sets `PORT` and terminates HTTPS. The image binds in the container and uses the exact `RENDER_EXTERNAL_HOSTNAME` as its default trusted host. The protected operator flag, `LEDGERLOCK_ENABLE_LIVE`, is managed in the service's Environment settings. For a new Blueprint, enter `0` unless you have configured operator access. Subsequent Blueprint syncs ignore this flag. [Render Free restrictions](https://render.com/docs/free) · [Render Blueprint environment variables](https://render.com/docs/blueprint-spec#prompting-for-secret-values)

1. Connect a repository containing this project to the [Render Dashboard](https://dashboard.render.com/) and create a Blueprint from `render.yaml`. On the review screen, verify the plan is **Free** and only one web service is proposed.
2. If configuring it manually, select **Docker**, **Free**, and the repository's `main` branch. Set `LEDGERLOCK_BUILD_TARGET=render-free` and `LEDGERLOCK_ENABLE_LIVE=0`, leave the Docker command and disk unset, set `/readyz` as the health path, and turn automatic deploys off. Add `LEDGERLOCK_ALLOWED_HOSTS` only for an exact hostname override, including any custom domain used for health checks.
3. Wait for the service to be live. Paste the actual assigned HTTPS origin into the commands and confirm the public capabilities. Run the three deterministic fixtures in a fresh browser session.

```powershell
$App = 'https://ACTUAL-HOST.onrender.com'
if ((Invoke-RestMethod "$App/healthz").status -ne 'ok') { throw 'Health probe failed' }
if ((Invoke-RestMethod "$App/readyz").status -ne 'ready') { throw 'Service is not ready' }
if ((Invoke-RestMethod "$App/api/capabilities").live_ai -ne $false) { throw 'Public demo must use deterministic mode' }
```

Render Free can sleep after 15 minutes of inactivity. Cold starts can take about a minute. Instance replacement can discard SQLite, including reviews, sessions, and the app's local live quota. Start a new case if your session expires or the instance loses its database. Keep live execution disabled on public demo instances to avoid provider charges. A free service still has workspace build and bandwidth allowances. [Render cold starts and cost limits](https://render.com/docs/free)

## Persistent production

The default image requires `/var/data` at startup and drops to UID/GID `10001`. Mount durable storage for `/var/data/ledgerlock/investigations.sqlite`. Use a single instance and worker. The optional [persistent Render Blueprint](../deploy/render-persistent.yaml) provisions a paid service and disk.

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

Store the digest as `LEDGERLOCK_OPERATOR_CODE_SHA256` and then set `LEDGERLOCK_ENABLE_LIVE=1`. Share the private invite only with authorized operators. Operators sign in at `/operator` over HTTPS and then open the dashboard. Live execution requires both the operator cookie and an owned case session. Provider usage is subject to your account terms. [NVIDIA NIM API](https://docs.api.nvidia.com/nim/reference/llm-apis)

If the existing Render Free service returns 404 at `/operator`, verify its provider and operator secrets remain configured. In **Environment**, set `LEDGERLOCK_ENABLE_LIVE=1`, keep `LEDGERLOCK_ENABLE_PUBLIC_DEMO=0`, and select **Save and deploy**. After `/readyz` returns ready, open `/operator` and sign in privately. The signed-in browser should receive `{"live_ai":true}` from `/api/capabilities`. [Render environment settings](https://render.com/docs/configure-environment-variables)

## Public Live AI demo on Render

Public Live AI is off by default. It requires the production Docker target and a persistent disk so the rolling request budget survives redeploys and restarts. The Render Free entry point refuses to start with public Live AI enabled because replacing its ephemeral database would reset the budget. Keep `LEDGERLOCK_ENABLE_PUBLIC_DEMO=0` on the Free service. The deterministic demo and optional protected operator mode still work there.

1. When a paid deployment has been approved, use a single Render Docker web service with a disk mounted at `/var/data`. The [persistent Blueprint](../deploy/render-persistent.yaml) defines these resources and uses `/readyz` as its health path. Keep the image's default startup command.
2. In the service's **Environment** tab, configure the following. Put the provider credential in Render's secret settings and keep it out of the Blueprint. Leave the existing operator flag and digest as configured. Public access uses a separate flag and does not require operator credentials.

   | Variable | Value |
   | --- | --- |
   | `LEDGERLOCK_BUILD_TARGET` | `production` |
   | `LEDGERLOCK_DB` | `/var/data/ledgerlock/investigations.sqlite` |
   | `LEDGERLOCK_ALLOWED_HOSTS` | Exact deployed hostname, for example `ledgerlock-ai-persistent.onrender.com`. Use the actual assigned hostname with no scheme or port. |
   | `LEDGERLOCK_ENABLE_PUBLIC_DEMO` | `1` |
   | `LEDGERLOCK_PUBLIC_DEMO_DAILY_REQUEST_BUDGET` | `120` provider attempts per rolling 24 hours across public browsers. Accepted range is 1–1,000. |
   | `LEDGERLOCK_PROVIDER_URL` | `https://integrate.api.nvidia.com/v1/` |
   | `LEDGERLOCK_PROVIDER_MODEL` | `nvidia/nemotron-3.5-lightning-30b-a3b` |
   | `LEDGERLOCK_PROVIDER_API_KEY` | NVIDIA credential supplied privately |
   | `LEDGERLOCK_PROVIDER_TIMEOUT_S`, `LEDGERLOCK_RUN_TIMEOUT_S` | `60`, `300` |
   | `LEDGERLOCK_MAX_OUTPUT_TOKENS`, `LEDGERLOCK_NVIDIA_REASONING_BUDGET` | `4096`, `1024` |
   | `LEDGERLOCK_MAX_RETRIES`, `LEDGERLOCK_MAX_MODEL_CALLS`, `LEDGERLOCK_MAX_STEPS`, `LEDGERLOCK_MAX_TOOL_CALLS` | `1`, `24`, `28`, `36` |

3. Use **Save, rebuild, and deploy** for the first deploy of code containing this feature or if changing the Docker build target. For later runtime-only settings, use **Save and deploy**. The Blueprint keeps the public flag at `0`, so check the service setting after any Blueprint sync. [Render environment settings](https://render.com/docs/configure-environment-variables)
4. Confirm `GET /readyz` returns `{"status":"ready"}`. Open the HTTPS dashboard in a fresh browser session. Choose **Public Live AI demo** and run a synthetic scenario. Verify the timeline shows live model requests and the allowance goes from two to one. Run a second scenario and confirm the selector disables the option at zero. The protected **Live AI** mode still requires operator sign-in.

Each admitted public investigation uses one of the browser's two runs, including cases that end with a provider failure. Duplicate submissions return the existing case without consuming a second run. Every outbound model attempt, including retries, consumes one global request. The global budget does not include protected operator requests, which retain their existing quotas. The live execution slot is shared with protected operators, and the public demo is subject to provider account terms. To turn it off, set `LEDGERLOCK_ENABLE_PUBLIC_DEMO=0` and redeploy.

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
