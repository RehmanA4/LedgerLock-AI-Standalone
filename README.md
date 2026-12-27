<p align="center">
  <img src="src/ledgerlock/static/shield.svg" width="88" alt="LedgerLock AI shield">
</p>
<h1 align="center">LedgerLock AI</h1>
<p align="center"><strong>Trust the evidence. Not the invoice.</strong></p>
<p align="center">Autonomous financial fraud investigation · Cosmicraft Labs AI Agent Hackathon 2026</p>
<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square" alt="Python 3.12">
  <img src="https://img.shields.io/badge/FastAPI-API-009688?style=flat-square" alt="FastAPI">
  <img src="https://img.shields.io/badge/SQLite-Case%20storage-003B57?style=flat-square" alt="SQLite">
  <img src="https://img.shields.io/badge/NVIDIA-Nemotron%20via%20NIM-4A7415?style=flat-square" alt="NVIDIA Nemotron via NIM">
  <img src="https://img.shields.io/badge/Docker-Deployment-2496ED?style=flat-square" alt="Docker">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-334155?style=flat-square" alt="MIT license"></a>
</p>

<p align="center">
  <a href="#run-the-demo-locally">Run the demo</a> ·
  <a href="docs/JUDGE_GUIDE.md">Judge walkthrough</a> ·
  <a href="#verified-results">Verified results</a> ·
  <a href="docs/DEPLOYMENT.md">Deployment</a>
</p>

![LedgerLock AI graph showing two suppliers connected by a shared, unverified beneficiary account](docs/screenshots/network.png)

## Follow the beneficiary across invoices

A supplier invoice arrives with new payment instructions. The change can look routine until someone compares it with another supplier's invoice, prior payments, and the correspondence that requested it. A shared beneficiary may also be legitimate when an approved payment arrangement explains it. Accounts payable teams, finance operations analysts, and fraud reviewers need a way to trace that distinction before acting.

LedgerLock AI connects invoices, suppliers, beneficiary accounts, transaction history, communications, and arrangement records in a single case. **Its defining feature is an evidence trail for every accepted finding.** A reviewer can follow a graph relationship back to the records that support it, see which relationships are observed or inferred, and review what the investigation still needs to establish.

The hackathon demo uses synthetic records. Human verification is simulated, sends no external messages, and cannot initiate payments.

## Inside the investigation workspace

<table>
  <tr>
    <td width="50%"><strong>Evidence Explorer</strong><br>Filter collected records and review the evidence cited by each finding.<br><a href="docs/screenshots/evidence.png"><img src="docs/screenshots/evidence.png" alt="Evidence Explorer with filters and evidence-backed findings"></a></td>
    <td width="50%"><strong>Source record</strong><br>Inspect the original record and its evidence reference in context.<br><a href="docs/screenshots/source-record.png"><img src="docs/screenshots/source-record.png" alt="Source record drawer showing the invoice and its evidence reference"></a></td>
  </tr>
  <tr>
    <td><strong>Run Timeline</strong><br>See recorded tool calls, validation events, and case progress.<br><a href="docs/screenshots/timeline.png"><img src="docs/screenshots/timeline.png" alt="Deterministic agent timeline showing recorded tool activity"></a></td>
    <td><strong>Human Verification</strong><br>Review a supported task and record a simulated outcome.<br><a href="docs/screenshots/verification.png"><img src="docs/screenshots/verification.png" alt="Verification pane showing a pending simulated supplier verification"></a></td>
  </tr>
</table>

<details>
<summary>Mobile dashboard preview</summary>
<br>
<img src="docs/screenshots/mobile.png" width="320" alt="Mobile LedgerLock dashboard showing the inconclusive investigation">
</details>

## How the autonomous investigation works

```mermaid
flowchart LR
    Start["Open a case with a starting invoice"] --> Mode{"Execution mode"}
    Mode -->|Deterministic demo| Rules["Reproducible tool sequence"]
    Mode -->|Protected Live AI| Model["NVIDIA Nemotron selects the next tool"]
    Rules --> Tool["Server validates the scoped tool call"]
    Model --> Tool
    Tool --> Records["Collect synthetic invoices, supplier records, history and communications"]
    Records --> Correlate["Correlate beneficiary changes and check approved arrangements"]
    Correlate --> Decide{"More evidence needed within budget?"}
    Decide -->|Yes| Mode
    Decide -->|No| Result["Return a supported outcome or an incomplete case"]
```

