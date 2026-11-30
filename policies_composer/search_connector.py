"""One-record Workplace Search connector test (connector app ID 2).

No bulk indexing, no sync sessions, and no user provisioning.
"""
import os
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests

from .models import Policy
from .validate import validate_policies

CONNECTOR_APP_ID = 2
API_PATH = "/api/search/connector/2/docs/addupdate"


def _notion_utc_timestamp(value: str, name: str) -> str:
    """Normalize authentic Notion page timestamps to Interact's UTC format."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} missing from Notion snapshot; refresh the Go export")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{name} is not a valid ISO-8601 timestamp") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{name} must include a UTC offset")
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def document_for_policy(policy: Policy, *, external_identity: str = "", all_authenticated: bool = False) -> dict:
    """Build a permission-scoped search document from validated Notion data."""
    validate_policies([policy])
    if not policy.notion_page_id or not isinstance(policy.notion_page_id, str):
        raise ValueError("A stable Notion page ID is required")
    identity = external_identity.strip()
    if all_authenticated:
        if identity:
            raise ValueError("All-authenticated records must not carry external identities")
    elif not identity or len(identity) > 256:
        raise ValueError("A confirmed, nonempty Interact external identity is required")
    created = _notion_utc_timestamp(policy.created_time, "created_time")
    modified = _notion_utc_timestamp(policy.last_edited_time, "last_edited_time")
    if datetime.fromisoformat(modified.replace("Z", "+00:00")) < datetime.fromisoformat(created.replace("Z", "+00:00")):
        raise ValueError("Notion modified time is older than created time")
    return {
        "GloballyUniqueId": "birchstone-policy:" + policy.notion_page_id,
        "DocTypeName": "Birchstone Policy",
        "Title": policy.title,
        "Url": policy.deep_link,
        "Summary": f"Birchstone policy {policy.number} · {policy.manual}. Opens in Grace Hill.",
        "AuthorId": None,
        "AuthorName": "Birchstone Policies",
        "CreateDate": created,
        "ModifiedDate": modified,
        "Keywords": " ".join((policy.number, policy.manual, *policy.keywords)),
        # Keep initial indexing minimal. Taxonomy can be introduced only after
        # Interact accepts a one-document baseline without HTTP 500.
        "IsPublic": all_authenticated,
        "ExternalIdentities": [] if all_authenticated else [identity],
        "DeletionMode": "Explicit",
    }


TEST_EMAIL = "austinhorn@birchstoneres.com"
TEST_IDENTITY = "birchstone-policies-test"
ADMIN_IDENTITY = "birchstone-policy-admins"
ADMIN_USERNAMES = ("BR568", "BR861", "BR948", "BR542")
TEST_USER_GID = "birchstone-policies-test-user"
USER_API_PATH = "/api/search/connector/2/users/addupdate"


def user_record_for_test(*, email: str = TEST_EMAIL) -> dict:
    """Single confirmed Interact account; no user creation or bulk sync."""
    if email.casefold().strip() != TEST_EMAIL:
        raise ValueError("Test identity synchronization is pinned to the confirmed account")
    return {
        "Email": TEST_EMAIL,
        "GloballyUniqueId": TEST_USER_GID,
        "DeletionMode": "Explicit",
        "ExternalIdentities": [TEST_IDENTITY],
    }


def _connector_settings() -> tuple[str, dict]:
    key = os.environ.get("POLICIES_SEARCH_SECRET_KEY", "")
    tenant = os.environ.get("INTERACT_TENANT_GUID", "")
    domain = os.environ.get("INTERACT_API_DOMAIN", "")
    if not key or not tenant:
        raise ValueError("Missing connector secret or tenant GUID in project .env")
    parsed = urlparse(domain)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Interact API domain must be a valid HTTPS origin")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("Interact API domain must be an HTTPS origin without a path")
    return domain.rstrip("/"), {
        "X-ApiKey": key,
        "X-Tenant": tenant,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def _sanitize_interact_message(message) -> str:
    """Redact secrets and identifying strings from Interact error messages."""
    if not isinstance(message, str):
        return "[non-text error message]"
    value = message
    for name in ("POLICIES_SEARCH_SECRET_KEY", "INTERACT_API_SECRET",
                 "INTERACT_API_KEY", "INTERACT_TENANT_GUID", "NOTION_TOKEN"):
        secret = os.environ.get(name, "")
        if secret and len(secret) >= 4:
            value = value.replace(secret, "[REDACTED]")
    value = re.sub(r"https?://\S+", "[URL]", value, flags=re.I)
    value = re.sub(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
                   "[EMAIL]", value)
    value = re.sub(r"\b[0-9a-f]{8}-[0-9a-f-]{27,}\b",
                   "[ID]", value, flags=re.I)
    value = re.sub(r"(?i)(api[_-]?key|secret|token|password)\s*[:=]\s*\S+",
                   r"\1=[REDACTED]", value)
    return value[:350]


def _safe_error_diagnostic(response) -> dict:
    """Expose diagnostic shape without echoing tokens, URLs or policy data."""
    details = {
        "http_status": response.status_code,
        "content_type": (response.headers.get("Content-Type") or "").split(";")[0][:80],
        "body_bytes": len(response.content),
    }
    # Correlation IDs are useful when escalating to Interact support.
    for name in ("X-Request-ID", "X-Correlation-ID", "Traceparent"):
        val = response.headers.get(name)
        if val and re.fullmatch(r"[A-Za-z0-9._:/-]{1,120}", val):
            details[name.lower()] = val
    try:
        payload = response.json()
    except (ValueError, TypeError):
        details["response_format"] = "non-json"
        return details
    if not isinstance(payload, dict):
        details["response_format"] = type(payload).__name__
        return details
    details["response_keys"] = sorted(str(key)[:60] for key in payload.keys())[:20]
    if isinstance(payload.get("Errors"), list):
        details["error_count"] = len(payload["Errors"])
        codes = []
        for item in payload["Errors"][:5]:
            if isinstance(item, dict):
                for error in item.get("Errors", []):
                    if isinstance(error, dict) and isinstance(error.get("ErrorCode"), int):
                        codes.append(error["ErrorCode"])
        details["error_codes"] = codes
    # The API sometimes returns HTTP 500 with a top-level ErrorMessages
    # list instead of the documented per-document Errors shape. Include
    # sanitized, bounded messages; never echo raw untrusted server text.
    messages = payload.get("ErrorMessages")
    if isinstance(messages, list):
        details["error_messages"] = [
            _sanitize_interact_message(msg) for msg in messages[:4]
        ]
    elif isinstance(messages, str):
        details["error_messages"] = [_sanitize_interact_message(messages)]
    return details


def _send_connector_update(path: str, records: list[dict]) -> dict:
    domain, headers = _connector_settings()
    if len(records) != 1:
        raise ValueError("Only one record may be submitted during connector testing")
    try:
        response = requests.put(
            domain + path, headers=headers, json=records, timeout=30
        )
        response.raise_for_status()
        result = response.json()
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else "unknown"
        diagnostic = _safe_error_diagnostic(exc.response) if exc.response is not None else {"http_status": status}
        raise RuntimeError("Search connector HTTP error diagnostic: " + json.dumps(diagnostic, sort_keys=True)) from None
    except requests.RequestException:
        raise RuntimeError("Search connector request failed") from None
    except ValueError:
        raise RuntimeError("Search connector returned invalid JSON") from None
    if not isinstance(result, dict):
        raise RuntimeError("Unexpected connector response")
    return result


def sync_test_user(record: dict) -> dict:
    """Upsert only the confirmed user's connector-scoped identity."""
    if record != user_record_for_test():
        raise ValueError("Only the confirmed test user identity is allowed")
    result = _send_connector_update(USER_API_PATH, [record])
    gid = TEST_USER_GID
    if (
        result.get("HasErrors")
        or result.get("Errors")
        or gid in result.get("NotFound", [])
        or gid not in (result.get("Added", []) + result.get("Updated", []))
    ):
        raise RuntimeError("Connector did not confirm the matched test user")
    return {"acknowledged": True, "test_user_matched": True,
            "identity": TEST_IDENTITY, "app_id": CONNECTOR_APP_ID}


