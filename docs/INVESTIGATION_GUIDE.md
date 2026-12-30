# Investigation guide

Open the [hosted dashboard](https://ledgerlock-ai-free.onrender.com) or [start a local instance](../README.md#quickstart). Choose **Deterministic demo** to investigate synthetic records without a model credential or operator sign-in. All reviewer actions are simulated.

## Investigate a case

1. **Run scenario A.** The graph highlights the unverified shared beneficiary. Select the beneficiary to see the linked invoices. Select the dashed supplier relationship to inspect the evidence supporting the inference. The disposition is potential coordination and the case asks for human review.
2. **Open Evidence Explorer.** Compare the original source record with the derived finding. Try the evidence-type filter, then open a cited invoice or change record. In **Run Timeline**, see the actual tools used, their outcomes, and any collected evidence.
3. **Open Verification.** Record a simulated outcome and reload. The result persists in the same browser session while the instance retains its database. Run scenario B to see how an approved shared arrangement changes the outcome. Scenario C leaves uncertainty explicit and opens a verification task.

![The evidence explorer separates derived findings from source records](screenshots/evidence.png)

![The source drawer exposes the collected record and evidence reference](screenshots/source-record.png)

![The run timeline displays recorded tool activity](screenshots/timeline.png)

![The verification pane records a simulated reviewer outcome](screenshots/verification.png)

| Verified standalone scenario | Evidence records | Findings | Verification tasks |
|---|---:|---:|---:|
| A · Coordinated beneficiary changes | 12 | 6 | 1 |
| B · Documented shared arrangement | 9 | 2 | 0 |
| C · Inconclusive beneficiary change | 6 | 3 | 1 |

[Mobile dashboard captured during scenario C](screenshots/mobile.png)

For protected live execution, request an operator invite from the deployment administrator and open `/operator` over HTTPS. The dashboard labels the selected execution mode. Live AI calls an external model when enabled by the administrator. [Live setup and browser verification](DEPLOYMENT.md#protected-live-ai)
