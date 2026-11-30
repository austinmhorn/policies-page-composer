# Policies Page Composer

Standalone **DB.Policies → searchable Interact policy directory** project, designed to mirror the Property Details Composer workflow without changing the production Property Data Engine.

**Current stage: Go extraction, Python rendering, and one-time Interact page creation.** The page creation tool requires explicit approval and creates only a new page. Updating/publishing existing pages, Portal task registration, and automation are not enabled.

## Architecture

```text
Notion DB.Policies
    ↓
Go: cmd/policies-fetch
    ├── internal/notionapi/     (stateless pagination + auth)
    └── internal/policies/      (type-aware policy normalization)
    ↓
data/policies.json             (gitignored normalized snapshot)
    ↓
Python: scripts/render_workflow.py
    ├── validate required fields, links, duplicates and minimum count
    ├── output/policies.preview.html (standalone preview)
    ├── output/policies.fragment.html (scoped Interact HTML)
    └── output/render_manifest.json
```

The original PDE `notionapi/notionapi.go` was used as a design reference (pagination and Notion property extraction). This project's client is independent and has **no dependency on PDE's config.json, API response file, token globals, or execution**. No shared Go module or PDE code change has been made yet. Once validated, a separate shared-client refactor can be considered.

## Setup

Go 1.22+ and Python 3.10+ are required. Install Python dependencies with `python -m pip install -r requirements.txt` (or use the existing shared engines venv, which contains `requests` and `python-dotenv`).

Give the Notion integration read access to DB.Policies. Store `NOTION_TOKEN` and **exactly one** of `NOTION_DATA_SOURCE_ID` (current Notion API) or `NOTION_DATABASE_ID` (legacy API) in `secrets/.env`. The Interact and render scripts automatically load this file using `python-dotenv` with `override=True`, so special characters in credentials are preserved even if a shell was previously sourced incorrectly.

```bash
python3 scripts/render_workflow.py --minimum-count 371
```

The Go fetcher uses Notion API version 2025-09-03 for data sources and 2022-06-28 for legacy database queries. It retrieves all pages with cursor pagination and produces a `data/policies.json` snapshot. The Python layer validates and renders that snapshot. Keep tokens in a protected environment, never in the repository.

Alternatively fetch without rendering:

```bash
go run ./cmd/policies-fetch --output data/policies.json
python3 scripts/render_workflow.py --policies-json data/policies.json --minimum-count 371
```

## Test (offline)

```bash
go test ./...
python3 -m unittest discover -s tests -v
python3 scripts/render_workflow.py --fixture examples/notion_fixture.json --minimum-count 1
```

## DB.Policies schema

| Property | Expected Notion type | Use |
|---|---|---|
| Name | title | Policy name |
| Number | rich_text or number | Identifier preserved as text (e.g. `1.10 Entrata`) |
| Manual | select or multi_select | Directory grouping |
| Deep Link | url | Grace Hill redirect link |
| Keywords | multi_select or rich_text | Optional search terms |
| Status | status or select | Only Active is indexed by Workplace Search |

Deep links are validated against `https://performancehq.gracehill.com/auth/policy_deep_link_redirect`, including nonempty `manual_id`, `policy_id`, and the `birchstone` subdomain.

Generated snapshots, previews and credentials are gitignored. Do not commit live Notion data or tokens.

## Create a new pure-HTML Interact page (one-time setup)

The separate `scripts/create_page.py` follows Property Details Composer's `scripts/create_test_page.py` and its Interact `POST /api/page/composer` contract. It creates a published, non-public, pure HTML page containing only an initial **Policy Library** placeholder. It does **not** overwrite existing pages or run the Go extractor.

Obtain the correct **Policies** category and top-section IDs from Interact. Do not assume that Property Details' category/section IDs are appropriate. Run a no-network payload preview:

```bash
python3 scripts/create_page.py --category-ids 123 --top-section-ids 456
```