Protected live execution supports **NVIDIA Nemotron 3.5 Lightning through NVIDIA NIM** using the OpenAI-compatible adapter. The model chooses which scoped tool to call next based on the evidence it sees. The server enforces case ownership, tool permissions, request budgets, and execution deadlines. For public deployments, starting Live AI requires an operator invite. The deterministic demo needs no provider credentials.

```mermaid
flowchart TD
    Collected["Collected source records and case-local evidence IDs"] --> Candidate["Server derives candidate findings"]
    Candidate --> Check{"Does the exact evidence support this finding?"}
    Check -->|No| Reject["Reject the write and return validation feedback"]
    Check -->|Yes| Finding["Record the finding and its evidence references"]
    Finding --> Review{"Does the finding support human review?"}
    Review -->|Yes| Task["Create a simulated verification task"]
    Review -->|No| Summary["Keep the evidence-backed case outcome"]
    Task --> Outcome["Reviewer records a simulated outcome"]
```

Live tool calling and operator authorization were covered by standalone tests using **mocked provider transport**. An authenticated NVIDIA run was not performed during standalone verification. The [protected live setup](docs/DEPLOYMENT.md#protected-live-ai) includes the command for an authenticated smoke test.

## Verified results

The standalone deterministic runs produced the following case outcomes.

| Scenario | Outcome | Evidence records | Findings | Verification tasks |
| --- | --- | ---: | ---: | ---: |
| **A · Coordinated beneficiary changes** | Potential coordination. Human review required. | 12 | 6 | 1 |
| **B · Documented shared arrangement** | An approved arrangement explains the shared beneficiary. | 9 | 2 | 0 |
| **C · Inconclusive beneficiary change** | The beneficiary change remains unresolved. Human review required. | 6 | 3 | 1 |

**61 standalone tests passed.** A fresh Edge run also verified all three scenarios, including graph interactions, evidence inspection, the timeline, review persistence, and the mobile layout.

| Local Docker smoke test | Peak container memory | Verified behavior |
| --- | ---: | --- |
| **Render Free image** | **99.83 MiB** | Three serial and nine concurrent deterministic cases under a 512 MiB memory and 0.1 CPU cap. Container replacement cleared the old session. |
| **Persistent image** | **56.14 MiB** | Deterministic case and review. The recorded review survived replacement on the same mounted volume. |

These are peak memory readings from local Docker tests. Hosted resource usage and authenticated live inference were outside those measurements.

## Run the demo locally

Requirements are Python 3.12 and [uv](https://docs.astral.sh/uv/). From the repository root:

```powershell
uv sync --locked
uv run --locked uvicorn ledgerlock.api:create_app --factory --host 127.0.0.1 --port 8157 --no-proxy-headers
```

Open [the local dashboard](http://127.0.0.1:8157/), select **Deterministic demo**, choose a scenario, and click **Run investigation**. For a walkthrough, start with scenario A and select the highlighted beneficiary in the graph.

Run the standalone regression suite:

```powershell
uv run --locked pytest
```

## Deployment and limits

The [deployment guide](docs/DEPLOYMENT.md) covers the ₹0 Render Free demo, persistent Docker installation, operator access, and publishing. Render Free can cold-start after idle time. Its ephemeral SQLite database can lose cases, sessions, reviews, and local live quotas when the instance is replaced. The persistent image requires a mounted volume.

Use the public deterministic mode for a zero-cost demo. Enable Live AI only if your provider entitlement guarantees no charges, and store credentials in the host's secret settings.

[Architecture](docs/ARCHITECTURE.md) · [Security model](docs/SECURITY.md) · [Judge guide](docs/JUDGE_GUIDE.md)

## Developer and attribution

**Mohammad Abdul Rehman** · **Cosmicraft Labs AI Agent Hackathon 2026**

LedgerLock AI is distributed under the [MIT license](LICENSE). It retains the original Countersign copyright notice and selected components from [Countersign](https://github.com/divygoyal/countersign) at commit `344f45de`. [Attribution](ATTRIBUTION.md) documents what was inherited, what changed, and what LedgerLock adds.
