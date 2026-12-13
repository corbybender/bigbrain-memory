# BigBrain Log Archive


## [2026-11-10T15:42:39Z] - TYPE: DECISION
- TARGET: architecture
- SUMMARY: Add a derived source index alongside existing memory
### Details
Approved first release: Git-aware incremental UTF-8 source indexing, ignored SQLite cache, bounded CLI/MCP source search and reads, freshness reconciliation before retrieval, and end-to-end regression tests. Memory interfaces remain compatible. Watchers and language-aware symbol graphs are deferred; query-time reconciliation provides automatic updates without a daemon.
---

## [2026-11-10T15:47:49Z] - TYPE: TASK_UPDATE
- TARGET: active_tasks
- SUMMARY: Source indexing and CLI/MCP integration implemented
### Details
Added Git-aware discovery, UTF-8 eligibility/exclusions, SHA-256 change detection, transactional SQLite FTS5 chunks, automatic reconciliation before retrieval, bounded source reads, source status and rebuild. Added integration tests for Git changes and installed MCP stdio configuration. Six repository keyword retrieval benchmark questions found expected files within top five; this is a smoke benchmark, not an agent-performance claim. First Windows run exposed a connection cleanup bug and CRLF-sensitive test expectation; both corrected.
---

## [2026-11-10T15:54:33Z] - TYPE: LEARNING
- TARGET: architecture
- SUMMARY: Windows lock contention can raise access denied
### Details
Python 3.13 validation exposed an existing concurrency failure: exclusive lock creation can raise PermissionError while a deleted Windows lock is closing. Updated shared locking to retry bounded contention with a monotonic deadline and close descriptors reliably. Added deterministic transient/permanent permission tests. Also preserve owner-managed config during force install and bind new MCP registrations to explicit roots.
---

## [2026-11-10T15:56:16Z] - TYPE: TASK_UPDATE
- TARGET: active_tasks
- SUMMARY: BigBrain 1.1 source indexing validated and installed locally
### Details
Completed source inventory/search/read/status/rebuild through CLI and five MCP tools. All 19 existing tests and 25 new source/integration tests pass on Python 3.13; one real Windows symlink test skips for missing privilege, with a deterministic boundary test passing. Six keyword benchmark questions achieve recall@5 1.0. Added Windows/Linux Python 3.9/3.13 CI, reproducible benchmark evidence, README and contributor guidance. Installed editable package 1.1.0 for the existing bigbrain command. MCP hosts need reconnection to discover new tools. Watchers and language-aware symbols remain deferred; reconciliation is automatic at query time.
---

## [2026-11-10T15:57:09Z] - TYPE: TASK_UPDATE
- TARGET: active_tasks
- SUMMARY: Upstream delivery pending write-capable GitHub authentication
### Details
Implementation committed locally as 18192f5 and installed as editable BigBrain 1.1.0. Final local Python 3.13 validation: 19 memory tests plus 25 source/integration tests pass, one real symlink test skipped; six benchmark queries find expected files. git push origin main failed because no non-interactive credential was available. GitHub CLI and connected GitHub app both use CGB2_Valmont, which has READ permission on corbybender/bigbrain-memory. Remote main remains 978fb18949814b3104b782beac0927c2cc3b0fce. Push and Windows/Linux CI verification remain pending an account with write access. Source cache is ignored; no source changes remain outside the local commits.
---

## [2026-11-10T16:04:18Z] - TYPE: TASK_UPDATE
- TARGET: active_tasks
- SUMMARY: Upstream source indexing delivery complete; cross-platform CI passed
### Details
User switched GitHub login; git push origin main succeeded. Implementation and initial memory commits are upstream through a3e9227c38dd0bc740f0047fc641f1e325e30169. GitHub Actions run https://github.com/corbybender/bigbrain-memory/actions/runs/42850581163 passed all four matrix jobs: Windows and Ubuntu with Python 3.9 and 3.13, covering existing memory tests, source integration tests and retrieval benchmark. Prior authentication blocker is resolved. Recording this result as memory-only follow-up; no runtime changes.
---

