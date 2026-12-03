# README development handoff archive

This file preserves the development handoff block from [README.md](../../README.md)
at baseline commit `9c4bb7ab0e2133cc94ea0351163f945d4ae8e9fd`.
Captured for the documentation migration on 2026-10-13. The block below is
historical source text, not a fresh verification or the current status.
Only two Markdown hard-break trailing spaces were removed to satisfy
`git diff --check`; no wording, date, checksum, or evidence value was changed.
Use [CURRENT_STATUS.md](../CURRENT_STATUS.md) for current work and blockers.

- **Context / Scope:** Enterprise WMS M4.6 handoff formerly maintained in README.
- **Goal:** Preserve the full historical evidence and decisions without a parallel live status.
- **Work Completed:** Archival of the existing README handoff; no WMS implementation.
- **Changed Files:** This archive, `docs/CURRENT_STATUS.md`, `AGENTS.md`, and README.
- **Verified Evidence:** Historical text is compared with the baseline README; no prior runtime result was rerun.
- **NOT TESTED:** Dedicated-site DB transactions, schema durability, platform Order ID semantics, and ERP integration in this documentation task.
- **Open Blockers at Capture:** Platform business evidence and Frappe schema durability, as described below; see CURRENT_STATUS for the present assessment.
- **Next Safe Action:** Check CURRENT_STATUS, then gather approved evidence or use an isolated test site only after its prerequisites are met.
- **Prohibited Actions:** Do not infer platform semantics or rerun migrate, alter the protected development DB, or change Core from this archive.
- **Related Git references:** Baseline `9c4bb7a`; documentation branch `docs/agent-context-standardization`.

The archived claim that no GitHub remote exists and nothing has been pushed is
**outdated** as of this capture: the verified remote is
`https://github.com/a65041230/wms_custom.git`, and `main` exists there.
That historical line is intentionally not rewritten below.

## Historical README handoff (content preserved)

### Development handoff (single source of truth)

This section is the project handoff and pending-work record for the Enterprise
WMS ERPNext MVP. Do not create a parallel status document; update this section
when a milestone decision or blocker changes.

Last reviewed: 2026-09-28
Current checkpoint: `M4.6.4c Follow-up | Isolated DB runtime verification blocked by Dev Container lifecycle`
MVP premise: deploy the complete ERPNext + Adapter + `wms_custom` system to a
friend's company first. Differences discovered during the real deployment are
handled later and do not change the current MVP contract without an explicit
architecture review.

#### Current decision and blocker

- Shopee, MOMO, and PChome APIs have not been applied for or configured. No
  platform Order ID exact/lowercase/uppercase lookup has been executed.
- Platform Order ID case semantics remain `UNKNOWN`; the cross-platform result
  remains `NEEDS BUSINESS EVIDENCE`.
- We cannot currently determine whether `ABC123` and `abc123` identify the same
  order, different orders, or whether one representation is invalid.
- Official examples, synthetic fixtures, and local MariaDB tests do not prove a
  platform identity contract.
- Lookup behavior, when it can eventually be observed, does not by itself prove
  the platform's identity uniqueness contract.
- The M4.6.4c documentation and read-only inventory is complete. Platform
  evidence acquisition is still open.
- Revalidate after obtaining an applicable official contract, or after legal
  platform access, a known test order, and a confirmed read-only lookup endpoint
  are all available. Access, a test order, or a large payload sample does not
  automatically approve Option A or B: the evidence must actually establish
  the comparison contract. Lookup behavior alone does not establish uniqueness.
- M4.6 remains `BLOCKED` / `NEEDS BUSINESS EVIDENCE`. This deferral does not
  remove the Frappe schema durability blocker.

#### Evidence boundary

Evidence labels used below:

- **Current source observation**: read directly from the active `wms_custom`
  source in this bench.
- **Prior runtime evidence**: retained handoff evidence from an earlier run; it
  was not rerun during M4.6.4c.
- **Business confirmation**: a current project assumption or decision, not a
  platform contract or runtime test.

