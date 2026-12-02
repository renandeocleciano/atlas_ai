from __future__ import annotations

import hashlib
import uuid


def new_id(prefix: str) -> str:
    """Return a readable, globally unique identifier such as ``inv_3f2a...``."""
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def stable_hash(*parts: str, length: int = 32) -> str:
    """Deterministic SHA-256 over the parts. Used for checksums and idempotency keys."""
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
    return digest[:length]