def admin_user_record(username: str) -> dict:
    """Scope a user identity to one approved, exact Interact username."""
    if username not in ADMIN_USERNAMES:
        raise ValueError("Username is not on the approved policy administrator list")
    return {
        "Username": username,
        "GloballyUniqueId": "birchstone-policy-admin-user:" + username,
        "DeletionMode": "Explicit",
        "ExternalIdentities": [ADMIN_IDENTITY],
    }


def sync_admin_user(username: str) -> dict:
    """Sync one admin, requiring a positive unique-user match."""
    record = admin_user_record(username)
    result = _send_connector_update(USER_API_PATH, [record])
    gid = record["GloballyUniqueId"]
    added = result.get("Added", [])
    updated = result.get("Updated", [])
    if (result.get("HasErrors") or result.get("Errors")
            or gid in result.get("NotFound", [])
            or not isinstance(added, list) or not isinstance(updated, list)
            or (gid in added) == (gid in updated)):
        raise RuntimeError("Admin username did not resolve to one Interact account")
    return {"acknowledged": True, "username": username,
            "external_identity": ADMIN_IDENTITY, "app_id": CONNECTOR_APP_ID}


def get_document_state(globally_unique_id: str) -> dict:
    """Read-only check after a failed write; avoids blind duplicate retries."""
    if not globally_unique_id.startswith("birchstone-policy:"):
        raise ValueError("Document state lookup only accepts policy IDs")
    domain, headers = _connector_settings()
    try:
        response = requests.get(
            domain + "/api/search/connector/2/docs/state",
            params={"docId": globally_unique_id},
            headers=headers,
            timeout=30,
        )
        response.raise_for_status()
        state = response.json()
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else "unknown"
        raise RuntimeError(f"Document state lookup returned HTTP {status}") from None
    except requests.RequestException:
        raise RuntimeError("Document state lookup failed to connect") from None
    except ValueError:
        raise RuntimeError("Document state lookup returned invalid JSON") from None
    if not isinstance(state, dict) or not isinstance(state.get("DocExists"), bool):
        raise RuntimeError("Document state response lacks a valid DocExists value")
    return {"doc_exists": state["DocExists"], "app_id": CONNECTOR_APP_ID,
            "globally_unique_id": globally_unique_id}


