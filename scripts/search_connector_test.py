#!/usr/bin/env python3
"""Dry-run a single indexed policy; explicit write needs confirmed identity."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from policies_composer.config import load_project_env
from policies_composer.search_connector import TEST_IDENTITY, ADMIN_IDENTITY, document_for_policy, upload_one
from policies_composer.validate import validate_policies
from scripts.render_workflow import load_policies


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=ROOT / "data" / "policies.json")
    parser.add_argument("--policy-number", default="5067")
    parser.add_argument("--manual", default="Emergency Procedures")
    parser.add_argument("--external-identity",
                        help="Confirmed Interact external identity for test-user visibility")
    parser.add_argument("--write", action="store_true", help="Upsert ONE policy into connector 2")
    parser.add_argument("--admin-only", action="store_true",
                        help="Restrict this one policy to approved administrators")
    parser.add_argument("--all-authenticated", action="store_true",
                        help="Stage all-authenticated search visibility for ONE test policy")
    parser.add_argument("--confirm-all-authenticated", action="store_true",
                        help="Explicitly acknowledge broader search visibility")
    parser.add_argument("--confirm-connector", type=int)
    args = parser.parse_args(argv)

    if args.all_authenticated and args.write:
        parser.error("Employee-wide writes are disabled; use --admin-only")
    if args.admin_only and args.all_authenticated:
        parser.error("Choose only one audience")
    if args.admin_only:
        if args.external_identity or args.confirm_all_authenticated:
            parser.error("Admin-only mode uses the fixed administrator identity")
        if args.write and args.confirm_connector != 2:
            parser.error("--admin-only --write requires --confirm-connector 2")
    elif args.all_authenticated:
        if args.external_identity or args.confirm_all_authenticated:
            parser.error("Employee-wide mode is preview-only")
    else:
        if args.confirm_all_authenticated:
            parser.error("--confirm-all-authenticated is retired")
        if args.write and (args.confirm_connector != 2 or args.external_identity != TEST_IDENTITY):
            parser.error("--write requires --confirm-connector 2 and --external-identity " + TEST_IDENTITY)
    if args.confirm_connector is not None and not args.write:
        parser.error("--confirm-connector requires --write")
    load_project_env()
    policies = load_policies(args.snapshot)
    validate_policies(policies, minimum_count=415)
    selected = [p for p in policies
                if p.number == args.policy_number and p.manual == args.manual]
    if len(selected) != 1:
        raise RuntimeError(f"Expected exactly one matching policy, found {len(selected)}")
    identity = args.external_identity or "DRY_RUN_IDENTITY_NOT_VALIDATED"
    doc = document_for_policy(selected[0],
                              external_identity=ADMIN_IDENTITY if args.admin_only else ("" if args.all_authenticated else identity),
                              all_authenticated=args.all_authenticated)
    if not args.write:
        print(json.dumps({
            "mode": "DRY RUN - NO NETWORK OR WRITE",
            "connector_app_id": 2,
            "total_source_policies": len(policies),
            "selected": {
                "title": doc["Title"], "number": selected[0].number,
                "manual": selected[0].manual, "target_url": doc["Url"],
                "globally_unique_id": doc["GloballyUniqueId"],
                "author_name": doc["AuthorName"],
                "created_utc": doc["CreateDate"],
                "modified_utc": doc["ModifiedDate"],
            },
            "security": {
                "is_public": doc["IsPublic"], "external_identity_configured": bool(args.external_identity),
                "audience": ("ADMINISTRATORS ONLY" if args.admin_only else
                             "ALL INTERACT USERS (PREVIEW ONLY)" if args.all_authenticated else "TEST IDENTITY ONLY"),
                "permission_mapping_verified": False,
            },
            "next": "Confirm external-identity mapping and visibility before --write",
        }, indent=2))
        return 0
    result = upload_one(doc)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
