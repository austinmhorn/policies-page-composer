"""Status-aware, incremental Notion -> Workplace Search planning.

Records stay restricted to the confirmed test identity until an employee-wide
permission mapping is separately approved. This module never publishes pages.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from .search_connector import TEST_IDENTITY, document_for_policy
from .validate import validate_policies

ID_PREFIX = "birchstone-policy:"
STATE_VERSION = 1


def active_policy(policy) -> bool:
    """Fail closed: only the exact Notion status Active is searchable."""
    return policy.status == "Active"


def document_fingerprint(document: dict) -> str:
    packed = json.dumps(document, sort_keys=True, ensure_ascii=False,
                        separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(packed).hexdigest()


def make_plan(policies, previous: dict, *, identity: str = TEST_IDENTITY,
              minimum_total: int = 350) -> dict:
    """Return a deterministic change set without any network or filesystem writes."""
    if len(policies) < minimum_total:
        raise ValueError(f"Only {len(policies)} Notion policies; minimum {minimum_total}")
    if not isinstance(previous, dict) or previous.get("version") != STATE_VERSION:
        raise ValueError("Invalid search sync state version; refusing destructive sync")
    if previous.get("connector_id") != 2 or previous.get("identity") != identity:
        raise ValueError("Search sync state connector/identity mismatch")
    indexed = previous.get("indexed")
    if not isinstance(indexed, dict):
        raise ValueError("Search sync state lacks indexed records")
    if identity != TEST_IDENTITY:
        raise ValueError("Employee-wide search identity has not been approved")
    seen = set()
    active = []
    counts = {}
    for p in policies:
        if not p.notion_page_id or p.notion_page_id in seen:
            raise ValueError("Missing or duplicate Notion page ID")
        seen.add(p.notion_page_id)
        counts[p.status or "(blank)"] = counts.get(p.status or "(blank)", 0) + 1
        if active_policy(p):
            active.append(p)
    if not active:
        raise ValueError("No Active policies; refusing potentially destructive sync")
    # Non-active pages may have blank links and metadata; validate only Active.
    validate_policies(active, minimum_count=1)
    desired = {}
    for p in active:
        doc = document_for_policy(p, external_identity=identity)
        gid = doc["GloballyUniqueId"]
        desired[gid] = {"fingerprint": document_fingerprint(doc),
                        "document": doc}
    for gid, digest in indexed.items():
        if not isinstance(gid, str) or not gid.startswith(ID_PREFIX):
            raise ValueError("Search sync state has an unsafe document ID")
        if not isinstance(digest, str) or len(digest) != 64:
            raise ValueError("Search sync state has invalid fingerprint")
    upsert = [(gid, desired[gid]) for gid in sorted(desired)
              if indexed.get(gid) != desired[gid]["fingerprint"]]
    delete = sorted(set(indexed) - set(desired))
    # Safety threshold: refuse a sudden drop, potentially caused by a Notion
    # property rename, malformed extraction, or a partial data snapshot.
    if indexed and len(delete) > max(10, int(len(indexed) * 0.10)):
        raise ValueError(f"Large deletion ({len(delete)}) requires manual reconciliation")
    return {
        "total": len(policies), "active": len(active),
        "statuses": counts, "unchanged": len(desired) - len(upsert),
        "upsert": upsert, "delete": delete,
    }


def empty_state() -> dict:
    return {"version": STATE_VERSION, "connector_id": 2,
            "identity": TEST_IDENTITY, "indexed": {}}


def validate_snapshot_timestamp(generated_at: str, *, max_age_hours: int = 24) -> None:
    try:
        timestamp = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
        age = datetime.now(timezone.utc) - timestamp.astimezone(timezone.utc)
    except (ValueError, AttributeError, TypeError):
        raise ValueError("Snapshot timestamp missing or malformed; refresh Notion") from None
    if age.total_seconds() < -300 or age.total_seconds() > max_age_hours * 3600:
        raise ValueError("Notion snapshot is stale or from the future; refresh it first")
