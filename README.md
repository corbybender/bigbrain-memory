# BigBrain

Deterministic, filesystem-first memory and context-management engine for LLM
coding agents.

Version 1.2 adds **knowledge lobes**: derived, disposable facts about a project's
own code and documentation (what each function does, its parameters, defaults and
return type, plus documentation passages), searchable by keyword and by meaning,
and answerable through a local model. Version 1.1 added the rebuildable **source
index** alongside the existing
Markdown memory. Agents can browse, search and read current source through
either the CLI or MCP. Existing memory commands and formats are unchanged.

Version 1.1.1 adds live CLI progress and indexed chunk cleanup for large
repositories. Existing 1.1 caches upgrade their derived metadata automatically;
no memory migration or manual cache deletion is required.

## New installation

Requirements: Python 3.9+, Git, and Python's SQLite with FTS5 support (included
in the standard Windows/macOS Python installers and common Linux packages).

```bash
python -m pip install "git+https://github.com/corbybender/bigbrain-memory.git"
cd /path/to/your/project
bigbrain install
bigbrain source-status
bigbrain knowledge-search "which function runs a sandboxed command"   # already derived by install
```

Run these commands in the project you want BigBrain to understand. Memory
works without Git; source indexing requires a Git working tree. The first
source command creates the index automatically, and subsequent source commands
refresh it automatically. No enable flag, API key, scheduled task or watcher
setup is required. The status report should show `complete: true` and an
appropriate `indexed_files` count for the eligible files in your project.

## Upgrade an existing project to 1.2.0

```bash
python -m pip install --upgrade "bigbrain-memory @ git+https://github.com/corbybender/bigbrain-memory.git"
cd /path/to/your/project
bigbrain install --force
bigbrain source-status
```

To add meaning-based search, install the semantic extra — see "Installing the
semantic extra" below for the size and the CPU-only command (default is a ~4.4 GB
CUDA install; the lean path is ~300 MB).

Use the Python environment that supplies your `bigbrain` command. Repeat
`bigbrain install --force` in each existing project to refresh its agent
instructions, MCP registration and tool schema. Existing memory and
configuration settings are preserved; no memory migration or manual source
index creation is needed. Restart/reconnect the MCP host afterward so it
discovers the five new source tools. If you move or clone a project, rerun
`bigbrain install --force` there to update its absolute MCP project root.

See [setup and troubleshooting](docs/setup.md) for Windows interpreter checks,
verification, automatic update behavior and recovery.

## Source context

```bash
bigbrain source-status
bigbrain source-files --prefix bigbrain/ --limit 20
bigbrain source-search "source cache recovery" --top 5
bigbrain source-read bigbrain/source.py --start-line 1 --max-lines 60
bigbrain source-refresh --rebuild
```

Use `--path <project-root>` before or after the command to target another
project. Git must be installed and the project must be inside a Git working
tree; an explicitly selected subdirectory indexes only that subtree. No Git
commit, model, API key, vector service or background daemon is needed.

Source tools discover tracked and untracked files, honoring Git ignore rules
(including rules matching tracked files). They reconcile the working tree
before every query, so edits, renames, deletions, ignore changes and branch
switches are reflected without manual refresh. Eligible files are hashed on
every scan; unchanged files reuse their indexed chunks. This detects edits
even when file size and modification time are unchanged.

CLI source commands print discovery, scanning, indexing and commit progress
to stderr; stdout remains JSON for scripts. Large first builds can take time.
Ctrl+C cancels the operation and rolls back uncommitted source-cache changes
without changing memory. MCP calls do not print CLI progress into their
protocol stream; use the CLI for the initial build of a large repository.

The source index is disposable SQLite/FTS5 data under `.bigbrain/cache/`,
automatically excluded from Git by a cache-local ignore file. Markdown memory
remains authoritative for decisions and intent; source results provide current
implementation evidence. Source operations never rewrite memory. Rebuild a
damaged or incompatible cache with `source-refresh --rebuild`.

Results include a scope/freshness report, paths, SHA-256 hashes, and bounded
excerpts or line ranges. Search returns the best chunk per distinct file, with
deterministic lexical BM25 ranking and camelCase/snake_case token splitting.
Reads are limited to 200 lines and 16,000 characters; search excerpts to 1,600
characters per file and 50 files per request. Inventory is paginated up to 200
files per request. A hash identifies the bytes read during reconciliation;
files can change after that scan. Inventory pages can change between calls.

