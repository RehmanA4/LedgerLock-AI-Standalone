# LedgerLock AI

<img src="src/ledgerlock/static/shield.svg" width="64" align="right" alt="LedgerLock AI shield">

LedgerLock AI is a standalone, AI-powered financial fraud investigation platform for tracing suspicious beneficiary changes across invoices and suppliers. It brings source records, evidence-backed findings, relationship graphs, and human review into a single case workspace.

[Hosted demo](https://ledgerlock-ai-free.onrender.com) · [Quickstart](#quickstart) · [Investigation guide](docs/INVESTIGATION_GUIDE.md) · [Architecture](docs/ARCHITECTURE.md) · [Security](docs/SECURITY.md) · [Deployment](docs/DEPLOYMENT.md)

![LedgerLock AI investigation graph showing invoices from two suppliers linked to a shared, unverified beneficiary](docs/screenshots/network.png)

## Scope

LedgerLock helps accounts payable teams, finance operations analysts, and fraud reviewers evaluate whether beneficiary changes across suppliers merit follow-up. A shared account can arise from a legitimate payment arrangement. The investigator checks relevant records and keeps observed relationships separate from inferred ones.

The current application uses bundled synthetic invoices, supplier records, payment history, and communications. Verification outcomes are simulated. The platform has no payment execution, external messaging, or supplier identity verification capability.

## Quickstart

Use Python 3.12 and [uv](https://docs.astral.sh/uv/). From the repository root:

```console
uv sync --locked
uv run --locked uvicorn ledgerlock.api:create_app --factory --host 127.0.0.1 --port 8157 --no-proxy-headers
```

Open [the local dashboard](http://127.0.0.1:8157/). Select **Deterministic demo**, choose a scenario, and click **Run investigation**. Start with the coordinated scenario and select the highlighted beneficiary to inspect its supporting records.

Run the complete automated suite with `uv run --locked pytest`. The [deployment guide](docs/DEPLOYMENT.md#local-render-image-and-browser-verification) also covers the optional browser smoke test.

## Investigation workflow

1. **Start a case.** Select a scenario and execution mode. The investigator reads related invoices, suppliers, account history, communications, and documented payment arrangements through scoped tools.
2. **Inspect relationships.** The graph distinguishes observed relationships from inferred connections. Select an entity or relationship to inspect supporting evidence.
3. **Review findings.** The Evidence Explorer shows original records and derived findings with case-local references. The server validates proposed findings before saving them. The timeline records tool activity and progress.
4. **Record the review.** When case evidence supports human follow-up, the investigator can create a verification task. A reviewer can record a simulated outcome and inspect the audit trail.

```mermaid
flowchart LR
    Case["Synthetic case"] --> Mode{"Execution mode"}
    Mode -->|Deterministic| Script["Fixture-driven sequence"]
    Mode -->|Protected live| Model["Model selects scoped tools"]
    Script --> Tools["Server validates and executes calls"]
    Model --> Tools
    Tools --> Evidence["Collect and correlate case evidence"]
    Evidence --> Findings["Validate and save supported findings"]
    Findings --> Review["Simulated verification when warranted"]
```

See the [investigation guide](docs/INVESTIGATION_GUIDE.md) for a walkthrough, screenshots, and the mobile dashboard.

## Execution modes

| Mode | How it works | Access |
| --- | --- | --- |
| Deterministic demo | A reproducible sequence investigates one of the bundled scenarios. | Public. No operator sign-in or model credential required. |
| Live AI | A configured model adaptively selects the next tool. The server enforces tool permissions, case ownership, request budgets, and deadlines. | Hosted operators sign in over HTTPS at `/operator` using a private invite. The model credential stays on the server. |
| Public Live AI demo | The same investigator uses predefined synthetic scenarios, two runs per browser session, and a shared daily provider-request budget. | Optional on persistent deployments. Disabled by default. |

NVIDIA Nemotron 3.5 Lightning has been exercised through NVIDIA NIM using the OpenAI-compatible provider adapter. See the [protected live setup](docs/DEPLOYMENT.md#protected-live-ai) for configuration and the authenticated smoke command.

See [public Live AI deployment](docs/DEPLOYMENT.md#public-live-ai-demo-on-render) for the persistent-storage requirements and Render settings.

The [Render Free demo](https://ledgerlock-ai-free.onrender.com) exposes all three deterministic scenarios. Authenticated operators can use Live AI when the host has configured a model provider. Anonymous visitor Live AI remains disabled because Render Free can erase the database that enforces its daily request budget.

### Run Live AI locally

After `uv sync --locked`, use a private PowerShell terminal. Enter the NVIDIA key through the hidden prompt and keep the development server bound to loopback.

```powershell
$env:LEDGERLOCK_ENABLE_LIVE = '1'
$env:LEDGERLOCK_ENABLE_PUBLIC_DEMO = '0'
$env:LEDGERLOCK_PROVIDER_URL = 'https://integrate.api.nvidia.com/v1/'
$env:LEDGERLOCK_PROVIDER_MODEL = 'nvidia/nemotron-3.5-lightning-30b-a3b'
$env:LEDGERLOCK_PROVIDER_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'NVIDIA API key' -AsSecureString)).Password
$env:LEDGERLOCK_PROVIDER_TIMEOUT_S = '60'
$env:LEDGERLOCK_RUN_TIMEOUT_S = '300'
$env:LEDGERLOCK_MAX_OUTPUT_TOKENS = '4096'
$env:LEDGERLOCK_NVIDIA_REASONING_BUDGET = '1024'
uv run --locked uvicorn ledgerlock.api:create_app --factory --host 127.0.0.1 --port 8157 --no-proxy-headers
```

Open the [local dashboard](http://127.0.0.1:8157/), choose **Live AI**, and run one synthetic scenario. Confirm the run shows the model name, successful model responses in the timeline, and a completed case outcome. Stop the server and close the private terminal when finished.

## Scenario outcomes

| Synthetic scenario | Deterministic outcome | Evidence records | Findings | Verification tasks |
| --- | --- | ---: | ---: | ---: |
| A · Coordinated beneficiary changes | Potential coordination. Human review required. | 12 | 6 | 1 |
| B · Documented shared arrangement | An approved arrangement explains the shared beneficiary. | 9 | 2 | 0 |
| C · Inconclusive beneficiary change | The change remains unresolved. Human review required. | 6 | 3 | 1 |

## Architecture and deployment

A FastAPI service serves the static dashboard and investigation API. SQLite stores owned cases, evidence, events, and reviews. The browser uses standard HTML, CSS, JavaScript, and SVG. The [architecture guide](docs/ARCHITECTURE.md) describes the components and HTTP routes.

- **Persistent Docker deployment.** Use a single instance with a mounted data volume and HTTPS. Follow the [persistent deployment instructions](docs/DEPLOYMENT.md#persistent-production).
- **Render Free demo.** The hosted demo uses ephemeral SQLite. Expect a cold start after idle periods. Instance replacement can discard cases, reviews, sessions, and local live-use quotas. See the [Render Free deployment instructions](docs/DEPLOYMENT.md#render-free-demo).

## Verification

All 77 standalone regression tests passed. The suite covers case workflows, evidence validation, provider tool calling with mocked transport, operator authorization, public Live AI limits, and deployment configuration. Browser smoke checks passed for all three deterministic scenarios. A local HTTPS browser check also verified public run limits and provider failure handling with a mocked provider.

In a previously reported authenticated hosted run, NVIDIA Nemotron completed an investigation in **74.7 seconds** with **12 evidence records, 6 findings, 2 suppliers, and 1 human verification task**. Local deterministic Docker smoke tests measured peaks of **99.83 MiB** for the Render Free image and **56.14 MiB** for the persistent image. These are individual measurements under the documented test conditions. See the [deployment verification notes](docs/DEPLOYMENT.md#local-render-image-and-browser-verification).

## License and development history

LedgerLock AI was developed by **Mohammad Abdul Rehman** and is distributed under the [MIT license](LICENSE). The original Countersign copyright notice is retained. See [Attribution](ATTRIBUTION.md) for project history, the upstream commit, inherited components, and original contributions.
