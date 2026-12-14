---
name: devlog-commit
description: >-
  Milestone closeout workflow for FocusShield: run verification gates, archive
  approved Antigravity plan and walkthrough artifacts into docs/agent-artifacts/,
  record a structured milestone devlog in docs/devlog/, and prepare a clean git
  commit. Use at the end of every milestone (M0-M5) or major feature slice.
---

# FocusShield Devlog & Artifact Closeout Skill

Use this procedure whenever closing out a milestone (`M0`, `M1`, ...) or verified feature slice so that all AI co-development evidence is preserved in Git for interview walkthroughs.

## 1. Run Verification Gate (Mandatory)
Before writing the devlog or staging a commit, verify every modified package passes:
1. Python lint & type checks (when Python code exists):
   ```bash
   ruff check . && mypy libs services
   ```
2. Unit tests for all modified Python packages:
   ```bash
   pytest
   ```
3. Frontend checks (when `services/web-ui/` is modified):
   ```bash
   npm --prefix services/web-ui run lint && npm --prefix services/web-ui run build
   ```
4. Milestone E2E smoke script (e.g., `scripts/verify_m1_poc.sh`), if applicable for the milestone.
5. Check `git status` and confirm **no** `.env`, secrets, credentials, or generated `.jsonl.gz` test files are untracked or staged.

> **Stop Rule**: If any check fails, fix the issue first. Never log a passing devlog or commit broken code.

## 2. Archive Agent Artifacts
Copy the milestone's approved plan (and walkthrough/verification report, if created) from the Antigravity artifact directory into the repository so they are version-controlled:
- `docs/agent-artifacts/m<N>-plan.md`
- `docs/agent-artifacts/m<N>-walkthrough.md` (when applicable)

Strip any machine-local absolute paths or secrets before saving.

## 3. Write Milestone Devlog
Create or update `docs/devlog/m<N>-<slug>.md` with the following structure:
```markdown
# M<N> — <Milestone Title>

- **Date**: YYYY-MM-DD
- **Status**: Complete
- **Archived Artifacts**: `docs/agent-artifacts/m<N>-plan.md`

## Goal
<1-2 sentences summarizing the slice objective>

## What Was Built
- <Concise bulleted list of files/components and key design invariants>

## Key Decisions & Trade-offs
- <Link to any new ADRs or notable decisions made during this slice>

## Verification Evidence
- `<exact command run>` → <summary of result>

## Lessons Learned / Next Slice
- <Notable gotchas (consider running /learn if reusable) and what M<N+1> tackles next>
```

## 4. Prepare Clean Commit
1. Review `git status` and `git diff --stat`.
2. Unless the user asked to leave changes uncommitted for review, commit with a concise conventional commit message scoped to the milestone, e.g.:
   - `chore(m0): add SPEC, ADRs, devlog-commit skill, and repo harness`
   - `feat(m1): implement local S3-SQS-ClickHouse Screen Time POC`
