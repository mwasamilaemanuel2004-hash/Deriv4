"""Cryptographic inventory and post-quantum readiness.

The inventory is derived from what the code actually does, not from a plan. Each
entry names the algorithm, where it lives, what it protects, whether it can be
rotated, and how it would have to change for the post-quantum transition.

Status vocabulary (per entry):

``PQC_READY``
    The construction is not broken by Shor's algorithm and can be strengthened or
    replaced without rewriting stored data (envelope, versioned format or a
    replaceable library call). Nothing post-quantum is deployed.
``PQC_IMPLEMENTED``
    A post-quantum algorithm is in use. No entry has this status today.
``PQC_VERIFIED``
    A post-quantum algorithm is in use and has been checked against published
    test vectors. No entry has this status today.
``HYBRID_MODE``
    Classical and post-quantum are combined. No entry has this status today.
``NOT_SUPPORTED``
    No post-quantum path exists and the construction depends on a hard-coded
    classical algorithm.

The summary is deliberately blunt: this application is **not** quantum-safe
today, and the inventory exists so that statement stays true until it is not.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.config import settings


class QuantumStatus(StrEnum):
    PQC_READY = "pqc_ready"
    PQC_IMPLEMENTED = "pqc_implemented"
    PQC_VERIFIED = "pqc_verified"
    HYBRID_MODE = "hybrid_mode"
    NOT_SUPPORTED = "not_supported"


class Risk(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass(frozen=True)
class InventoryEntry:
    key: str
    purpose: str
    algorithm: str
    key_size_bits: int | None
    location: str
    protocol: str
    protects: str
    rotation: str
    quantum_status: QuantumStatus
    risk: Risk
    migration: str
    note: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "purpose": self.purpose,
            "algorithm": self.algorithm,
            "key_size_bits": self.key_size_bits,
            "location": self.location,
            "protocol": self.protocol,
            "protects": self.protects,
            "rotation": self.rotation,
            "quantum_status": self.quantum_status.value,
            "risk": self.risk.value,
            "migration": self.migration,
            "note": self.note,
        }


def inventory() -> tuple[InventoryEntry, ...]:
    rotation_keys = len(settings.rotation_keys)
    return (
        InventoryEntry(
            key="broker_credentials",
            purpose="Encryption of stored broker and provider credentials",
            algorithm="Fernet: AES-128-CBC with HMAC-SHA256, v1: envelope",
            key_size_bits=128,
            location="app/security/crypto.py",
            protocol="at rest",
            protects="Broker tokens and API credentials",
            rotation=f"MultiFernet rotation, {rotation_keys} rotation key(s) configured",
            quantum_status=QuantumStatus.PQC_READY,
            risk=Risk.MEDIUM,
            migration=(
                "The prefix dispatch already exists: a v2: envelope can carry an ML-KEM-wrapped data key "
                "and AES-256-GCM payload, written for new records while v1: rows stay readable."
            ),
            note=(
                "Grover halves the effective key strength, so AES-128 is a 64-bit target. Rotating to "
                "AES-256 inside a v2 envelope is the first migration step and does not need a PQC library."
            ),
        ),
        InventoryEntry(
            key="password_hashing",
            purpose="Password storage",
            algorithm="Argon2id (pwdlib recommended parameters)",
            key_size_bits=None,
            location="app/security/passwords.py",
            protocol="at rest",
            protects="User passwords",
            rotation="Hash format is stored per row; rehash on next login is possible",
            quantum_status=QuantumStatus.PQC_READY,
            risk=Risk.LOW,
            migration=(
                "No algorithm replacement is required. Memory and iteration parameters can be raised, "
                "and existing hashes stay verifiable."
            ),
            note="Hash-based, so Shor's algorithm does not apply; Grover only halves the preimage margin.",
        ),
        InventoryEntry(
            key="session_tokens",
            purpose="Access token signing and verification",
            algorithm="JWT HS256 (HMAC-SHA256)",
            key_size_bits=256,
            location="app/security/tokens.py",
            protocol="HTTPS bearer token",
            protects="Session integrity",
            rotation="Single shared secret; rotation invalidates every live session",
            quantum_status=QuantumStatus.NOT_SUPPORTED,
            risk=Risk.MEDIUM,
            migration=(
                "Replace HS256 with a hybrid signature (ML-DSA-65 alongside Ed25519) once a reviewed "
                "library is available. Requires an algorithm identifier in the token header and a "
                "dual-verify window."
            ),
            note=(
                "Symmetric, so a quantum attacker needs a 2^128 search rather than a break, and tokens "
                "are short-lived. There is no algorithm agility in the code today."
            ),
        ),
        InventoryEntry(
            key="api_keys",
            purpose="Programmatic API keys",
            algorithm="Declared as a hashed value in the schema; no issuance path exists",
            key_size_bits=None,
            location="app/models.py (ApiKey), unused by any route",
            protocol="n/a",
            protects="Nothing yet",
            rotation="n/a",
            quantum_status=QuantumStatus.NOT_SUPPORTED,
            risk=Risk.LOW,
            migration=(
                "When issuance is implemented, hash with Argon2id and store only the prefix, so the key "
                "material is never recoverable from the database."
            ),
            note="Reported as absent rather than assumed present: no code writes hashed_key today.",
        ),
        InventoryEntry(
            key="transport",
            purpose="Transport encryption for the API and the web client",
            algorithm="TLS, terminated outside this repository (reverse proxy or platform ingress)",
            key_size_bits=None,
            location="docker-compose.yml, deployment ingress",
            protocol="HTTPS",
            protects="All request and response traffic",
            rotation="Deployment-defined",
            quantum_status=QuantumStatus.NOT_SUPPORTED,
            risk=Risk.MEDIUM,
            migration=(
                "Adopt hybrid key establishment (X25519MLKEM768) at the ingress once the terminator "
                "supports it. This cannot be fixed inside the application."
            ),
            note="Not visible from the code, so it is reported as unverified rather than assumed strong.",
        ),
        InventoryEntry(
            key="audit_integrity",
            purpose="Tamper evidence for the audit trail",
            algorithm="Append-only rows; no signature or hash chain",
            key_size_bits=None,
            location="app/models.py (AuditEvent), app/security/audit.py",
            protocol="at rest",
            protects="Audit history",
            rotation="n/a",
            quantum_status=QuantumStatus.NOT_SUPPORTED,
            risk=Risk.MEDIUM,
            migration=(
                "Add a per-row hash chained to its predecessor, then sign periodic digests with a "
                "post-quantum signature (ML-DSA or SLH-DSA) once available."
            ),
            note="Rows are protected by database access control only; a privileged writer could rewrite history.",
        ),
        InventoryEntry(
            key="database_at_rest",
            purpose="Database storage encryption",
            algorithm="None in the application; depends on the volume or managed service",
            key_size_bits=None,
            location="docker-compose.yml (Postgres volume)",
            protocol="at rest",
            protects="All stored records",
            rotation="Deployment-defined",
            quantum_status=QuantumStatus.NOT_SUPPORTED,
            risk=Risk.HIGH,
            migration=(
                "Enable storage-level encryption at the platform, then wrap the most sensitive columns "
                "(broker credentials are already wrapped) with an application envelope."
            ),
            note="The development stack stores the database unencrypted on a local volume.",
        ),
        InventoryEntry(
            key="backups",
            purpose="Backup and restore",
            algorithm="Not implemented in the repository",
            key_size_bits=None,
            location="docs/operations/DISASTER_RECOVERY.md",
            protocol="n/a",
            protects="Recovery capability",
            rotation="n/a",
            quantum_status=QuantumStatus.NOT_SUPPORTED,
            risk=Risk.HIGH,
            migration=(
                "Backups must be encrypted with a key held outside the database, and that key schedule "
                "must itself be post-quantum ready."
            ),
            note="Reported as a gap, not as a capability.",
        ),
    )


@dataclass(frozen=True)
class Summary:
    entries: int
    by_status: dict[str, int]
    quantum_safe: bool
    statement: str

    def as_dict(self) -> dict[str, object]:
        return {
            "entries": self.entries,
            "by_status": dict(self.by_status),
            "quantum_safe": self.quantum_safe,
            "statement": self.statement,
        }


def summary(entries: tuple[InventoryEntry, ...] | None = None) -> Summary:
    items = entries or inventory()
    counts: dict[str, int] = {}
    for item in items:
        counts[item.quantum_status.value] = counts.get(item.quantum_status.value, 0) + 1
    quantum_safe = counts.get(QuantumStatus.PQC_VERIFIED.value, 0) == len(items)
    return Summary(
        entries=len(items),
        by_status=counts,
        quantum_safe=quantum_safe,
        statement=(
            "This application is not quantum-safe. No post-quantum algorithm is deployed; the inventory "
            "records which constructions can migrate without data loss and which cannot."
            if not quantum_safe
            else "Every inventoried construction has a verified post-quantum path."
        ),
    )