The numeric IDs in this example are placeholders; replace them with actual approved IDs. The preview does not require API credentials and prints the proposed page payload.

For one-time creation, securely configure `INTERACT_API_DOMAIN`, `INTERACT_TENANT_GUID`, `INTERACT_API_KEY`, `INTERACT_API_SECRET`, and `INTERACT_PERSON_ID`. Then run:

```bash
python3 scripts/create_page.py \
  --category-ids ACTUAL_CATEGORY_ID \
  --top-section-ids ACTUAL_TOP_SECTION_ID \
  --create \
  --confirm-title "Birchstone Policy Library"
```

`--create` initiates **an actual Interact publication**, so review the destination category/section and payload first. It requires an exact title confirmation; it does not silently default to creating a page. The script prints the Interact response to identify the new page ID. Record that ID separately before implementing guarded updates. This page is a placeholder; the full searchable directory requires Interact-specific asset work.

`--html-file` can supply a reviewed plain HTML fragment instead of the placeholder, but is optional and not used in the normal first-page setup.

## Confirmed Interact page destination

The one-time page creation request returned:

```json
{"ContentId":2194,"VersionId":2042,"Acknowledged":true}
```

**Policies destination ContentId: 2194**. This is distinct from **Property Details: 2186**.
The deployment-specific configuration is recorded in `config/interact_target.json`.
Verify in Interact that content 2194 is the new pure-HTML Policy Library page before
enabling updates; the creation response acknowledges success but does not itself
prove the latest-page retrieval contract.

The policy composer does not currently implement page updates or automated
publishing. A future publisher must validate its target against the Policies-only
configuration, reject page 2186, verify the rendered manifest, and require
explicit authorization.

## Verify the newly created Interact target (read-only)

After creating content 2194, first verify Interact's latest composer metadata
without creating or modifying a page:

```bash
cd ~/policies-page-composer
/home/birchstonereporting/shared-venvs/data-engines/bin/python scripts/verify_interact_page.py
```

This script reads `config/interact_target.json`, authenticates, and performs
`GET /api/page/2194/composer/latest`. It checks that the returned content ID,
title, content type, and Block Editor flag match the expected Policies-only
destination. If the API omits an identifying field, verification fails closed
until we inspect the tenant's actual metadata format.

**Credential caution:** Do not `source` the `.env` file: shell interpretation can alter special characters in the API secret. The scripts load `policies-page-composer/secrets/.env` directly via `python-dotenv`, overriding stale exported values. The file is gitignored; keep its permissions at `0600`. The Notion database/data-source ID remains to be configured for DB.Policies.

## Fragment vs preview

The local preview is a complete HTML document; the Interact fragment is an
HTML snippet with a single `data-policies-page` container, scoped styles and
scoped JavaScript. It does not style the Interact document globally. Rendering
does **not** update page 2194 and a publish command does not yet exist.

## Safety and follow-up phases

- Current output is a **standalone local preview** containing embedded CSS/JS. Before Interact publishing, move assets into `birchstone-interact-customization/policies/` and generate an Interact-compatible fragment.
- A **page-update publishing** entrypoint does not exist yet. One-time page creation is provided separately. Any new publisher must require an explicitly allowlisted destination (never Property Details page 2186), validate the saved manifest/content hash and refuse stale or unexpected snapshots.
- Register Portal render/preview/publish actions only after a verified live Notion fetch and Interact staging test.
- Scheduled rendering should be enabled separately from unattended publishing.
- When a shared Go notion client is justified, migrate PDE under its own tests and change-control process; do not modify the existing PDE in this project.

## Manual publishing (separate approval required)

After a successful live Go extraction and render (minimum 415 policies) and
review of `output/policies.preview.html`, verify the saved artifact and
Interact target without updating anything:

```bash
/home/birchstonereporting/shared-venvs/data-engines/bin/python scripts/publish_policies.py
```