By default, indexing skips non-UTF-8/binary files, files larger than 512 KiB,
symlinks and Windows reparse points, dependency/cache directories, common
credential filenames/extensions, and `dist`, `build`, `generated`, `coverage`
and `vendor`. These filename exclusions are **not a secret scanner**; add
project-specific sensitive paths to Git ignores or source exclusions. Text
documentation and configuration are eligible alongside code.

Optional `.bigbrain/config.yml` settings:

```yaml
source:
  max_file_bytes: 524288   # 1 through 10485760
  exclude:               # replaces the default generated-output exclusions
    - dist
    - build
    - generated
    - coverage
    - vendor
    - private-settings.json
    - docs/internal/*
```

Patterns match a full project-relative path or any path component, using
case-sensitive shell wildcards (`*` can span `/` in full-path matching).
Git ignores, credential and dependency/cache exclusions, and link restrictions
still apply when `exclude: []` is configured. Files skipped by policy are
counted by reason. Read failures are counted (with up to 50 details) and mark coverage
`complete: false`; CLI commands exit 1 for incomplete coverage. MCP clients
must inspect this report before treating an empty result as evidence of absence.

The MCP tools are `source_status`, `list_source_files`,
`refresh_source_index`, `search_source`, and `read_source`. Use memory tools
to retrieve rationale, then source tools to check its current implementation.
Run `bigbrain install --force` after upgrading to refresh tool schemas and
agent instructions; existing configuration settings are preserved. Restart/reconnect the MCP host
to discover new tools. New MCP registrations use an absolute project root,
independent of the host's working directory.

This release uses query-time reconciliation rather than a watcher. It hashes
all eligible files per request, so latency grows with repository size. Source
indexing requires SQLite FTS5 and Git. Symbol resolution, call graphs,
cross-language dependency analysis, embeddings and automatic memory/source
contradiction resolution are not implemented.

### Source validation

```bash
python tests/test_core.py
python -m unittest discover -s tests -p test_source.py -v
python benchmarks/source_retrieval.py
```

CI runs these checks on Windows and Linux with Python 3.9 and 3.13. The benchmark
uses six fixed keyword questions over an isolated copy of BigBrain's package
source and reports recall@5, indexing/query times, response sizes and cache size.
It is a reproducible smoke benchmark, not proof of improved agent task success
or performance on large repositories.

## TL;DR

- **What it is:** persistent project memory as plain Markdown files under
  `.bigbrain/` — no vector DB, no embeddings, human-readable, git-friendly.
- **Why:** so an AI coding agent can carry decisions, architecture notes, and
  task state across sessions instead of re-deriving them (or forgetting them)
  every time.
- **Works with:** any AI coding tool — Claude Code, Cursor, Windsurf, Gemini
  CLI, Copilot, Aider, whatever — via plain shell commands, with a bonus MCP
  server for hosts that support native tool-calling.

### Setup

```bash
python -m pip install git+https://github.com/corbybender/bigbrain-memory.git
cd /path/to/your/project
bigbrain install
```

That's it. `bigbrain install` scaffolds `.bigbrain/`, wires instructions into
whatever AI-instructions files your tools use (`AGENTS.md`, `CLAUDE.md`,
`.cursor/rules/`, etc.), registers an MCP server for hosts that support it,
and sets up auto-compile hooks (git pre-commit + Claude Code session hooks)
so nobody has to remember to run anything. Re-running it later is safe —
it's idempotent.

Verify it worked:

```bash
bigbrain status   # should report initialized: true
bigbrain index    # should print a Markdown table of memory files
```

---

## Detailed guide

See [`plan.md`](plan.md) for the original design spec this implements.

### Core idea

Information lives in standard Markdown files with YAML frontmatter. An agent
reads a lightweight `INDEX.md` catalog at session start instead of ingesting
the whole memory directory, and pulls specific files on demand. New facts get
appended to an append-only transaction log (`log.md`) during a session, then
reconciled into the real memory files by a compile step — either a free
deterministic merge, or an optional LLM-assisted pass that actually dedupes
and resolves contradictions.

### Install into a repo

```bash
python -m pip install git+https://github.com/corbybender/bigbrain-memory.git
cd /path/to/your/project
bigbrain install
```

`bigbrain install`:

1. Scaffolds `.bigbrain/` (index, log, default memory files) at the repo root.
2. Writes `.bigbrain/tools.json` — the raw tool schema, for hosts that do
   custom function-calling.
