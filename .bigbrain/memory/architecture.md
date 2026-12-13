---
id: architecture
title: System Architecture & Boundaries
domain: Tech
last_updated: '2026-12-13T17:55:35Z'
tags:
- arch
- design
schema_version: 1.0.0
---

## Component Overview

## Log Reconciliation (2026-11-10T15:54:33Z)
- **[DECISION]** Add a derived source index alongside existing memory
  - Approved first release: Git-aware incremental UTF-8 source indexing, ignored SQLite cache, bounded CLI/MCP source search and reads, freshness reconciliation before retrieval, and end-to-end regression tests. Memory interfaces remain compatible. Watchers and language-aware symbol graphs are deferred; query-time reconciliation provides automatic updates without a daemon.
- **[LEARNING]** Windows lock contention can raise access denied
  - Python 3.13 validation exposed an existing concurrency failure: exclusive lock creation can raise PermissionError while a deleted Windows lock is closing. Updated shared locking to retry bounded contention with a monotonic deadline and close descriptors reliably. Added deterministic transient/permanent permission tests. Also preserve owner-managed config during force install and bind new MCP registrations to explicit roots.

## Log Reconciliation (2026-12-13T17:55:35Z)
- **[DECISION]** Knowledge lobes (1.2): derived project facts, keyword+semantic search, grounded ask
  - New module bigbrain/knowledge.py and CLI knowledge-index/knowledge-search/ask/knowledge-add plus MCP tools search_knowledge/ask_knowledge. Facts (one function card per function: docstring, parameters, defaults, return type; one passage per doc bullet/table row) are derived from the working tree into a gitignored .bigbrain/cache/, refreshed automatically. Keyword (BM25, stopword-aware) always works; the optional [semantic] extra fuses an embedding model by reciprocal-rank. ask grounds a local model (llm_command) in facts+memory and declines off-project questions via identifiers or embedding similarity. Measured on Wells: README answer in top-5 85% hybrid / 80% keyword; asked-function recall 94%; gate passes 98.9% of project questions and 0.6-19.9% of off-domain sets. Design/measurements: docs/LOBE_INTEGRATION.md.
