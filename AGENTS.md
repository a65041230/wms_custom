# Agent engineering rules

## Scope and authority

- This repository is the ERPNext/Frappe v16 custom app `wms_custom`.
- Do not modify ERPNext or Frappe Core. Do not write `tabBin` quantities directly; use ERPNext's native transaction and inventory paths.
- These instructions guide work, but are not access control. GitHub permissions, environment isolation, and human approval must enforce high-risk boundaries.

## Load context at the start of a task

1. Verify the Git root, branch, HEAD, working tree, and relevant remote/PR state.
2. Read [current status](docs/CURRENT_STATUS.md).
3. Select only the relevant [handoff](docs/handoffs/), accepted ADR (if any), source, and tests for the task. Do not load every historical handoff by default.
4. Compare documents with source, Git history, and actual test evidence; never treat a handoff as a fresh test result.
5. When evidence conflicts, report the contradiction, correct only verifiable claims, and mark decisions needing business approval as BLOCKED.

## Engineering workflow

- Follow Spec -> Plan -> Task -> Implementation -> Test -> Review -> PR -> CI, scaled to the change.
- Prefer an isolated branch/worktree. Record acceptance criteria for material changes.
- Diagnose failed tests; do not skip checks or relabel an unrun check as PASS.
- Distinguish local, GitHub CI, and ERPNext/site/DB integration results with environment, command, time, and outcome.
- Do not change `main`, merge a PR, or deploy production without explicit authorization.

## Protected operations while M4.6 is blocked

- Do not choose or change Shopee, MOMO, or PChome Order ID case semantics without qualifying business/platform evidence.
- Do not rerun migrate or change collation/UNIQUE as a workaround for the known schema-durability issue.
- Do not write the protected `development.localhost` DB or alter retained evidence fixtures without explicit scope and approval.
- Do not modify unrelated upstream code or proceed into Delivery Note, Picking, or another business module.
- Stop and report BLOCKED when a required business decision, architecture approval, or safe environment is missing.

## Documentation ownership

- This file holds durable engineering rules. [CURRENT_STATUS](docs/CURRENT_STATUS.md) is the only live progress record. [Handoffs](docs/handoffs/) are dated historical snapshots. `docs/decisions/` is reserved for formally accepted major decisions, not unresolved options.
- Source, tests, Git, and CI results are the authority for implementation and verification. An `AGENTS.md` file does not execute code, update itself, or provide persistent agent memory.
- Update documentation only for an independently accepted milestone, entering/leaving BLOCKED, an approved material decision, cross-session handoff, or evidence that changes a conclusion. Do not create a handoff for routine formatting or a single tool call.
- A handoff should state context/scope, goal, completed work, changed files, verified evidence (command, environment, result, time when known), NOT TESTED, blockers, next safe action, prohibited actions, and Git references. Mark unavailable details UNKNOWN; never paste raw logs, dumps, secrets, or credentials.
- An accepted ADR should identify its ID/status, context, evidence, options/trade-offs, decision, consequences, approval/date, and superseded decision if any. Do not invent an accepted decision to fill a directory.
