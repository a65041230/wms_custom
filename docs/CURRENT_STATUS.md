# Current status

**Last Updated:** 2026-10-13 (repository/document inventory only; no ERPNext runtime test this session)
**Current Milestone:** M4.6 External Order identity integrity; separately, GitHub CI baseline
**Overall Status:** Business M4.6 **BLOCKED / NEEDS BUSINESS EVIDENCE**. CI engineering **prior local checks PASS (not rerun here); GitHub CI NOT RUN**.

## Current Goal

- **Business track:** establish platform Order ID comparison semantics from qualifying evidence, then approve a durable Frappe-compatible DB identity design. M4.6.4c fixture-isolation work is **not complete**: offline checks exist, but real isolated DB/worker behavior is unverified.
- **Engineering track:** finish review of the separate CI branch, without treating CI completion as M4.6 acceptance.

## Completed & Verified

- **Verified in this documentation task (2026-10-13):** `wms_custom` is an independent Git repo; `origin/main` matches `9c4bb7ab0e2133cc94ea0351163f945d4ae8e9fd`; the original checkout is on `ci/initial-github-actions` at `d8410eae8dec8028d38c5d5ef4b447ef210d8d4a` with a clean working tree. GitHub reported only remote `main` and no CI PR. The docs worktree is based on `origin/main`.
- **Documentation migration:** the previous README handoff content is preserved in full in the [dated archive](handoffs/2026-10-13-readme-m46-archive.md), with only Markdown hard-break trailing spaces normalized. Historical claims that are now outdated remain identified there. This file, not README or the archive, owns current progress.

## Previous Evidence (not rerun in this task)

- The retained handoff reports fixture isolation and the commit/journal failure-injection offline suite at **9/9 PASS** under Python 3.14. This is **not** real DB, worker, or schema-lifecycle evidence.
- Verified pre-fix and post-fix source archives were reported outside the repository. Their recorded SHA-256 values are preserved in the [archive](handoffs/2026-10-13-readme-m46-archive.md); the archives were not rehashed in this task.
- The retained M4.6 runtime report says first schema patch produced NOT NULL identity columns, `utf8mb4_bin` on `external_order_id`, and ordered full-column `uniq_external_order_identity`; a subsequent normal migrate failed with MariaDB 1062 when Frappe schema sync attempted the table-default collation. These are **prior observations**, not a current schema check.
- The retained M4.5 report describes transaction, Bin-lock, rollback, reservation, idempotency, authorization, and synchronous-adapter evidence, with identity hardening deferred. No M4.5 integration tests were rerun here.

## NOT TESTED / Unknown

- **NOT TESTED this task:** ERPNext/Frappe runtime, MariaDB/site integration, isolated fixture commit/rollback/concurrency/timeout, second-migrate durability, and CI workflow execution.
- **UNKNOWN:** Shopee, MOMO, and PChome Order ID case/uniqueness contracts. Their APIs were not applied for or configured in the retained record. `ABC123` and `abc123` may be the same order, different orders, or one representation may be invalid.
- **UNKNOWN this task:** present Dev Container/MariaDB stability and the existence of a safe separate test site/DB. The archived report says the prior four-container start exited and no dedicated site/DB had been created then; that observation is not a fresh inventory.
- Official examples, synthetic fixtures, local DB experiments, and even a successful case-variant lookup do **not** alone establish platform identity uniqueness.

## Current Blockers

- **Business:** qualifying per-platform contract/behavior evidence is missing. Neither Option A nor Option B is approved as the external platform contract.
- **Architecture:** the one-shot case-sensitive collation patch was not durable across Frappe schema sync in the prior runtime evidence. M4.6 remains blocked regardless of fixture-isolation progress.
- **Runtime gate:** real fixture-isolation verification needs an approved, isolated site/DB and a stable session. Do not use the protected development site for write tests.
- **CI delivery:** the local CI branch commit was not pushed because the authenticated GitHub CLI token lacked `workflow` scope. No Draft PR or GitHub Actions run existed at this inventory point.

## Next Action

1. Review newly supplied official seller/vendor Order ID contracts or legally obtained, sanitized real evidence per platform. Use read-only lookup only with confirmed safe access and a known order; distinguish lookup behavior from uniqueness.
2. Separately, after explicit runtime authorization and environment preflight, verify fixture commit, rollback, concurrency, timeout, and exact cleanup on an isolated test site/DB. This does not approve case semantics or second-migrate durability.
3. Obtain user approval for the GitHub `workflow` OAuth scope to push/review the separate CI branch. Keep this docs branch independent.

## Required Human Decision

- Decide case-sensitive, case-insensitive, or platform-specific identity semantics **only after** qualifying platform evidence.
- Approve the resulting Frappe-compatible schema-durability design and any disposition of retained case-variant fixture rows; no automatic cleanup.
- Authorize isolated site/DB work and GitHub OAuth scope expansion separately when needed.

## Prohibited Actions

Do not modify Core; write `tabBin` or `development.localhost` business data; rerun migrate, change collation/UNIQUE, or delete retained fixtures as a workaround; repair `tabAccount`; alter unrelated `banking/yarn.lock`; enter Delivery Note/Picking; or declare M4.6 complete from CI/offline evidence.

## Related Branch / Commit / PR / CI / Evidence

- Repo remote: `https://github.com/a65041230/wms_custom.git` (private).
- `main` / `origin/main`: `9c4bb7ab0e2133cc94ea0351163f945d4ae8e9fd` at inventory.
- CI local branch: `ci/initial-github-actions` at `d8410eae8dec8028d38c5d5ef4b447ef210d8d4a`; remote CI branch **absent**, PR **none**, GitHub Actions **NOT RUN** at inventory. Local Ruff/offline test results are separate.
- Docs branch: `docs/agent-context-standardization`, based on `origin/main`; [Draft PR #1](https://github.com/a65041230/wms_custom/pull/1) is open. Its check rollup was empty at the 2026-10-13 review (**NOT RUN**, not PASS).
- Historical evidence and SHA-256: [README handoff archive](handoffs/2026-10-13-readme-m46-archive.md). Verify source/tests/Git/runtime again before acting on historical statements.
