#!/usr/bin/env python3
"""Status-driven Notion -> Interact Workplace Search synchronization.

Default is a read-only plan. --fetch refreshes the Notion snapshot.
--apply requires explicit approval for all authenticated intranet users.
"""
import argparse
import fcntl
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from policies_composer.config import load_project_env
from policies_composer.search_connector import delete_documents, update_documents
from policies_composer.search_sync import AUDIENCE, empty_state, make_plan, migrate_legacy_state, validate_snapshot_timestamp
from scripts.render_workflow import load_policies

SNAPSHOT = ROOT / "data" / "policies.json"
STATE = ROOT / "data" / "search_sync_state.json"
LOCK = ROOT / "data" / ".search_sync.lock"


@contextmanager
def exclusive_lock():
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def read_state(path=None):
    # Resolve at call time: tests and alternative workspaces can override STATE.
    path = STATE if path is None else Path(path)
    if not path.exists():
        return empty_state()
    state = json.loads(path.read_text(encoding="utf-8"))
    if state.get("version") in (1, 2, 3):
        return migrate_legacy_state(state)
    return state


def save_state(state, path=None):
    # Do not capture the production state path in the function default.
    path = STATE if path is None else Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    try:
        with open(temp, "w", encoding="utf-8") as f:
            os.fchmod(f.fileno(), 0o600)
            json.dump(state, f, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def fetch_notion():
    subprocess.run(
        ["go", "run", "./cmd/policies-fetch", "--output", str(SNAPSHOT)],
        cwd=ROOT, check=True,
    )


def run_sync(*, fetch=False, apply=False, minimum_total=350):
    load_project_env()
    with exclusive_lock():
        if fetch:
            fetch_notion()
        snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        validate_snapshot_timestamp(snapshot.get("generated_at"))
        policies = load_policies(SNAPSHOT)
        state = read_state()
        # This is an audience expansion from an existing administered index.
        # Refuse a public rollout from an empty/partial state, since that would
        # silently orphan any previously indexed records absent from Notion.
        if apply and len(state["indexed"]) < minimum_total:
            raise ValueError(
                "All-user rollout requires an existing indexed state covering "
                "at least the minimum policy count; refusing incomplete migration"
            )
        plan = make_plan(policies, state, minimum_total=minimum_total)
        output = {
            "mode": "APPLY - ALL AUTHENTICATED INTRANET USERS" if apply else "DRY RUN - NO INTERACT CHANGES",
            "connector_app_id": 2,
            "source": "Notion DB.Policies",
            "total": plan["total"], "active": plan["active"],
            "statuses": plan["statuses"], "new_or_changed": len(plan["upsert"]),
            "to_remove": len(plan["delete"]), "unchanged": plan["unchanged"],
            "deletion_preview": plan["delete"][:5],
            "audience": AUDIENCE,
            "source_generated_utc": snapshot.get("generated_at"),
        }
        print(json.dumps(output, indent=2))
        if not apply:
            return output
        # Persist after each fully acknowledged batch. An interruption only
        # requires replay of an idempotent batch, never a full blind deletion.
        for i in range(0, len(plan["upsert"]), 10):
            batch = plan["upsert"][i:i + 10]
            confirmed = update_documents([item["document"] for _, item in batch])
            for gid, item in batch:
                if gid not in confirmed:
                    raise RuntimeError("Search upsert acknowledgement mismatch")
                state["indexed"][gid] = item["fingerprint"]
            save_state(state)
            print(f"Indexed {min(i + 10, len(plan['upsert']))} of {len(plan['upsert'])} changes")
        for i in range(0, len(plan["delete"]), 10):
            ids = plan["delete"][i:i + 10]
            delete_documents(ids)
            for gid in ids:
                state["indexed"].pop(gid, None)
            save_state(state)
            print(f"Removed {min(i + 10, len(plan['delete']))} of {len(plan['delete'])} obsolete policies")
        state["last_success_utc"] = datetime.now(timezone.utc).isoformat()
        save_state(state)
        print("Search sync completed; policies page 2194 was not modified.")
        return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Fetch current Notion records (no Interact writes)")
    parser.add_argument("--apply", action="store_true", help="Write planned search changes")
    parser.add_argument("--confirm-connector", type=int)
    parser.add_argument("--confirm-all-intranet-users", action="store_true")
    parser.add_argument("--minimum-total", type=int, default=350)
    args = parser.parse_args(argv)
    if args.minimum_total < 1:
        parser.error("--minimum-total must be positive")
    if args.apply:
        if args.confirm_connector != 2 or not args.confirm_all_intranet_users:
            parser.error("--apply requires --confirm-connector 2 --confirm-all-intranet-users")
    elif args.confirm_connector is not None or args.confirm_all_intranet_users:
        parser.error("Confirmation options require --apply")
    run_sync(fetch=args.fetch, apply=args.apply, minimum_total=args.minimum_total)


if __name__ == "__main__":
    main()
