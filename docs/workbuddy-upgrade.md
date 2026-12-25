# WorkBuddy Skill upgrade acceptance (SQLite v1, v2 and v3)

The Skill ZIP embeds a CLI, so upgrading the repository does **not** automatically upgrade an already imported Skill. The schema v2 candidate in PR #3 (commit `e0f22bedc05040755e57b3b41a451e5ed5027c43`) migrates a v1 mailbox when the new CLI opens it. Older v1 CLI code intentionally rejects v2. Schema v3 (PR #14) introduces coordinated group-write protections; older v2 clients cannot newly open v3. Do not edit `PRAGMA user_version` or force a downgrade.

## Offline reproduction

Build from separately reviewed source checkouts using each checkout's existing builder (give each output a new absolute ZIP path):

- v1: `0e9c0ca36d7737bd4f190e43a2d9683425c332b7`
- v2 historical candidate: `e0f22bedc05040755e57b3b41a451e5ed5027c43`
- v3 reviewed candidate: `9049b37c8a7e10283b8331f11aaeddb0d56e543b` (rebuild against the final approved release SHA before release)

Then from the checkout containing this check:

```sh
python tools/check_workbuddy_upgrade.py --old-zip /path/to/reviewed-v1.zip --new-zip /path/to/reviewed-v2.zip --v3-zip /path/to/reviewed-v3.zip
```

**Only use locally built, reviewed archives:** this check runs their bundled Python code, with normal operating-system permissions (not a sandbox). It creates a disposable synthetic mailbox in a temporary directory and never accepts an existing mailbox path. It verifies the three pairwise migration rows (1→2, 1→3, 2→3) against these specific versions; it is not a general guarantee for future schemas or an actual WorkBuddy client test.

| Skill CLI | Mailbox | Expected |
| --- | --- | --- |
| v1 | v1 | Existing read/write works |
| v2 | v1 | Migrates to v2; exact existing groups, group events and message rows preserved (including an active claim and its lease) |
| v1 | v2 | Read and write fail closed, unchanged data |
| v2 | v2 | Reads, writes, exact replay creates no duplicate; v1 active claim can complete |
| v3 | v1 or v2 | Migrates to v3, preserves existing rows and v2 completion receipts |
| v1 or v2 | v3 | Fresh legacy read/write rejected without mutation |
| v3 | v3 | New writes and exact replay; legacy active claim can complete |

The historical two-ZIP command still works if `--v3-zip` is omitted. Each row additionally checks exact completion receipt preservation (v2→v3), no fabricated legacy v1 receipt, and an independent restored pre-upgrade backup readable by the matching old CLI. Fresh old clients must refuse the migrated mailbox without mutation. The core v3 controller tests separately cover already-open old group writers; stop all older writers before upgrade. This script does not establish real desktop acceptance or release authorization.

## Upgrade a real installation (manual, operator-reviewed)

1. Stop Postbox clients/agents and wait for active operations to finish. Make and verify a **local SQLite backup** using SQLite's backup mechanism when the mailbox is quiescent; do not copy just the main file while WAL writes may be active. Keep backups private and outside Git/cloud sync.
2. Build the new Skill ZIP from the final approved v3 source, review the three entries, and test all three migration rows; do not release intermediate v2. Preserve the old ZIP separately if rollback is needed.
3. Replace/reimport the existing Skill in the official WorkBuddy desktop UI only with human approval. Confirm the actual client and interpreter version and that the imported skill references the new CLI. Use a disposable test workspace first; the exact desktop replacement workflow remains unverified.
4. After a successful synthetic test, authorize opening the intended mailbox with the new version. This can migrate it; the old Skill will no longer open it. Verify expected data and role readback. Do not resume mixed old/new clients.
5. If the upgrade must be rolled back, stop all writers and restore the verified pre-upgrade backup as a separate reviewed operation. Preserve the migrated database to reconcile any new work; never silently discard post-upgrade events.

The script deliberately never opens a real mailbox, does not install WorkBuddy, and makes no model or network calls.