def update_documents(documents: list[dict]) -> list[str]:
    """Upsert up to 10 documents restricted to approved policy administrators."""
    if not 1 <= len(documents) <= 10:
        raise ValueError("Connector update batch size must be 1-10")
    for document in documents:
        if document.get("IsPublic") is not False or document.get("ExternalIdentities") != [ADMIN_IDENTITY]:
            raise ValueError("Bulk updates require approved administrator-only visibility")
        if not document.get("GloballyUniqueId", "").startswith("birchstone-policy:"):
            raise ValueError("Unexpected document ID prefix")
    domain, headers = _connector_settings()
    try:
        response = requests.put(domain + API_PATH, headers=headers,
                                json=documents, timeout=60)
        response.raise_for_status()
        result = response.json()
    except requests.HTTPError as exc:
        diagnostic = _safe_error_diagnostic(exc.response) if exc.response is not None else {}
        raise RuntimeError("Batch update HTTP error: " + json.dumps(diagnostic, sort_keys=True)) from None
    except requests.RequestException:
        raise RuntimeError("Batch update could not connect") from None
    except ValueError:
        raise RuntimeError("Batch update returned invalid JSON") from None
    expected = {doc["GloballyUniqueId"] for doc in documents}
    if not isinstance(result, dict) or result.get("HasErrors") or result.get("Errors") or set(result.get("AddedUpdated", [])) != expected:
        raise RuntimeError("Batch update not fully acknowledged; verify document state before retry")
    return sorted(expected)


def delete_documents(ids: list[str]) -> None:
    """Explicitly remove at most 10 previously indexed policy IDs."""
    if not 1 <= len(ids) <= 10 or any(not isinstance(gid, str) or not gid.startswith("birchstone-policy:") for gid in ids):
        raise ValueError("Refusing unsafe search deletion batch")
    domain, headers = _connector_settings()
    try:
        response = requests.put(
            domain + "/api/search/connector/2/docs/delete",
            headers=headers, json=ids, timeout=60,
        )
        response.raise_for_status()
    except requests.HTTPError as exc:
        diagnostic = _safe_error_diagnostic(exc.response) if exc.response is not None else {}
        raise RuntimeError("Document delete HTTP error: " + json.dumps(diagnostic, sort_keys=True)) from None
    except requests.RequestException:
        raise RuntimeError("Document delete could not connect") from None


def upload_one(document: dict, *, confirm_all_authenticated: bool = False) -> dict:
    """Explicitly upsert exactly one permission-scoped record."""
    if confirm_all_authenticated:
        if document.get("IsPublic") is not True or document.get("ExternalIdentities") != []:
            raise ValueError("All-authenticated test requires IsPublic true and no external identities")
    else:
        if document.get("IsPublic") is not False:
            raise ValueError("Search record must remain nonpublic unless explicitly approved")
        identities = document.get("ExternalIdentities")
        if not isinstance(identities, list) or len(identities) != 1 or not identities[0]:
            raise ValueError("One confirmed external identity is required")
    result = _send_connector_update(API_PATH, [document])
    expected = document["GloballyUniqueId"]
    if result.get("HasErrors") or result.get("Errors") or expected not in result.get("AddedUpdated", []):
        raise RuntimeError("Connector did not acknowledge the expected record; inspect connector logs")
    return {"acknowledged": True, "globally_unique_id": expected, "app_id": CONNECTOR_APP_ID}
