# LedgerLock AI

**Trust the evidence. Not the invoice.**

LedgerLock AI investigates coordinated payment fraud across synthetic invoices, suppliers, beneficiary accounts, and communications. Follow an investigation through its network graph, original evidence, agent timeline, and simulated human verification tasks.

![LedgerLock AI network graph showing a shared, unverified beneficiary](docs/screenshots/network.png)

[Judge guide](docs/JUDGE_GUIDE.md) · [Architecture](docs/ARCHITECTURE.md) · [Security](docs/SECURITY.md) · [Deployment](docs/DEPLOYMENT.md) · [Attribution](ATTRIBUTION.md)

## Run the demo locally

Requirements are Python 3.12 and [uv](https://docs.astral.sh/uv/). From the repository root:

```powershell
uv sync --locked
uv run --locked uvicorn ledgerlock.api:create_app --factory --host 127.0.0.1 --port 8157 --no-proxy-headers
```

Open [the local dashboard](http://127.0.0.1:8157/). Select a scenario and click **Run investigation**. Deterministic mode needs no credential.

| Scenario | What the evidence supports |
|---|---|
| A · Coordinated beneficiary changes | Potential coordination and a simulated verification task |
| B · Documented shared arrangement | A documented explanation for the shared beneficiary |
| C · Inconclusive beneficiary change | An unresolved beneficiary change and a simulated verification task |

**Live AI** uses NVIDIA Nemotron through NVIDIA NIM. The model chooses scoped tools while the server validates arguments, evidence, findings, and verification writes. Configure credentials and operator access using the [deployment guide](docs/DEPLOYMENT.md#protected-live-ai). All sources are synthetic. Verification sends no messages and the app exposes no payment operations.

## Verify and deploy

```powershell
uv run --locked pytest
```

The [deployment guide](docs/DEPLOYMENT.md) covers the ₹0 Render Free demo, persistent Docker installation, browser smoke tests, and publishing to a new GitHub repository. Render Free loses local SQLite state when the instance is replaced. Keep Live AI off for a zero-cost deployment unless your existing provider entitlement guarantees no charges.

LedgerLock AI includes MIT-licensed components from [Countersign](https://github.com/divygoyal/countersign). See [ATTRIBUTION.md](ATTRIBUTION.md) and [LICENSE](LICENSE).
