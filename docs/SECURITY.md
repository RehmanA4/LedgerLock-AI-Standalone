# Security and scope

LedgerLock AI runs on bundled synthetic records. Its public surface has no bank or mail connector, payment route, upload, or administrative access to Countersign. The public deterministic demo needs no user credential. A case receives an opaque bearer session automatically, and every case lookup and review checks that session's ownership.

| Area | Control |
|---|---|
| HTTP boundary | Exact trusted hosts, same-origin browser writes, protected production assets, no cross-origin API opt-in, and security headers including HSTS, CSP, and frame denial. |
| Operator authorization | An invite code is checked against its server-side SHA-256 digest. Production live starts require both the secure HttpOnly operator cookie and the case-owning bearer session. Cookies expire after one hour and restart invalidates them. |
| API abuse | Request and session rates, in-flight request limits, a 4 KiB POST body limit, session/case retention, duplicate start handling, one active live run, and a six-start rolling daily quota on the current database. |
| Provider abuse | Production caps include 24 model requests, 36 tool attempts, 28 steps, one retry, 4,096 output tokens per provider request, and a 300-second run ceiling. Timed-out or truncated model responses cannot make partial tool writes. |
| Prompt injection | Invoice text and communications are untrusted inputs. Tools validate arguments and scope, reject out-of-case references, and require evidence for findings and verification. Model responses cannot change tool permissions or case ownership. |
| Secrets | Credentials belong in process environment or host secret settings. The dashboard never receives the provider key. Public errors use safe diagnostic codes and omit credentials, rejected values, and private reasoning. |
| Persistence | The default container requires a `/var/data` mount and drops privileges after preparing its data directory. The free demo runs under UID 1000 with disposable SQLite. |

Local HTTP development binds to loopback. Its optional live flag supports local provider debugging. Deploy public services through the production entry point and TLS. Never expose the local development command on a public interface.

The design is a single-instance synthetic investigation service. Rate buckets can be shared by users behind the same proxy. Operator access uses a shared high-entropy invite. Case outcomes support simulated review and do not establish supplier identity or confirm fraud. On Render Free, a fresh filesystem clears cases, sessions, and the app's rolling live quota. Keep live execution disabled on publicly accessible demo instances unless provider use and cost are independently bounded. [Deploy and configure operator access](DEPLOYMENT.md)

Report a security issue privately to the repository maintainer. Include the affected release and a safe reproduction. Keep credentials and financial records out of the report.