#### M4.6 work status

**Completed with evidence**

- **Current source observation**: External Order metadata marks `platform` and
  `external_order_id` as required and set-only-once.
- **Current source observation**: application validation accepts only `Shopee`,
  `MOMO`, and `PChome`; rejects null, blank, whitespace-only, and surrounding
  whitespace; and does not silently trim or change case.
- **Current source observation**: friendly duplicate precheck and the stable,
  non-retryable `EXTERNAL_ORDER_IDENTITY_CONFLICT` contract exist.
- **Current source observation**: MariaDB error classification is limited to
  code `1062` on `uniq_external_order_identity`.
- **Prior runtime evidence**: the initial preflight was clean; the first patch
  produced NOT NULL identity columns, `external_order_id` using `utf8mb4_bin`,
  and the full-column ordered composite UNIQUE. Sequential and true
  two-connection exact-duplicate tests passed, and case variants both succeeded.
- **Prior runtime evidence**: a later normal `bench migrate` attempted to restore
  the Data field to the table-default case-insensitive collation and failed with
  `1062` because legal case-variant fixtures already existed. This proves the
  one-shot patch is not durable across Frappe schema sync.
- **Prior runtime evidence**: M4.5 transaction, locking, rollback, reservation,
  idempotency, authorization, and synchronous adapter work is closed with
  identity hardening deferred to M4.6.
- **Current test harness implementation**: the identity tests now journal each
  run, worker, attempted identity, actual inserted document name, and transaction
  outcome. Cleanup uses exact tracked names only after identity verification;
  unknown worker/commit outcomes stop cleanup and preserve the journal path.
- **Current offline verification**: Python syntax checks and nine pure Python
  fixture-isolation tests passed without connecting to `development.localhost`.
  The new test injects a failure after simulated DB commit while fsyncing the
  COMMITTED event. It verifies an unknown outcome, exact manual-reconciliation
  identity, original error, and no automatic deletion.
  Real cross-worker database behavior remains `NOT TESTED` in this follow-up.

#### Pre-fix source snapshot and journal limits

- A verified, non-overwriting pre-fix source snapshot is at
  `<external-source-snapshots>/wms_custom_pre_fix_M4.6_20260928T091602Z_4b37646f` (stored outside this repository).
  Its manifest records 50 source/test/metadata/patch/document/build files,
  per-file SHA-256, UTC capture time, and Frappe `16.31.0`, ERPNext `16.32.1`,
  and `wms_custom` `0.0.1` versions. Archive SHA-256:
  `2dacf0c5ba12cbddf570bbd593b6390a02056804cfa5860711458b8d7e65721d`.
  Archive members were rehashed against the manifest and current source at
  capture time. The explicit source allowlist excludes credential/site files,
  dumps, logs, cache, virtual environments, and symlinks; it is not a general
  secret audit of source code. This is **pre-fix source snapshot; M4.6 BLOCKED**,
  not an accepted release or a replacement for Git tracking.
- The journal is a per-run JSONL file in the Linux temporary directory. Events
  are serialized across current test threads and flushed/fsynced. It has no
  automatic replay after process termination; the temporary directory can be
  cleared. If COMMITTED fsync fails after DB commit, the line may be present but
  is not confirmed durable. The helper retains the last confirmed event, marks
  the outcome unknown, preserves name/platform/external_order_id in the error,
  and blocks automatic cleanup. Manual DB reconciliation is still required.
- Worker join timeout does not prove the worker stopped or its DB connection
  closed; it may still commit. Cleanup stops on timeout/unknown outcome. A later
  isolated DB test must verify worker/session termination before any recovery.
- This bench has no verified separate test site/DB. Real fixture transaction
  tests must use an explicitly approved, disposable site with no protected
  development data. First-migrate success on an empty site does not resolve the
  known second-migrate case-sensitive collation durability blocker.
- The active `wms_custom` app now has its own independent Git repository on
  branch `main`. No GitHub remote is configured and nothing has been pushed.
  The parent repository still ignores `development/*`; the source snapshot is
  not a release or a substitute for committing this app's source.

