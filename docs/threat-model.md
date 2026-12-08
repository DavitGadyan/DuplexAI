# Security threat model

Scope: a single-node, self-hosted deployment as built in this repository. This is an engineering threat model, not a compliance statement. Implementing these controls does not make a deployment HIPAA, GDPR or SOC 2 compliant; that needs separate legal and audit work.

## Assets

| Asset | Where |
|---|---|
| User speech, transcripts, task inputs and results | in transit on the WebSocket; at rest in PostgreSQL (transcripts, events, tasks). Audio is not stored. |
| Customer documents and embeddings | PostgreSQL (pgvector) |
| Organisation API keys | hashed in PostgreSQL; plaintext only on the integrator's server |
| Session tokens | browser memory, 15 minutes |
| Model weights | read-only volume |
| The ability to act: tools with side effects, application actions | tool gateway, action router |

## Trust boundaries

1. Browser ↔ `api` (untrusted client).
2. Integrator's server ↔ `api` (API key).
3. Platform services ↔ model servers (private network).
4. Model output ↔ everything it can influence (untrusted: a model can be steered by its input).
5. Retrieved documents and tool results ↔ the Reasoning Agent's prompt (untrusted content).
6. Tenant ↔ tenant.

## Threats and controls

| # | Threat | Control | Verified by |
|---|---|---|---|
| 1 | Inference or user data sent to a hosted provider | No hosted adapter exists; start-up validation rejects external endpoints, hosted adapters and hosted fallbacks; model servers have no outbound route; no runtime downloads | `tests/unit/test_policy.py`, `make verify-egress` (live outbound probes from each model container) |
| 2 | API key exposed to a browser | The web app's server creates sessions; browsers get a session-scoped JWT only; responses never include keys, hashes or internal endpoints | `tests/security` (token scope, response scan) |
| 3 | Stolen or forged session token | HS256 with a 256-bit secret, 15-minute expiry, audience and issuer checked, bound to one session; a tampered or foreign-key token closes with 4401 | `tests/security` |
| 4 | Cross-tenant access | `organization_id` on every tenant table; all tenant queries built by `repo.scoped()`; a token can only open a session of its own organisation; cross-tenant reads return 404 | `tests/security` (13 endpoints, listings, session creation, retrieval) |
| 5 | Prompt injection makes the agent run code in the browser | Actions are names plus schema-validated payloads; there is no action that evaluates code; navigation accepts only relative in-app paths, checked on the server and again in the client handler | `tests/unit/test_actions.py`, React SDK tests |
| 6 | Prompt injection triggers a harmful tool call | Tools must be registered, enabled for the project and on the task's allowlist; arguments are schema-validated; side-effecting tools require explicit human approval; everything is audited | `tests/unit/test_hybrid.py`, `tests/integration` |
| 7 | Malicious text in a retrieved document steers the answer | Passages are marked as untrusted in the prompt; output is schema-constrained; citations can only reference retrieved sources; the Reasoning Agent has no tool that reaches the network | partly: schema and citation constraints are tested; resistance of a given model to injected instructions is **not** measured |
| 8 | Model reaches internal services | The Reasoning Agent container has no outbound route beyond the private networks; tools are fixed handlers, not arbitrary URLs or shell | `make verify-egress` |
| 9 | Secrets or speech in logs | Redaction is on by default for audio, secret-like keys and transcript-like text | `tests/unit/test_policy.py` |
| 10 | Listening without consent | Listener sessions refuse audio until consent is recorded on the session; a persistent indicator is shown; recording cannot be enabled | `tests/unit/test_listener_and_v2v.py`, `tests/integration` |
| 11 | Speaker misidentification | No identity claim from voice; session labels only; diarization declared unsupported | contract and listener tests |
| 12 | Resource exhaustion | Per-organisation and global session limits, per-session task limit, API and app-event rate limits, bounded message and frame sizes, bounded outbound queue that disconnects a slow client, task deadlines | unit and integration tests for limits and deadlines; no sustained abuse test |
| 13 | Replayed or duplicated messages | Event IDs and idempotency keys; duplicate task events ignored; side-effect tools keyed so they run once | `tests/unit/test_hybrid.py` |
| 14 | Tampered model weights | Pinned revisions and SHA-256 verified at download; `make verify-models` re-checks; read-only mount | `scripts/setup_models.py` |
| 15 | Unlicensed model use | Licence fields in the registry, checked against upstream by `make licenses`; `commercial_use_reviewed` can only be set by a person editing the registry | `tests/unit/test_policy.py`, `tests/security` |

## Known gaps

- **No TLS in the compose setup.** Published ports bind to 127.0.0.1. For access from another machine, put a TLS-terminating reverse proxy in front; browsers also require HTTPS for microphone access off localhost.
- **Encryption at rest** is left to the host (disk encryption). The database stores transcripts in plain text.
- **Model servers have no authentication.** Network isolation is the only control; anything that can join the inference network can call them.
- **One role model.** API keys are `admin`; session participants carry an application role used for action permissions. There is no user directory, SSO or per-project key scoping.
- **PII redaction of transcripts** before storage is not implemented. Retention and per-session deletion are.
- **Secret rotation** is manual: change `DUPLEX_JWT_SECRET` (invalidates live tokens) and re-issue keys with `make seed ROTATE=1`.
- **Webhooks**, and therefore signed webhooks, are not implemented.
- **Abuse detection** beyond rate limits is not implemented.
- The injection resistance of the chosen models has not been evaluated. Treat row 7 as defence in depth around an untrusted component, not as a guarantee.
