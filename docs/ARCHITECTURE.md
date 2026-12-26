# Architecture

LedgerLock AI is a standalone synthetic financial investigation service. One FastAPI process serves a static dashboard, owns the investigation sessions, and writes to an isolated SQLite database. The browser requires no build tool and fetches case data from the same origin.

```mermaid
flowchart LR
    Browser[Investigation dashboard] --> API[FastAPI and production boundary]
    API --> Store[(Owned SQLite cases and sessions)]
    API --> Agent[Investigator]
    Agent --> Tools[Typed tool registry]
    Tools --> Fixtures[Synthetic source records]
    Tools --> Rules[Correlation and evidence validation]
    Rules --> Graph[Findings and relationships]
    Agent --> Store
    Agent -. optional live mode .-> Model[NVIDIA NIM]
```

| Component | Responsibility |
|---|---|
| `api.py`, `production.py`, `serve.py` | HTTP routes, scoped bearer sessions, operator sign-in, trusted hosts, limits, static asset allowlist, and deployment entry points. |
| `investigator.py` | Drives deterministic fixtures or adaptive model tool selection. Enforces overall deadlines, budgets, duplicate handling, and checkpointing. |
| `tools.py`, `correlation.py`, `normalization.py` | Validate typed arguments and case-local evidence. Derive candidate findings and build the observed and inferred relationship graph. |
| `scenarios.py`, `models.py` | Synthetic invoices, suppliers, account history, communications, registry evidence, and typed case records. |
| `provider.py`, `llm/`, `provider_smoke.py` | OpenAI-compatible transport, model response parsing, bounded retries, and provider verification. The public API restricts provider endpoints to NVIDIA NIM and Gemini. |
| `store.py` | SQLite WAL, session ownership, case and event persistence, live admission, retention, and interrupted-run recovery. |
| `static/` | Case overview, graph, evidence explorer, timeline, and simulated review interface. |

## Evidence and outcomes

An investigation starts with a scenario invoice. The Investigator reads related invoices, supplier records, beneficiary history, communications, and the relevant arrangement registry. Each source receives a case-local evidence ID. The graph distinguishes observed source relationships from inferred patterns. Shared beneficiary information alone does not establish coordination.

In live mode the model chooses tools and ordering. The tool registry resolves short evidence references to their exact case IDs and checks them against the server-derived candidate and collected records. A supported verification finding must exist before a verification task can be recorded. The server decides the saved case outcome. No tool sends messages, initiates payments, or opens arbitrary files.

The live endpoint acknowledges accepted runs and the browser polls progress events. Checkpointed evidence is readable while a run is in progress. If a run stops early, it can retain valid evidence and an incomplete result. Recovery does not rerun model requests. Render Free can discard the database entirely when its filesystem is replaced.

## HTTP surface

| Route or group | Access |
|---|---|
| `/`, `/assets/*`, `/healthz`, `/readyz`, `/openapi.json` | Public dashboard assets, probes, and the dedicated API schema |
| `GET /api/scenarios`, `GET /api/capabilities` | Public fixture list and live availability for the current request |
| `POST /api/sessions` | Public, rate-limited creation of an opaque demo session |
| `POST /api/investigations` | Case-owning bearer session. Live starts also require production operator authorization. |
| `GET /api/investigations/{case_id}` and its `/events`, `/evidence`, `/graph`, `/verification-tasks` routes | Case-owning bearer session |
| `POST /api/investigations/{case_id}/verification-tasks/{task_id}/review` | Owned task, accepted outcome, stopped investigation |
| `/operator`, `/operator/logout` | Production operator sign-in and sign-out |

## Runtime dependency graph

| Edge | Dependency |
|---|---|
| HTTP server → application | Uvicorn → FastAPI and Starlette |
| API and tool contracts → validated records | Pydantic |
| Live Investigator → provider | OpenAI SDK and HTTPX, with direct verified HTTPS |
| Case store → database | Python `sqlite3` and a single SQLite file with WAL side files |
| Browser → investigation API | Standard HTML, CSS, JavaScript, SVG, and same-origin Fetch |
| Verification → runtime | Pytest and FastAPI's test client. Node.js is used only for the optional browser smoke. |

[The project lock](../uv.lock) records the resolved environment. [The image requirements](../deploy/ledgerlock-requirements.txt) pin the Linux runtime wheel subset with hashes. There is no dependency on the upstream accounts-payable package. [Attribution](../ATTRIBUTION.md)