#### Post-fix baseline and isolated DB runtime gate (2026-09-28)

- The verified post-fix source snapshot is at
  `<external-source-snapshots>/wms_custom_post_fix_M4.6_20260928T141212Z_3e7bfc3c` (stored outside this repository).
  It uses the same explicit source allowlist and symlink exclusion as the
  pre-fix snapshot. Its manifest records 50 files, per-file SHA-256, UTC time,
  and Frappe `16.31.0`, ERPNext `16.32.1`, `wms_custom` `0.0.1`.
  Archive SHA-256:
  `e4804765fbe2bf158d6e44811793c25d55f2f425f9fdb0229fd1d7dfe7dc5e92`.
  Archive members and current source matched at capture; a subsequent
  read-only comparison found no added, removed, or changed source files.
  Label: **post-fix source snapshot; M4.6 BLOCKED**, not a release.
- No dedicated test site or DB was created. Site-directory inspection still
  found only `development.localhost`; a candidate test DB name could not be
  checked because MariaDB was unavailable after the existing stack stopped.
  No `new-site`, `install-app`, migration, SQL, DDL, or fixture operation ran.
- A single `docker compose start` of the four existing `devcontainer-example`
  containers returned success, but they exited again immediately (Frappe 255;
  MariaDB and both Redis services 0). The existing devcontainer config has
  `shutdownAction: stopCompose`; a supported persistent attach/session was not
  available in this task. Do not start a site-creation transaction while the
  stack can stop mid-operation. No container was recreated or config changed.

| Event | Boundary | Observed Result | What it proves | What it does not prove | Architecture Impact |
| --- | --- | --- | --- | --- | --- |
| Post-fix snapshot | Source only, no DB | 50 files and archive/source hashes matched | Current test-code baseline is recoverable | Runtime behavior or accepted platform contract | Baseline saved; M4.6 stays blocked |
| Existing stack start | Existing four containers only | Services started, then stopped before DB preflight | Stable runtime prerequisite is absent | Frappe app crash or test-schema correctness | Stop before site creation/DDL |
| Site inventory | Site directories only | Only `development.localhost` found | No new or partial test site was created by this attempt | That no other MariaDB schema exists | DB name collision gate remains open |
| Fixture runtime scenarios | Dedicated test site/DB required | Commit/cleanup, rollback, exact duplicate, case variant, timeout, and connection-release checks **NOT TESTED** | No development DB was touched | Fixture isolation under real DB transactions | Resume only after stable attach and isolated schema preflight |

- Next runtime gate: establish a supported persistent Dev Container attach;
  confirm distinct site and DB names without exposing credentials; create only
  the separately approved test site/DB; disable its scheduler and platform
  actions; inspect actual collation, NOT NULL, and named full-column UNIQUE;
  then run the targeted fixture tests. Do not run a second migrate in this
  fixture-isolation task. An empty-site first migrate cannot prove schema
  durability. Platform APIs remain unapplied-for; case semantics are `UNKNOWN`.
  M4.6 remains `BLOCKED` / `NEEDS BUSINESS EVIDENCE`.

**Can be prepared without deciding platform case semantics**

1. Maintain a read-only identity preflight covering null, blank,
   whitespace-only, surrounding whitespace, non-canonical platform, exact
   duplicate, and case-variant groups. Do not clean data automatically.
2. Define schema-lifecycle acceptance gates for first migrate, second migrate,
   normal DocType sync, and future upgrade drift. The expected comparison
   collation remains a decision parameter until platform evidence exists.
3. Verify the test-fixture cleanup implementation with an isolated site before
   any real DB integration test. The offline checks are complete; transaction
   and worker behavior still need an isolated DB runtime.
4. Preserve one stable identity-conflict contract for application precheck and
   the eventual database uniqueness race, while keeping raw SQL and constraint
   details internal.