3. Appends a marked BigBrain instructions block to every well-known
   agent-instructions file it finds or creates: `AGENTS.md`, `CLAUDE.md`,
   `GEMINI.md`, `.windsurfrules`, `.github/copilot-instructions.md`, and a
   Cursor rule at `.cursor/rules/bigbrain.mdc`. That block tells the agent
   how to drive BigBrain through the `bigbrain` shell command — which needs
   no protocol support at all, so it works with literally any agent that can
   run a shell command.
4. Registers a BigBrain MCP server in `.mcp.json` and `.cursor/mcp.json` for
   hosts with native MCP tool-calling (Claude Code, Cursor, ...), so those
   hosts get real tool calls instead of shelling out.
5. Wires **auto-compile**, so nobody has to remember to run it:
   - a `.git/hooks/pre-commit` hook that compiles before every commit (any
     host, no-op in ~10ms if there's nothing pending), and
   - for Claude Code specifically, `SessionStart` / `SessionEnd` /
     `PreCompact` hooks in `.claude/settings.json` — `SessionStart` also
     auto-injects `INDEX.md` into context, so the agent never has to
     remember to read it either.
6. Drops `.bigbrain/config.yml` with commented defaults for the LLM CLI
   override, archive rotation size and optional source settings. Existing
   configuration is preserved, including with `--force`.

Source indexing initializes lazily on the first source command or MCP source
tool call; `install` does not crawl the repository. Every source query then
reconciles changes automatically. Memory compile hooks only compile memory;
they do not run source indexing in the background.

Re-running `bigbrain install` is idempotent (existing hooks/files aren't
duplicated). Pass `--force` to refresh the wiring blocks after upgrading
BigBrain. If a target file already has other content (an existing pre-commit
hook, an existing `AGENTS.md`), BigBrain appends a marked block rather than
overwriting it.

### Directory layout

```text
.bigbrain/
├── INDEX.md              # compiled catalog, ingested at session start
├── log.md                # append-only transaction log (pending entries)
├── log.archive.md        # compiled/processed log entries (rotates when it gets big)
├── log.archive.<ts>.md   # rotated-out archive segments, once log.archive.md exceeds archive_max_bytes
├── config.yml            # llm_command override, archive_max_bytes
├── tools.json            # raw tool schemas for function-calling hosts
├── cache/                # disposable, Git-ignored; created by first source query
│   ├── .gitignore        # excludes this cache directory's contents
│   └── source.sqlite3    # source inventory and FTS5 search chunks
└── memory/
    ├── system_invariants.md
    ├── architecture.md
    ├── active_tasks.md
    ├── decisions.md
    └── domain_knowledge.md
    └── ...               # compile can create new memory files on demand
```

### CLI

```bash
bigbrain init                     # scaffold .bigbrain/ only
bigbrain install                  # scaffold + wire into AI tooling (recommended)
bigbrain index                    # print INDEX.md
bigbrain read <file_id>           # print one memory file
bigbrain grep <term>              # exact-substring fallback search when you don't know the file_id
bigbrain search <query>           # ranked fuzzy/word-overlap search when you don't know the exact wording either
bigbrain source-status           # reconcile source and report scope/freshness/errors
bigbrain source-files            # browse eligible source inventory (paginated)
bigbrain source-search "query"   # reconcile and search current source/docs
bigbrain source-read <path>      # reconcile and read bounded source lines
bigbrain source-refresh --rebuild # recover/rebuild disposable source cache only
bigbrain knowledge-index         # derive project facts (signatures, defaults, docs) into the cache
bigbrain knowledge-search "query" # ranked facts: lexical + optional semantic search
bigbrain ask "question"           # answer from facts + memory via the configured LLM CLI
bigbrain doctor [--fix]           # validate .bigbrain/ (stale locks, bad frontmatter, stale index); repair with --fix
bigbrain log --type DECISION --target decisions \
  --summary "Chose SQLite for log indexing" \
  --details "ACID writes matter under concurrent CLI runs."
bigbrain compile --reason "session end"        # reconcile log.md -> memory/*.md, rebuild INDEX.md
bigbrain compile --reason "session end" --llm  # same, but LLM-assisted dedup/contradiction-resolution
bigbrain status                   # JSON snapshot of engine state
bigbrain serve-mcp                # run the MCP stdio server
```

`--type` must be one of `DECISION`, `TASK_UPDATE`, `LEARNING`, `INVARIANT`.

### Deterministic vs. `--llm` compile

Plain `bigbrain compile` never calls a model: pending log entries are grouped
by target file and appended under a dated "Log Reconciliation" section. It's
free, instant, and can't fail in a surprising way — but memory files only
ever grow; nothing gets deduped or rewritten to resolve contradictions.

`bigbrain compile --llm` pipes each target file + its pending entries to a
configured LLM CLI and asks it to properly rewrite the file: merge related
facts, drop obsolete statements, and resolve contradictions in favor of the
newer entry — matching the reconciliation behavior in the original design
(`plan.md` §4, Phase 3). It needs a local LLM CLI:

- auto-detected from PATH (tries `claude -p`, then `llm`), or
- pinned explicitly in `.bigbrain/config.yml`:
  ```yaml
  llm_command: "claude -p"
  ```

`--llm` never risks your data: if the CLI is missing, times out, errors, or
returns output that doesn't parse as a valid memory file (frontmatter with an
`id` + non-empty body), that *one file* silently falls back to the
deterministic merge and a warning is printed — compile always succeeds.

