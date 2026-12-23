# M9 — Real iPhone Screen Time (`ios-screentime`) via macOS `knowledgeC.db`

- **Date**: 2026-12-23
- **Status**: Complete (on branch `feat/m9`)
- **Archived Artifacts**: `docs/agent-artifacts/m9-plan.md`, `docs/agent-artifacts/m9-walkthrough.md`

## Goal
Add real iPhone Screen Time telemetry (`source="ios-screentime"`) to FocusShield without building a native iOS app by reading Apple's iCloud-synced `CoreDuet` database (`knowledgeC.db`) safely from the macOS Edge Collector.

## What Was Built
- **`services/collector/src/focus_shield_collector/ios_bundles.py`**: Curated iOS Bundle ID → `(app_name, ActivityCategory)` catalog (`Threads`, `Instagram`, `Facebook`, `YouTube`, `TikTok`, `X`, `LINE`, `Slack`, `Notion`, `Safari`, etc.), Apple hardware model mapper (`ZSYNCPEER.ZMODEL` → friendly iPhone/iPad names), sensitive iOS bundle denylist (`1Password`, `Bitwarden`, `SpringBoard`, `Passwords`), and user override support.
- **`services/collector/src/focus_shield_collector/ios_knowledge.py`**: Temp-snapshot read-only SQLite reader (`knowledgeC.db` + `-wal`/`-shm`), Cocoa epoch (`+978307200`) → UTC conversion, strict remote-device filter (`ZSOURCE.ZDEVICEID IS NOT NULL` to avoid double-counting MacBook), optional domain-only iOS Safari `/app/webUsage` capture, UTC midnight splitting, deterministic UUIDv5 IDs, and `inspect_knowledge_db()` pre-flight diagnostics.
- **`services/collector/src/focus_shield_collector/{spool.py,config.py,runner.py,cli.py}`**: Added `collector_state` watermark table in SQLite WAL spool, opt-in `enable_ios_screentime` config (`default = false`), periodic `sync_ios_once()` loop inside `CollectorRunner`, and `ios-check` + `ios-sync [--days N] [--flush] [--reset-watermark]` CLI subcommands.
- **`infra/terraform/iam.tf`**: Extended the write-only `focus-shield-edge-collector` S3 IAM policy to include `raw/ios-screentime/*`.
- **`Makefile`, `scripts/verify_m9_ios.sh`, `docs/RUNBOOK.md`, `README.md`**: Added `make ios-check`, `make ios-sync`, `make verify-m9`, full E2E verification script, and setup documentation.

## Key Decisions & Trade-offs
- **Temp-copy read-only snapshot over live DB handle**: Eliminates `SQLITE_BUSY` contention with macOS `CoreDuet` and guarantees Apple's live database is never mutated.
- **Strict `ZSOURCE.ZDEVICEID IS NOT NULL` exclusion**: Prevents double-counting local MacBook usage alongside `macos-window` + `browser-ext`.
- **Opt-in by default (`enable_ios_screentime = false`)**: Keeps Linux CI and Macs without macOS Full Disk Access error-free until the operator runs `make ios-check` and enables it.

## Verification Evidence
- `.venv/bin/ruff check . && .venv/bin/mypy libs services && .venv/bin/pytest` → 0 lint errors, 0 mypy errors across 73 source files, 73 tests passed.
- `npm --prefix services/web-ui run lint && build` & `npm --prefix services/browser-ext run lint && test && build` → all passed.
- `scripts/verify_m4_iac.sh` → Terraform root + bootstrap valid, Helm default (30) + split 3-plane (33) manifests valid, 6 CI + 3 CD jobs valid.
- `scripts/verify_m9_ios.sh` (live local 11-service stack) → **PASS** (`ch_rows=3`, `live_alerts=1` `doomscrolling_streak`, `privacy_leaks=0`, incremental watermark verified).

## Lessons Learned / Next Slice
- Modern macOS versions require **Full Disk Access** for reading `~/Library/Application Support/Knowledge/knowledgeC.db`; `make ios-check` surfaces exact setup guidance before enabling continuous sync.
- **Next slice (M10 ideas)**: Google Calendar / `.ics` Airflow pull DAG (planned focus blocks vs. actual screen time), macOS Biome fallback reader if Apple migrates future macOS Screen Time out of `knowledgeC.db`, or an AI weekly focus coach powered by ClickHouse/Postgres rollups.
