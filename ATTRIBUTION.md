# Attribution

LedgerLock AI is distributed under the MIT license. The original notice, **Copyright (c) 2026 the Countersign authors**, is retained verbatim in [LICENSE](LICENSE).

- **Original repository:** [Countersign, maintained by Divy Goyal](https://github.com/divygoyal/countersign).
- **Upstream base:** Countersign commit `344f45de2a99738c3dab0cd6db9853d211f37303`.
- **Extraction source:** The LedgerLock development checkout at `bfd16e9`. This is the LedgerLock integration revision from which the standalone distribution was extracted.

## Development history

Mohammad Abdul Rehman developed LedgerLock AI for the Cosmicraft Labs AI Agent Hackathon 2026.

## Inherited and modified components

| Inherited component | Standalone location and changes |
|---|---|
| `invoice_key` in `src/countersign/services/ledger.py` | `src/ledgerlock/normalization.py` contains the unchanged normalization function. Its regression assertion was retained without the AP ledger. |
| OpenAI-compatible adapter in `src/countersign/llm/openai_compat.py` | `src/ledgerlock/llm/openai_compat.py` preserves the upstream SDK protocol, structured replies, tool calls, and internal compatibility defaults. LedgerLock supplies explicit endpoints and enforces its own live request limits. |
| Provider protocol types in `src/countersign/llm/base.py` | `src/ledgerlock/llm/base.py` retains tool and response types. Unused AP trace labels and historical model pricing were removed. |
| Compatibility tests in `tests/test_openai_compat.py` | The standalone tests retain the inherited adapter contracts with updated package imports. |

## LedgerLock AI contributions

LedgerLock adds the synthetic case fixtures, adaptive Investigator, evidence and finding validation, beneficiary correlation, relationship graph, verification workflows, case storage, execution timeline, public dashboard, operator authorization, and deployment profiles. The standalone extraction places these under the `ledgerlock` package and provides a fresh local history. Upstream development remains credited to the Countersign authors at the source repository and commit above.
