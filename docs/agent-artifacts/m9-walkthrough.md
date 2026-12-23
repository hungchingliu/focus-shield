# Milestone M9 Walkthrough — Real iPhone Screen Time (`ios-screentime`) via macOS `knowledgeC.db`

- **Date:** 2026-12-23
- **Branch:** `feat/m9`
- **Verification Script:** `scripts/verify_m9_ios.sh` (`make verify-m9`)

## Verification Results

### 1. Static Quality & Unit Test Gates
- `ruff check .` → **All checks passed!**
- `mypy libs services` → **Success: no issues found in 75 source files** (strict mode)
- `pytest` → **75 passed** (including `test_ios_knowledge.py` & `test_ios_biome.py` covering CoreDuet `knowledgeC.db`, pure-Python Apple Biome SEGB v2 binary framing + protobuf decoding, local Mac exclusion, iOS bundle ID & model resolution, `/app/webUsage` domain stripping, UTC midnight splitting, incremental watermarks, and UUIDv5 replay idempotency)
- Verified live on macOS 15+ via `make ios-check` and `install-launchd --app-bundle` against real iCloud-synced **iPhone 15 Plus** (`iPhone15,5`) Biome `App.InFocus/remote` segments using scoped `~/Applications/FocusShieldCollector.app` Full Disk Access (with Terminal and general Python FDA disabled).
- `npm --prefix services/web-ui run lint && build` → **PASS**
- `npm --prefix services/browser-ext run lint && test && build` → **PASS** (4/4 tests)

### 2. IaC Gate (`scripts/verify_m4_iac.sh`)
- Terraform root (`raw/ios-screentime/*` added to write-only collector S3 policy) + bootstrap (`refs/tags/v*` OIDC support) → **Valid**
- Helm lint (default, AWS demo + seed/cron, split 3-plane + Zero-Trust tunnel) → **0 failed**
- Rendered 30 default + 33 split manifests validated (zero DB secrets on `focus-shield-ingest`) → **PASS**

### 3. Live Local 11-Service Stack E2E (`scripts/verify_m9_ios.sh`)
Against the running local FocusShield Docker Compose stack:
1. Built a realistic synthetic CoreDuet `knowledgeC.db` containing local Mac (`ZDEVICEID IS NULL`) + synced `iPhone16,2` (`iPhone 15 Pro Max`) records (`com.burbn.barcelona` Threads 12m, `com.burbn.instagram` Instagram 11m, `com.agilebits.onepassword-ios` 1Password, Safari `threads.com` with secret query string, and denied `accounts.google.com`).
2. `focus-shield-collector ios-check` confirmed `readable=True`, `local_mac_rows_skipped=1`, and discovered `iPhone 15 Pro Max`.
3. `focus-shield-collector ios-sync --flush` enqueued & flushed `3` canonical `ios-screentime` events; second run scanned `0` rows (incremental watermark verified).
4. Live Redpanda Hot Path fired and persisted **`1` `doomscrolling_streak` alert** in PostgreSQL `focus_alerts`.
5. S3 Cold Archiver → SQS → ETL Worker persisted all **`3` `ios-screentime` rows** into ClickHouse `raw_activity_events FINAL` with **`privacy_leaks=0`** (zero Mac `Visual Studio Code`, zero `1Password`, zero `accounts.google.com`, zero query strings).
