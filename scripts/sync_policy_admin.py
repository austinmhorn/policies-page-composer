#!/usr/bin/env python3
"""Preview or grant the shared policy-admin search identity to ONE username.

No mail address required. Interact matches an existing account by Username.
No users are created. No bulk membership changes or sync sessions.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from policies_composer.config import load_project_env
from policies_composer.search_connector import (
    ADMIN_IDENTITY, ADMIN_USERNAMES, admin_user_record, sync_admin_user,
)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", required=True, choices=ADMIN_USERNAMES)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--confirm-connector", type=int)
    parser.add_argument("--confirm-admin-group", action="store_true")
    args = parser.parse_args(argv)
    if args.write:
        if args.confirm_connector != 2 or not args.confirm_admin_group:
            parser.error("--write requires --confirm-connector 2 --confirm-admin-group")
    elif args.confirm_connector is not None or args.confirm_admin_group:
        parser.error("Confirmations require --write")
    record = admin_user_record(args.username)
    if not args.write:
        print(json.dumps({
            "mode": "DRY RUN - NO NETWORK OR WRITE",
            "connector": 2, "username": record["Username"],
            "globally_unique_id": record["GloballyUniqueId"],
            "external_identity": ADMIN_IDENTITY,
            "no_user_creation": True,
            "next": "Apply one username then inspect Interact response before continuing",
        }, indent=2))
        return 0
    load_project_env()
    print(json.dumps(sync_admin_user(args.username), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