### Knowledge lobes

Beyond human-authored memory and the file/line source index, BigBrain derives a
third layer: **facts** — one card per function (what it does, its parameters,
defaults and return type) and one passage per documentation bullet or table row —
that answer "what does X do" and "what are the parameters/defaults of Y" questions
about the project itself.

```bash
bigbrain knowledge-search "what are the parameters of compile_memory"
bigbrain knowledge-search "which setting limits one shell command" --top 5
bigbrain ask "what is the default shell timeout"            # grounded answer via the LLM CLI
bigbrain knowledge-add docs/my_notes.txt                    # import a document or chunk store
```

- **Automatic.** `bigbrain install` derives the facts once; `knowledge-search`,
  `ask` and the MCP tools re-derive on every call; and `source-refresh` /
  `refresh_source_index` refresh them too. There is no separate index step, watcher or
  daemon to set up — indexing a repo builds memory, source and knowledge together.
- **Derived, not authored.** Facts are rebuilt from the working tree into a
  gitignored `.bigbrain/cache/` and refreshed automatically on every call, so they
  always describe the current code. Memory stays plain Markdown; nothing here
  writes to `memory/*.md`. No Git required, and the source index's privacy and
  exclusion rules apply, so `.env`, keys, virtualenvs and configured excludes
  never become facts.
- **Deterministic first.** Extraction is parsing only (no model calls). Keyword
  (BM25) search always works with no extra dependencies.
- **Opt-in semantic search, auto-detected.** `pip install "bigbrain-memory[semantic]"`
  fuses an
  embedding model's ranking with the keyword ranking, which is what lets a question
  phrased in different words than the docs still find its fact. Results carry a
  `similarity` (0–1); below about 0.7 the project probably does not contain the
  answer. On the Wells project this holds measured parity with a purpose-built
  retrieval pipeline (README answer in top-5: 85% with, 80% keyword-only).
  It turns on automatically the moment `sentence-transformers` is available in the
  same Python environment as `bigbrain` — no config — and stays keyword-only otherwise.
  `bigbrain install` tells you which mode you got. **Read the section below before
  installing it** — the default pulls a large CUDA stack you almost certainly do not need.

### Installing the semantic extra (optional, and how big it really is)

Semantic search is a quality boost, not a requirement: keyword search always works
and `ask` still works without it. The extra's only heavy dependency is PyTorch, and
the embedding model (`bge-small-en-v1.5`, about 130 MB, downloaded on first use) runs
on CPU — **the GPU is never needed for this.**

```bash
# The default installs PyTorch's CUDA build (~4.4 GB of torch + NVIDIA runtime
# libraries). You do NOT need this just to embed text.
python3 -m pip install "bigbrain-memory[semantic]"

# The lean install is ~300 MB total: CPU-only PyTorch, then the extra.
python3 -m pip install -U torch --index-url https://download.pytorch.org/whl/cpu
python3 -m pip install "bigbrain-memory[semantic]"
```

Size of the pieces (measured): `sentence-transformers` + `transformers` + `tokenizers`
+ `numpy` ≈ 100 MB; PyTorch CPU ≈ 200 MB; PyTorch CUDA build ≈ 1.2 GB + ~3.2 GB of
NVIDIA runtime libraries. After installing, `bigbrain knowledge-search` fuses keyword
and meaning automatically; results show a `similarity` (0–1). Set `knowledge.semantic:
false` in `.bigbrain/config.yml` to go back to keyword-only without uninstalling.
- **`ask` is the only model call.** It retrieves facts and memory, puts them in
  front of the model named by `llm_command` in `.bigbrain/config.yml`, and cites
  its sources. It declines a question that names nothing of the project and is not
  close to any fact (add `--no-gate` to force), and BigBrain itself never holds an
  API key.

