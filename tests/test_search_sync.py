import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from policies_composer.models import Policy
from policies_composer.search_sync import (
    active_policy, document_fingerprint, empty_state, make_plan,
    validate_snapshot_timestamp, migrate_legacy_state, AUDIENCE,
)
from policies_composer.search_connector import TEST_IDENTITY, ADMIN_IDENTITY, document_for_policy
from scripts.sync_search import read_state, save_state, run_sync


def policy(suffix, status="Active", *, title=None):
    return Policy(
        title=title or "Emergency Eyewash",
        number="5067" + str(suffix),
        manual="Emergency Procedures",
        deep_link=("https://performancehq.gracehill.com/auth/policy_deep_link_redirect?"
                   f"manual_id=9662&policy_id={540867 + suffix}&subdomain=birchstone"),
        notion_page_id=f"notion-{suffix}",
        created_time="2026-11-19T16:56:00Z",
        last_edited_time="2026-11-19T17:37:00Z",
        status=status,
    )


class StatusSyncTests(unittest.TestCase):
    def test_only_exact_active_is_indexed(self):
        policies = [policy(1, "Active"), policy(2, "Inactive"),
                    policy(3, "Draft"), policy(4, "Archived"),
                    policy(5, ""), policy(6, "active")]
        plan = make_plan(policies, empty_state(), minimum_total=1)
        self.assertEqual(plan["active"], 1)
        self.assertEqual(len(plan["upsert"]), 1)
        self.assertEqual(plan["statuses"]["Inactive"], 1)
        self.assertTrue(active_policy(policies[0]))
        self.assertFalse(active_policy(policies[-1]))

    def test_nonactive_without_policy_fields_is_safe(self):
        inactive = Policy(title="", number="", manual="", deep_link="",
                          notion_page_id="inactive-one", status="Draft")
        plan = make_plan([policy(1), inactive], empty_state(), minimum_total=1)
        self.assertEqual(plan["active"], 1)

    def test_transition_active_to_inactive_deletes_indexed_id(self):
        p = policy(1)
        document = document_for_policy(p, all_authenticated=True)
        gid = document["GloballyUniqueId"]
        state = empty_state()
        state["indexed"][gid] = document_fingerprint(document)
        plan = make_plan([policy(1, "Inactive"), policy(2)],
                         state, minimum_total=1)
        self.assertEqual(plan["delete"], [gid])
        self.assertEqual(len(plan["upsert"]), 1)

    def test_archive_disappears_from_notion_snapshot(self):
        p = policy(1)
        doc = document_for_policy(p, external_identity=TEST_IDENTITY)
        state = empty_state()
        state["indexed"][doc["GloballyUniqueId"]] = document_fingerprint(doc)
        plan = make_plan([policy(2)], state, minimum_total=1)
        self.assertEqual(plan["delete"], [doc["GloballyUniqueId"]])

    def test_identical_document_skipped_but_changed_title_updated(self):
        p = policy(1)
        doc = document_for_policy(p, all_authenticated=True)
        state = empty_state()
        state["indexed"][doc["GloballyUniqueId"]] = document_fingerprint(doc)
        unchanged = make_plan([p], state, minimum_total=1)
        self.assertEqual(unchanged["upsert"], [])
        self.assertEqual(unchanged["unchanged"], 1)
        changed = make_plan([policy(1, title="Revised Policy")],
                            state, minimum_total=1)
        self.assertEqual(len(changed["upsert"]), 1)

    def test_missing_status_does_not_delete_entire_index(self):
        policies = [policy(n, "Draft") for n in range(20)]
        state = empty_state()
        for p in policies:
            p_active = policy(int(p.notion_page_id.split("-")[1]))
            doc = document_for_policy(p_active, all_authenticated=True)
            state["indexed"][doc["GloballyUniqueId"]] = document_fingerprint(doc)
        with self.assertRaisesRegex(ValueError, "No Active"):
            make_plan(policies, state, minimum_total=1)

    def test_mass_deletion_guard(self):
        policies = [policy(1)]
        state = empty_state()
        for n in range(2, 32):
            doc = document_for_policy(policy(n), all_authenticated=True)
            state["indexed"][doc["GloballyUniqueId"]] = document_fingerprint(doc)
        with self.assertRaisesRegex(ValueError, "Large deletion"):
            make_plan(policies, state, minimum_total=1)

    def test_duplicate_notion_ids_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            make_plan([policy(1), policy(1)], empty_state(), minimum_total=1)

    def test_invalid_state_rejected(self):
        invalid = empty_state()
        invalid["audience"] = "incorrect-audience"
        with self.assertRaisesRegex(ValueError, "mismatch"):
            make_plan([policy(1)], invalid, minimum_total=1)

    def test_all_user_payload_and_stable_policy_id(self):
        plan = make_plan([policy(1)], empty_state(), minimum_total=1)
        doc = plan["upsert"][0][1]["document"]
        self.assertTrue(doc["IsPublic"])
        self.assertEqual(doc["ExternalIdentities"], [])
        # The already-public Emergency Eyewash pilot is safely updated via
        # the same Notion-derived ID, not re-created under a new ID.
        self.assertEqual(doc["GloballyUniqueId"], "birchstone-policy:notion-1")

    def test_legacy_test_state_migration_preserves_ids_and_forces_update(self):
        p = policy(1)
        old_doc = document_for_policy(p, external_identity=TEST_IDENTITY)
        legacy = {
            "version": 1, "connector_id": 2, "identity": TEST_IDENTITY,
            "indexed": {old_doc["GloballyUniqueId"]: document_fingerprint(old_doc)},
        }
        migrated = migrate_legacy_state(legacy)
        self.assertEqual(migrated["audience"], AUDIENCE)
        plan = make_plan([p], migrated, minimum_total=1)
        self.assertEqual(len(plan["upsert"]), 1)
        self.assertEqual(plan["delete"], [])
        self.assertTrue(plan["upsert"][0][1]["document"]["IsPublic"])

    def test_legacy_public_state_migrates_to_current_audience(self):
        public = document_for_policy(policy(1), all_authenticated=True)
        state = {"version": 2, "connector_id": 2,
                 "audience": "all-authenticated-interact-users",
                 "indexed": {public["GloballyUniqueId"]: document_fingerprint(public)}}
        migrated = migrate_legacy_state(state)
        plan = make_plan([policy(1)], migrated, minimum_total=1)
        self.assertEqual(len(plan["upsert"]), 0)
        self.assertEqual(plan["unchanged"], 1)

    def test_existing_admin_index_migrates_and_reindexes_same_id(self):
        p = policy(1)
        old_doc = document_for_policy(p, external_identity=ADMIN_IDENTITY)
        old = {"version": 3, "connector_id": 2, "audience": ADMIN_IDENTITY,
               "indexed": {old_doc["GloballyUniqueId"]:
                           document_fingerprint(old_doc)}}
        migrated = migrate_legacy_state(old)
        self.assertEqual(migrated["audience"], AUDIENCE)
        plan = make_plan([p], migrated, minimum_total=1)
        self.assertEqual(len(plan["upsert"]), 1)
        self.assertEqual(plan["upsert"][0][0], old_doc["GloballyUniqueId"])
        self.assertEqual(plan["delete"], [])
        self.assertTrue(plan["upsert"][0][1]["document"]["IsPublic"])
        self.assertEqual(plan["upsert"][0][1]["document"]["ExternalIdentities"], [])

    def test_migrated_state_retains_obsolete_ids_for_deletion(self):
        old_active = document_for_policy(policy(1), external_identity=ADMIN_IDENTITY)
        legacy = {"version": 3, "connector_id": 2, "audience": ADMIN_IDENTITY,
                  "indexed": {old_active["GloballyUniqueId"]:
                              document_fingerprint(old_active)}}
        plan = make_plan([policy(2)], migrate_legacy_state(legacy),
                         minimum_total=1)
        self.assertEqual(plan["delete"], [old_active["GloballyUniqueId"]])

    def test_admin_state_identity_mismatch_rejected(self):
        with self.assertRaisesRegex(ValueError, "administrator"):
            migrate_legacy_state({"version": 3, "connector_id": 2,
                                  "audience": "unknown",
                                  "indexed": {"birchstone-policy:x": "a" * 64}})

    def test_invalid_legacy_migration_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unrecognized"):
            migrate_legacy_state({
                "version": 1, "connector_id": 3, "identity": TEST_IDENTITY,
                "indexed": {},
            })

    def test_employee_wide_sync_cli_write_gate(self):
        from scripts.sync_search import main
        with self.assertRaises(SystemExit):
            main(["--apply"])
        with self.assertRaises(SystemExit):
            main(["--apply", "--confirm-connector", "2", "--confirm-admin-group"])

    def test_cli_fetch_dry_run_reaches_planner_without_confirmations(self):
        from scripts.sync_search import main
        with patch("scripts.sync_search.run_sync") as sync:
            main(["--fetch"])
        sync.assert_called_once_with(fetch=True, apply=False, minimum_total=350)

    def test_cli_rejects_admin_confirmation_without_apply(self):
        from scripts.sync_search import main
        with self.assertRaises(SystemExit):
            main(["--fetch", "--confirm-all-intranet-users"])
        with self.assertRaises(SystemExit):
            main(["--confirm-connector", "2"])

    def test_cli_admin_apply_requires_both_confirmations(self):
        from scripts.sync_search import main
        with patch("scripts.sync_search.run_sync") as sync:
            main(["--fetch", "--apply", "--confirm-connector", "2",
                  "--confirm-all-intranet-users"])
        sync.assert_called_once_with(fetch=True, apply=True, minimum_total=350)

    def test_timestamp_freshness(self):
        validate_snapshot_timestamp(datetime.now(timezone.utc).isoformat())
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_snapshot_timestamp(
                (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
            )

    def test_persistent_state_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "search_sync_state.json"
            state = empty_state()
            state["indexed"]["birchstone-policy:a"] = "f" * 64
            save_state(state, path)
            self.assertEqual(read_state(path), state)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_default_state_path_uses_current_module_setting(self):
        import scripts.sync_search as module
        with tempfile.TemporaryDirectory() as temp:
            alternate = Path(temp) / "alternate_state.json"
            with patch.object(module, "STATE", alternate):
                self.assertEqual(read_state(), empty_state())
                saved = empty_state()
                saved["indexed"]["birchstone-policy:test"] = "a" * 64
                save_state(saved)
                self.assertEqual(read_state(), saved)
                self.assertTrue(alternate.exists())

    def test_dry_run_does_not_mutate_existing_state(self):
        import scripts.sync_search as module
        with tempfile.TemporaryDirectory() as temp:
            snapshot = Path(temp) / "policies.json"
            current = policy(1)
            snapshot.write_text(json.dumps({
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "policies": [{
                    "title": current.title, "number": current.number,
                    "manual": current.manual, "deep_link": current.deep_link,
                    "notion_page_id": current.notion_page_id,
                    "created_time": current.created_time,
                    "last_edited_time": current.last_edited_time,
                    "status": current.status, "keywords": [],
                }],
            }))
            state_path = Path(temp) / "search_sync_state.json"
            initial = empty_state()
            doc = document_for_policy(current, all_authenticated=True)
            initial["indexed"][doc["GloballyUniqueId"]] = document_fingerprint(doc)
            save_state(initial, state_path)
            original_bytes = state_path.read_bytes()
            with patch.object(module, "SNAPSHOT", snapshot), \
                 patch.object(module, "STATE", state_path), \
                 patch.object(module, "LOCK", Path(temp) / "lock"), \
                 patch.object(module, "load_project_env"), \
                 patch.object(module, "update_documents") as update, \
                 patch.object(module, "delete_documents") as delete, \
                 patch("builtins.print"):
                plan = run_sync(minimum_total=1)
            self.assertEqual(plan["unchanged"], 1)
            self.assertEqual(plan["new_or_changed"], 0)
            self.assertEqual(state_path.read_bytes(), original_bytes)
            update.assert_not_called()
            delete.assert_not_called()

    def test_all_user_apply_refuses_missing_index_state(self):
        import scripts.sync_search as module
        with tempfile.TemporaryDirectory() as temp:
            snapshot = Path(temp) / "policies.json"
            snapshot.write_text(json.dumps({
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "policies": [{
                    "title": "Example", "number": "123",
                    "manual": "Manual", "deep_link": policy(1).deep_link,
                    "notion_page_id": "notion-1",
                    "created_time": "2026-11-19T16:56:00Z",
                    "last_edited_time": "2026-11-19T17:37:00Z",
                    "status": "Active", "keywords": [],
                }],
            }))
            with patch.object(module, "SNAPSHOT", snapshot), \
                 patch.object(module, "STATE", Path(temp) / "state.json"), \
                 patch.object(module, "LOCK", Path(temp) / "lock"), \
                 patch.object(module, "load_project_env"), \
                 patch.object(module, "update_documents") as update, \
                 patch("builtins.print"):
                with self.assertRaisesRegex(ValueError, "existing indexed state"):
                    run_sync(apply=True, minimum_total=1)
                update.assert_not_called()

    def test_default_sync_dry_run_never_writes_to_interact(self):
        with tempfile.TemporaryDirectory() as temp:
            snapshot = Path(temp) / "policies.json"
            snapshot.write_text(json.dumps({
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "policies": [{
                    "title": "Emergency Eyewash", "number": "50671",
                    "manual": "Emergency Procedures",
                    "deep_link": policy(1).deep_link,
                    "notion_page_id": "notion-1",
                    "created_time": "2026-11-19T16:56:00Z",
                    "last_edited_time": "2026-11-19T17:37:00Z",
                    "status": "Active", "keywords": [],
                }]
            }))
            import scripts.sync_search as module
            with patch.object(module, "SNAPSHOT", snapshot), \
                 patch.object(module, "STATE", Path(temp) / "state.json"), \
                 patch.object(module, "LOCK", Path(temp) / "lock"), \
                 patch.object(module, "load_project_env"), \
                 patch.object(module, "update_documents") as update, \
                 patch.object(module, "delete_documents") as delete, \
                 patch("builtins.print"):
                result = run_sync(minimum_total=1)
            self.assertEqual(result["new_or_changed"], 1)
            update.assert_not_called()
            delete.assert_not_called()


if __name__ == "__main__":
    unittest.main()