This dry run checks: pinned target 2194; pure HTML page metadata; live-Notion
source; at least 415 rendered records; record-count match; intact SHA-256
manifest; a render no older than 24 hours; and Interact page metadata required
by the update API. A fixture render or a modified fragment cannot be published.

**Only after reviewing the preview**, explicitly publish using:

```bash
/home/birchstonereporting/shared-venvs/data-engines/bin/python scripts/publish_policies.py --publish --confirm-page-id 2194
```

This sends `PUT /api/page/2194/composer`, preserving the existing page's
metadata using the Property Details Composer update contract. Notifications
are disabled. It does not modify Property Details page 2186 and does not
register any Portal automation. The `publishing_enabled: false` configuration
continues to indicate that **automatic publishing is disabled**; a manual,
explicitly confirmed update is the only path.

## Workplace Search connector 2 (one-policy testing only)

Interact custom connector **Birchstone Policies** has application ID **2**
(`/InteractV7/SearchApp/Edit/2`). It is independent of the HTML Page Composer
destination `2194`.

The new API requires `X-ApiKey` (the custom connector's secret) and
`X-Tenant` (the existing tenant GUID); it does **not** reuse the Page Composer
API key/secret. Store `POLICIES_SEARCH_SECRET_KEY` securely in
`secrets/.env`. Do not `source` this file or commit it.

First run the offline, **no-network** single-policy preview:

```bash
python scripts/search_connector_test.py
```

The default test selects Emergency Eyewash / 5067 from the validated
415-record Go snapshot. It emits a preview of the target URL, stable ID, and
proposed permissions, but performs **no upload**.

**Security gate:** Connector search records do not inherit Interact page
2194's permissions. Interact matches an existing user by email through
`PUT /api/search/connector/2/users/addupdate`, so we first associate the
confirmed account `austinhorn@birchstoneres.com` with the connector-local
identity `birchstone-policies-test`.

Preview, without contacting Interact:

```bash
python scripts/sync_test_identity.py
```

After reviewing the preview, explicitly synchronize this **one** existing user:

```bash
python scripts/sync_test_identity.py --write --confirm-connector 2 \\
  --confirm-email austinhorn@birchstoneres.com
```

The API must return this user record in `Added` or `Updated` (not `NotFound`)
before the document test. No user provisioning, bulk user sync, or deletion
sessions are performed. The `GloballyUniqueId` and `DeletionMode: Explicit`
allow safe future changes without session cleanup.

Only after that validation, one authorized record may be tested using:

```bash
python scripts/search_connector_test.py \\
  --external-identity birchstone-policies-test \\
  --write --confirm-connector 2
```

This performs one `PUT /api/search/connector/2/docs/addupdate` with
`IsPublic:false`, one `ExternalIdentities` value, and a stable
`GloballyUniqueId` derived from the Notion page ID. It checks the API
acknowledgement and refuses partial-error responses. No bulk upload, delete,
sync session, or user sync is implemented. Those require a separately approved
rollout plan and visibility test.

Official reference: https://developer.interactsoftware.com/custom-connectors-api

### Interact Support fix: mandatory document dates and author

Interact Support confirmed that connector 2's document upsert failed while
saving `ModifiedDate`. The document payload now includes `AuthorId: null`,
`AuthorName: "Birchstone Policies"`, `CreateDate`, and `ModifiedDate`.
The dates come **only** from Notion's page `created_time` and
`last_edited_time`, converted to UTC `YYYY-MM-DDTHH:MM:SSZ`, not
from the time of export or arbitrary sample values. The script fails closed
on an old snapshot missing these fields.

After pulling new code, refresh the Go snapshot via the existing workflow
(read-only Notion fetch; this does not publish or index):

```bash
python scripts/render_workflow.py --minimum-count 415
python scripts/search_connector_test.py
```

Check that the dry-run output shows the real `created_utc` and
`modified_utc` timestamps for Emergency Eyewash. Confirm its
`doc_exists` state before submitting a single test write:

```bash
python scripts/check_search_document.py
python scripts/search_connector_test.py --external-identity birchstone-policies-test \\
  --write --confirm-connector 2
```

Only the confirmed test identity receives access. Do not publish page 2194
or initiate bulk indexing as part of this diagnostic.


## Status-driven Workplace Search synchronization — policy administrators only

**Access decision (2026-11-30):** initial 410-policy rollout is restricted
to four Interact usernames: `BR568`, `BR861`, `BR948`, and `BR542`.
Emails are not required. Interact's connector API matches `Username`
against an existing account; it never creates a new user. Every policy
uses `IsPublic:false` and `ExternalIdentities:["birchstone-policy-admins"]`.
The previously tested all-employee audience is **retired**.

### First: provision one approved administrator at a time

Dry-run: `python scripts/sync_policy_admin.py --username BR948`

Apply exactly one approved username:

```bash
python scripts/sync_policy_admin.py --username BR948 --write \
  --confirm-connector 2 --confirm-admin-group
```

Repeat **one at a time**, only after checking `acknowledged:true`, for
`BR568`, `BR861`, and `BR542`. Fail closed on NotFound or partial errors.
These are connector-scoped external identities, not real Interact groups.
Adding/removing an administrator requires a separate explicit user-identity
update; do not enable user sync sessions or bulk profile changes.

### Restrict the existing Emergency Eyewash pilot

**Important:** the prior pilot used `IsPublic:true` until overwritten.
Once BR948 membership succeeds, preview and update this single policy:

```bash
python scripts/search_connector_test.py --admin-only
python scripts/search_connector_test.py --admin-only --write --confirm-connector 2
```

Verify BR948 can search Emergency Eyewash, and that a regular employee
without the admin identity **cannot**. Do not proceed if that fails.

### Status-aware dry-run and guarded bulk publication

Only Notion status exactly `Active` is indexed. All other statuses are
excluded; previously indexed now-inactive records are deleted.

```bash
python scripts/sync_search.py --fetch
```

After verifying all four admin accounts resolve and the one-policy
negative-permission test passes, an explicit manual bulk operation is:

```bash
python scripts/sync_search.py --fetch --apply \
  --confirm-connector 2 --confirm-admin-group
```

All-employee `--confirm-all-employees` writes are disabled. The index uses
stable Notion IDs, ten-record batches, per-batch atomic state, an exclusive
lock, minimum 350 records, validation and mass-deletion safeguards. State
is stored in gitignored `data/search_sync_state.json`; legacy test-only
or public-audience tracking data is migrated safely by reindexing restricted
documents. An initially absent state cannot discover historical inactive
documents unless they were tracked previously. Keep a backup across VM
moves. Page 2194 is not modified.

**Portal automation:** no schedule is enabled yet. Future scheduler options
are Hourly and Every X Hours; proposed first interval is 4 hours.
## Employee-wide search pilot (single record; not bulk indexing)

The intended audience is **all authenticated Birchstone employees**. Interact's
`IsPublic: true` connector document setting makes a record broadly visible
within Interact search without assigning a separate connector external identity
to every employee. This does **not** change Grace Hill's own access controls.
Before bulk indexing, verify the pilot from a second ordinary employee account
and attempt access while logged out to ensure the expected authentication gate.

To preview the one-record permissions change without writing:

```bash
python scripts/search_connector_test.py --all-authenticated
```

To update **only** Emergency Eyewash in connector 2, after reviewing the
preview and the policy's current indexed state:

```bash
python scripts/search_connector_test.py --all-authenticated --write \
  --confirm-connector 2 --confirm-all-authenticated
```

This uses the existing stable document ID, so the record is updated rather
than duplicated. This deliberately does **not** enable employee-wide bulk
sync or Portal automations; `scripts/sync_search.py` is still gated to the
test-only identity. The two operations must not be mixed until the employee
visibility pilot is confirmed and the sync-state migration has been planned.