Configure it in `.bigbrain/config.yml`:

```yaml
knowledge:
  docs: [README.md, "docs/**/*.md"]     # documentation to derive passages from
  skip_dirs: [tests, test, examples, benchmarks, migrations]
  semantic: true                        # false = keyword search only
  gate_similarity: "auto"               # `ask` decline threshold (0-1); null disables
```

The MCP server exposes `search_knowledge` and `ask_knowledge` for hosts with native
tool-calling.

### Archive rotation

`log.archive.md` accumulates every compiled log entry. Once it exceeds
`archive_max_bytes` (default 2MB, configurable in `.bigbrain/config.yml`), the
next compile rotates it to `log.archive.<timestamp>.md` and starts fresh, so
it doesn't grow without bound.

### `grep` vs `search`

- `bigbrain grep <term>` — exact, case-insensitive substring match. Use when
  you know the precise word/name/quote.
- `bigbrain search <query>` — deterministic word-overlap ranking across every
  memory file's body/title/tags, with a phrase-match bonus. Use when you know
  roughly what you're looking for but not the exact wording or which file it's
  in. This is **not** embeddings/vector search — BigBrain's core principle is
  no opaque embeddings — just explainable keyword scoring, good enough to
  replace "guess the file_id" at the scale a flat-file memory store is meant
  for. If your project outgrows this, that's a signal to split memory more,
  not to bolt on a vector DB.

### Concurrency

Every write path (`log`, `compile`) takes the same advisory lock
(`.bigbrain/.lock`), so two agent sessions (or an agent and the pre-commit
hook) writing at the same time serialize instead of interleaving/corrupting
files. A lock older than 120s is treated as abandoned and reclaimed
automatically; `bigbrain status` shows the current lock's pid and age if one
is held, and `bigbrain doctor --fix` will clear a stuck one manually.

### `doctor` (validation, repair, and schema migration)

`bigbrain doctor` checks for: a stale lock file, memory files missing
required frontmatter (`id`, `domain`, `last_updated`), duplicate `id`s across
files, a `log.md` containing content that doesn't match the expected entry
format (e.g. from hand-editing), an invalid `config.yml`, and a stale
`INDEX.md`. Run it plain to see what's wrong (exits 1 if anything is); run
`--fix` to repair everything that's safely auto-fixable (exits 0 once clean —
a fixed issue is never also reported as still-broken). The one thing it never
auto-fixes is malformed `log.md` content, since guessing what a corrupted
entry meant risks losing data — that always needs a human look.

Each memory file also carries a `schema_version` field; `doctor` stamps files
onto the current version. There's only ever been one version so far, but this
is the hook a future BigBrain release would register a real migration
against — `doctor --fix` is the migration command.

### How an agent is expected to use it

1. At session start, read `.bigbrain/INDEX.md` (`bigbrain index`) instead of
   guessing at project structure or past decisions.
2. Pull a specific memory file on demand (`bigbrain read architecture`) when
   it needs deep context on a domain.
   For current implementation, browse with `list_source_files`, search with
   `search_source`, then inspect with `read_source` (or their `source-*` CLI
   equivalents). Those tools create/refresh the source index automatically.
   Check the coverage report and cite source paths/lines; use memory for intent
   and decisions rather than assuming it describes unchanged code.
3. Log non-trivial decisions, task-state changes, learnings, and invariants
   as they happen (`bigbrain log ...`), rather than trying to remember them.
4. Trigger compilation at milestones or session end (`bigbrain compile`) to
   reconcile the log into `memory/*.md` and rebuild `INDEX.md`.

### MCP server

For hosts with native MCP tool-calling, `bigbrain serve-mcp` exposes six memory
tools and five source tools matching `bigbrain/schemas.py` / `.bigbrain/tools.json`:
`read_index`, `read_memory_file`, `append_transaction_log`, `compile_memory`
(with an optional `use_llm` argument), `search_memory` (ranked fuzzy
discovery), and `grep_memory` (exact substring). Source tools are
`source_status`, `list_source_files`, `refresh_source_index`, `search_source`
and `read_source`. It speaks newline-delimited
JSON-RPC 2.0 over stdio — no MCP SDK dependency.

### Library usage

```python
from pathlib import Path
from bigbrain import core

core.init_engine(Path("."))
core.append_log(Path("."), "LEARNING", "domain_knowledge", "Payments API v2", "Uses cursor pagination.")
core.compile_memory(Path("."), reason="milestone")
```

### Tests

```bash
python -m pip install -e .
python tests/test_core.py
```