## [2026-11-10T16:06:30Z] - TYPE: TASK_UPDATE
- TARGET: active_tasks
- SUMMARY: Clarify fresh setup, upgrades and automatic source indexing
### Details
Documentation audit found that README covered source tools but needed explicit fresh-install/upgrade steps, lazy initialization, host reconnection and root relocation guidance. Added docs/setup.md with Windows interpreter checks, verification and recovery; updated directory layout, CLI and MCP tool lists and generated agent rules. Installer config template now documents optional source settings without changing defaults or overwriting existing config.
---

## [2026-11-10T16:09:16Z] - TYPE: TASK_UPDATE
- TARGET: active_tasks
- SUMMARY: Setup documentation follow-up delivered and CI verified
### Details
README, docs/setup.md, installer config comments and generated agent guidance updates pushed in 8ca4ebc. All four Windows/Linux Python 3.9/3.13 jobs passed in https://github.com/corbybender/bigbrain-memory/actions/runs/42851350938. Fresh install, upgrade, lazy automatic indexing, host reconnection, moved roots and recovery are documented. No runtime indexing changes in this follow-up.
---

## [2026-11-10T16:39:18Z] - TYPE: TASK_UPDATE
- TARGET: active_tasks
- SUMMARY: Diagnose silent slow initial indexing on a large repository
### Details
User source-status process on Q:\valedit2026 remains CPU-active with a growing SQLite cache after several minutes; Git discovers about 47848 paths before exclusions. Identified repeated full FTS path scans, including for brand-new files, in refresh. Implementing indexed chunk rowid mapping with in-place v1 cache migration, skipping deletes for new files, throttled stderr CLI progress and a synthetic multi-thousand-file regression benchmark. Existing user run left undisturbed and no memory files modified by diagnostics.
---

## [2026-11-10T16:44:04Z] - TYPE: TASK_UPDATE
- TARGET: active_tasks
- SUMMARY: Large-repository indexing completed with progress and memory unchanged
### Details
Fix installed locally as 1.1.1. Stopped only verified original source-status worker PID 13740 after validating the new implementation; SQLite rolled back the interrupted derived-cache transaction. A user source-files command acquired the lock and completed the updated build: 16665 eligible files, zero read errors, schema v2. Follow-up source-status completed with zero updated/removed files. SHA-256 comparison of all 14 existing memory/log Markdown files found zero changes. Added indexed chunk mapping, no deletes for new files, in-place v1 migration, stderr progress and Ctrl+C rollback handling. All 19 memory and 28 source tests pass; one real Windows symlink test skips. Added 3000-file synthetic cold/warm/edit-delete scale benchmark and 1000-file CI smoke check.
---

## [2026-11-10T16:46:14Z] - TYPE: TASK_UPDATE
- TARGET: active_tasks
- SUMMARY: Indexing performance and progress fix delivered; CI passed
### Details
Version 1.1.1 fix pushed in f90716030c6123ac8938a3e2326546af8ef26aea. All four Windows/Linux Python 3.9/3.13 CI jobs passed memory tests, 29 source tests, retrieval benchmark and 1000-file scale smoke check: https://github.com/corbybender/bigbrain-memory/actions/runs/42857609626. Current user's source index completed for 16665 files; follow-up refresh reports zero updates and no errors. Repeated SHA-256 verification found all 14 existing project memory/log Markdown files unchanged. CLI installation upgraded locally; already-running MCP hosts still require reconnection for the new implementation.
---

## [2026-12-13T17:55:35Z] - TYPE: DECISION
- TARGET: architecture
- SUMMARY: Knowledge lobes (1.2): derived project facts, keyword+semantic search, grounded ask
### Details
New module bigbrain/knowledge.py and CLI knowledge-index/knowledge-search/ask/knowledge-add plus MCP tools search_knowledge/ask_knowledge. Facts (one function card per function: docstring, parameters, defaults, return type; one passage per doc bullet/table row) are derived from the working tree into a gitignored .bigbrain/cache/, refreshed automatically. Keyword (BM25, stopword-aware) always works; the optional [semantic] extra fuses an embedding model by reciprocal-rank. ask grounds a local model (llm_command) in facts+memory and declines off-project questions via identifiers or embedding similarity. Measured on Wells: README answer in top-5 85% hybrid / 80% keyword; asked-function recall 94%; gate passes 98.9% of project questions and 0.6-19.9% of off-domain sets. Design/measurements: docs/LOBE_INTEGRATION.md.
---
