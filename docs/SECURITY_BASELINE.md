# Security and Safety Baseline

Security milestones build on this baseline. M1 does not execute arbitrary user code; that does
not justify skipping boundaries needed by later milestones.

## Trust zones

1. **Public clients:** untrusted input, idempotency keys, triggers, and filters.
2. **Control plane:** validates requests and owns run/policy state, but never runs arbitrary tools.
3. **Queue/database:** trusted services carrying IDs and durable state; network access is private.
4. **Worker/sandbox:** potentially hostile agent and tool execution; constrained in M2.
5. **Model/MCP providers:** external systems whose content and availability are untrusted.
6. **Console:** untrusted browser content rendered through the public read API only.

## Required controls by milestone

| Milestone | Controls |
|---|---|
| M1 | bounded schemas; non-root image; no secrets committed; stable errors; not untrusted code |
| M2 | least-privilege runner; resource limits; root filesystem policy; controlled workspace; path traversal and symlink tests; explicit review of Docker socket privileges |
| M3 | log redaction; bounded events; bounded retention design; trigger authentication decision |
| M4 | tool allowlist; schema validation; approval gates; budget checks; immutable audit events; unsafe tool/injection tests |
| M5 | output escaping; CSP-compatible frontend; read-only console; no service credentials in browser |
| M6 | secret handling, health exposure review, image pinning/update policy, restore/rollback drill |

## Data handling

- Never store an LLM key, MCP credential, or service password in run input or logs.
- `.env.example` contains placeholders only.
- Raw prompt/tool content needs an explicit retention and redaction decision before M4.
- Audit events include actor, run, tool, policy decision, and timestamp; secret argument values
  are excluded or replaced by an approved redacted representation.
- Generated benchmark workspaces contain synthetic data only.

## Container boundary warning

Access to `/var/run/docker.sock` is equivalent to powerful host access. M2 must evaluate rootless
Docker, a controlled broker, or another isolation approach rather than silently exposing the
socket to agent code. The API/worker distinction does not make a permissive socket safe.

## Abuse and failure cases

The M4 adversarial suite includes unauthorized tools, altered schemas, prompt injection in tool
output, oversized results, repeated approval prompts, budget exhaustion, and duplicate delivery.
The system should fail closed on policy evaluation failure and make that failure visible.
