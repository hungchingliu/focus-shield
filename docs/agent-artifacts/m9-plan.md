# Milestone M9 Plan — Real iPhone Screen Time (`ios-screentime`) via macOS `knowledgeC.db`

> **Branch:** `feat/m9` (synced with `main` `c6d3adf`; keeps `main` and `v1.0.0` clean).

## 1. Architecture & Data Flow

Extends the existing macOS Edge Collector (`services/collector/`) to read Apple's synced **Screen Time (`CoreDuet`)** database (`~/Library/Application Support/Knowledge/knowledgeC.db`) without building or paying $99/yr for a native iOS Swift app:

1. **Safe Read-Only Snapshot**: Copies `knowledgeC.db` (+ `-wal` / `-shm`) into a short-lived temp directory before opening `mode=ro` to prevent `SQLITE_BUSY` locks and guarantee Apple's live CoreDuet DB is never mutated.
2. **Zero Double-Counting With MacBook**: Filters strictly to remote synced iOS devices (`ZSOURCE.ZDEVICEID IS NOT NULL AND TRIM(ZSOURCE.ZDEVICEID) != ''`), excluding local MacBook rows (`ZDEVICEID IS NULL`) already tracked by `macos-window` and `browser-ext`.
3. **Incremental Watermark + Idempotent Backfill**: Stores `ios_knowledge_last_z_pk` in `~/.focus-shield/spool.db` (`collector_state` table) alongside deterministic UUIDv5 `event_id` generation and UTC midnight splitting (`split_event_at_utc_midnight`).
4. **Opt-In & Permission-Aware**: Disabled by default (`enable_ios_screentime = false`), with a `focus-shield-collector ios-check` pre-flight diagnostic verifying Full Disk Access, schema presence, and discovered iOS devices.

## 2. Deliverables

- `services/collector/src/focus_shield_collector/ios_bundles.py` (curated iOS bundle ID & Apple hardware model resolver + user overrides)
- `services/collector/src/focus_shield_collector/ios_knowledge.py` (safe snapshot reader, Cocoa epoch conversion, `/app/usage` + optional domain-only `/app/webUsage`, privacy filtering, diagnostics)
- `services/collector/src/focus_shield_collector/{spool.py,config.py,runner.py,cli.py}` (`collector_state` table, opt-in iOS config, periodic `sync_ios_once()`, `ios-check` & `ios-sync` subcommands)
- `services/collector/tests/test_ios_knowledge.py`
- `infra/terraform/iam.tf` (add `raw/ios-screentime/*` to write-only collector S3 IAM policy)
- `Makefile`, `scripts/verify_m9_ios.sh`, `docs/RUNBOOK.md`, `README.md`