5. Prepare an evidence-intake checklist for official platform contracts,
   sanitized real payloads, and safe read-only lookup observations. Synthetic
   examples remain Level 4 evidence only.

**Must wait for a business decision before implementation or verification**

1. Select case-sensitive, case-insensitive, or platform-specific identity
   semantics.
2. Approve the durable database representation and collation strategy.
3. Change `identity.py`, the migration patch, schema assertions, or
   case-variant tests to match the selected contract.
4. Decide the disposition of existing case-variant fixtures if the selected
   contract makes them duplicates. No automatic delete, merge, or rename is
   allowed.
5. Rerun migration, second-migration durability verification, schema metadata
   verification, or the full M3/M4 regression suite.
6. Declare M4.6 closed.

#### Acceptance plans for work that can proceed independently

**Read-only identity preflight**

- Purpose: prove whether stored data is safe for a later approved schema design.
- Preconditions: existing development site is readable; no repair or migration
  is required; the query set is reviewed as SELECT-only.
- Expected result: counts and exact row names are reported for every invalid,
  exact-duplicate, and case-variant category. A nonzero result stops schema
  work and requires a human data decision.
- Responsibility boundary: audit only. It does not normalize, merge, delete,
  rename, or decide case semantics.

**Schema lifecycle durability**

- Purpose: ensure the final identity invariant survives Frappe schema sync, not
  only the first patch execution.
- Preconditions: case semantics and a Frappe-compatible schema design are
  explicitly approved; preflight is clean; recovery and failure-stop steps are
  documented.
- Expected result: first migrate, second migrate, DocType sync, and direct
  MariaDB metadata verification all agree on nullability, comparison semantics,
  index name, uniqueness, column order, and full-column indexing.
- Responsibility boundary: Frappe owns DocType schema sync; `wms_custom` owns
  its business invariant and verification. No Frappe/ERPNext Core modification
  is permitted.

**Fixture isolation and cleanup**

- Purpose: make identity/concurrency tests repeatable without touching unrelated
  data or leaving committed rows.
- Preconditions: each test records the actual inserted document name, exact
  business identity, run, worker, and transaction outcome; the isolated test
  site contains no protected development fixtures.
- Expected result: teardown addresses only those exact documents, verifies they
  are test-created, and reports zero remaining test rows.
- Responsibility boundary: test data only. The current implementation has not
  been verified against real concurrent DB transactions. Existing evidence rows
  `05d852prp2`, `05dlagfpe9`, and `05decbenuh` must not be changed without
  explicit approval.

**Platform evidence intake**

- Purpose: decide whether Order ID comparison is case-sensitive,
  case-insensitive, or platform-specific.
- Preconditions: an authoritative platform contract, or legal configured access
  plus a known test order and a confirmed read-only endpoint.
- Expected result: evidence is recorded per platform and classified as official
  contract, observed behavior, real sanitized payload, or example/fixture.
  A/B is decided only when the evidence actually supports that contract.
- Responsibility boundary: read-only evidence collection. No credentials are
  added, and no create/update/cancel/acknowledge/ship/inventory operation is
  performed. Lookup behavior is not promoted to a uniqueness contract without
  supporting platform evidence.

#### Next task gates

**Can start immediately**

- Collect and review newly supplied official seller/vendor contract documents
  or sanitized real payload samples under the evidence rules above.
- Prepare a dedicated disposable test site and a read-only preflight of its
  fixture state before any real worker/transaction integration test. Do not use
  the protected development site for insert/delete verification.

**Waiting for approval/evidence**

- `M4.6.4d | External Order Identity Case-Semantics Decision`: requires evidence
  that actually establishes comparison semantics. API access, a known test
  order, or payload volume alone is insufficient.
- The following implementation task may begin only after M4.6.4d approves the
  comparison contract and durable schema approach.

Until those gates are satisfied, do not rerun migrate, alter collation or
UNIQUE metadata, modify identity fixtures, repair `tabAccount`, touch
`banking/yarn.lock`, or enter Delivery Note, Picking, or another business module.
