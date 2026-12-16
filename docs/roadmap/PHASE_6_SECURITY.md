# Phase 6 — Advanced Security, Cyber Defence and Data Protection

Phase 6 is **not started**. The Super Agent release added the first Phase 6
artifact — a cryptographic inventory — because a security phase that cannot say
what it is protecting against is a wish list. Everything else here is a plan with
its dependencies named.

The honest state of the platform's security today is in
`docs/security/SECURITY_ARCHITECTURE.md`, `docs/security/THREAT_MODEL.md` and
`docs/security/POST_QUANTUM_READINESS.md`. This file is the forward plan.

## 6A — Cryptographic migration

| Step | Dependency | Status |
| --- | --- | --- |
| AES-256-GCM in a `v2:` credential envelope | none (stdlib + existing `cryptography`) | planned; envelope dispatch already exists |
| Storage encryption for database and backups | platform volume or managed service | planned; highest current risk |
| Hash-chained audit rows | none | planned |
| Signed audit digests with ML-DSA or SLH-DSA | a reviewed PQC library | blocked on dependency review |
| Hybrid token signing (ML-DSA-65 + Ed25519) | same | blocked |
| Hybrid key establishment (X25519MLKEM768) at the ingress | terminator support | blocked on infrastructure |

Exit criteria: the inventory summary reports `quantum_safe: true` only when every
entry is `pqc_verified`, and the tests that currently assert the opposite are
replaced by tests that assert the new state.

## 6B — Cyber defence

| Capability | Current state | Phase 6 target |
| --- | --- | --- |
| Rate limiting | per-process, in-memory | shared store (Redis) so limits survive a restart and apply across workers |
| MFA | schema only (`mfa_credentials`), no verification | TOTP enrolment and verification, recovery codes |
| API keys | schema only, no issuance | issuance with Argon2id hashing, scopes, expiry, rotation |
| Secret management | environment variables | a secret manager with audit, or sealed secrets in the deployment |
| Anomaly detection | none | login and order-submission anomaly scoring, alerting only |
| Dependency scanning | CI audit step | pinned lockfile, SBOM, scheduled CVE scan |
| Incident response | incident records exist | runbooks per incident class, with drill evidence |

Rate limiting is the first item for a reason: it is currently per-process, so a
second worker doubles the effective limit. That is a real, testable weakness and
it does not need a new subsystem to fix.

## 6C — Data protection

| Capability | Current state |
| --- | --- |
| Account isolation | enforced by ownership checks and tested |
| Data classification | not defined |
| Retention policy | not defined |
| Right-to-erasure | not implemented |
| Backup encryption | not implemented |
| Data provenance | recorded on benchmarks and evaluations, not on market data |

Data classification and retention are prerequisites for erasure: a deletion
policy needs to know what may be deleted.

## What Phase 6 must not become

- A reason to rewrite the security foundation. Phase 1 already established
  password hashing, RBAC, audit, rate limits, CORS and headers. Phase 6 extends
  those; it does not replace them.
- A source of security theatre. Every item above either has a test or is listed
  as not implemented. A control that cannot be demonstrated is not a control.
