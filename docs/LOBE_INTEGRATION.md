# Lobe Integration — BigBrain + Knowledge Lobes

> Handoff document. Written 2026-12-13 by the Sparky session that designed and
> measured the "knowledge lobe" idea. This is a self-contained brief so a fresh
> model (or developer) can pick up where it left off without the Sparky history.

## 1. What this is, in one paragraph

BigBrain already does two things well: (a) durable **memory** (plain Markdown files + a
deterministic log→memory compiler) and (b) a **source index** (Git discovery + SQLite FTS5,
file/line chunks). The lobe work proved a third layer is worth having: **derived facts** —
short, fact-level units (function signatures, defaults, return types, documentation
passages) — retrieved with lexical + optional **semantic (embedding)** search, fused by
reciprocal-rank. The point is to let a local model *answer questions from a project*,
not just grep it.

## 2. The measured evidence this is built on (from the Sparky project)

These numbers justify the design. They are in `~/sparky/05_EVIDENCE_LEDGER.md` equivalents
and `~/sparky/stage*.json`. None of this needs reproducing to trust the shape, but it sets
expectations:

- **A lobe folder of facts answers held-out questions with no training, on any model size.**
  Code questions: 77% (7B), 78% (3B), 74% (1.5B) vs ~10% base. Documentation questions:
  76% across sizes, and **85%** when fairly graded (a model judge) vs ~3–32% base.
- **Keyword search alone misses paraphrase questions.** Semantic (embedding) search is the
  fix. Keyword alone = 80% precision@5; a small embedding model (bge-small-en-v1.5) alone =
  76%; **fused = 85%**. This is why `knowledge-search` fuses both, and why embeddings are
  opt-in but on by default.
- **The base model's own hidden states are bad embeddings** (45%). Use a dedicated embedder
  (bge-small-en-v1.5, ~130 MB, runs on CPU, ~1.7 s for 400 passages).
- **Model-distillation of passages made it worse** (56%). Do not re-add a "rewrite docs into
  facts with an LLM" step; the careful chunker is better. (This is an important negative
  result — someone will be tempted to re-try it.)
- **The router** ("is this request even about this project?") is a simple identifier rule
  (does the request name one of the project's own names?) — 94% in-domain, <1% ordinary
  coding. Cheap and model-free. Not yet wired into BigBrain; see remaining work.

## 3. What was built (this commit)

Two new things, neither touching the memory store:

- **`bigbrain/knowledge.py`** — the knowledge lobe, as a first-class BigBrain module.
  - `extract(root)` → code facts (AST: params / defaults / return types) + documentation
    passages (one fact per bullet / table row, heading-prefixed), no model calls.
  - `index(root, rebuild)` → writes facts to `.bigbrain/cache/knowledge.jsonl` and, if
    `sentence-transformers` is installed, embeddings to `.bigbrain/cache/knowledge.emb.npy`
    with a content hash. Deterministic lexical path always works; embeddings are optional.
  - `search(root, query, top_n, semantic)` → BM25 fused with cosine similarity via
    reciprocal-rank fusion when embeddings are present.
  - `ask(root, question, ...)` → retrieves facts + memory snippets and pipes them to
    `bigbrain.llm.run_llm` (BigBrain still holds no API key; it invokes a configured local
    CLI such as `claude -p` or `llm`).
- **CLI commands** (in `bigbrain/cli.py`):
  - `bigbrain knowledge-index [--rebuild]`
  - `bigbrain knowledge-search <query> [--top N] [--semantic | --no-semantic]`
  - `bigbrain ask <question> [--top N] [--llm-timeout N]`

## 4. Design invariants — do not break these

1. **Memory stays plain Markdown.** Facts are *derived*, written only into
   `.bigbrain/cache/` (gitignored). Nothing writes to `memory/*.md` except `log`/`compile`.
2. **Deterministic-first.** Every new capability must degrade gracefully when
   `sentence-transformers` is absent (lexical only) and when no LLM CLI is configured
   (`ask` returns a clean error). BigBrain must never *require* a model or an API key.
3. **No model calls to index.** Extraction is parsing only. The only model call is `ask`.
4. **Facts are disposable.** `knowledge-index --rebuild` must be able to throw away the
   cache and recompute. Like the source index, not like memory.

## 5. What it is now (after the second iteration)

The design changed substantially from the first handoff, on the strength of
measurements on a real repository (a copy of Wells, 75 Python files + README):

- **Function cards.** A function's separate facts (what it does, parameters, defaults,
  return type) are retrieved as ONE unit, e.g.
  `` `bigbrain.core.compile_memory`: Parses log.md, reconciles memory/*.md files,
  rebuilds INDEX.md. Parameters: root=None, reason='manual', use_llm=False,
  llm_timeout=120. Returns Dict[str, Any].``
- **Docstrings are facts too** (`kind="doc"`), so "what does X do" is answerable; the
  first *sentence* is used, joined across line wraps.
- **Bullets and table rows are individual passages**, with their heading prefixed and
  wrapped continuation lines attached; prose is split at sentence ends, never
  mid-sentence; HTML is stripped but ``<placeholders>`` survive.
- **Reciprocal-rank fusion** of BM25 and the embedding ranking, candidate pool 50.
  Stopwords never vote in BM25 (a rare short word like "do" used to outrank the real
  terms).
- **The gate** for `ask` is: a question passes if it names a project identifier, or its
  best fact is within `gate_similarity` (default 0.70, calibrated on
  bge-small-en-v1.5); otherwise it is declined without a model call. "auto" leaves the
  semantic gate off for other embedding models.
- **No Git required.** Fact discovery uses the source index's exclusion/privacy rules
  with a plain filesystem walk; virtualenvs (any dir with `pyvenv.cfg`) are skipped.
- **Incremental embeddings** keyed by fact text, so edits re-embed only what changed.

### Measured on Wells (hybrid retrieval, final design)

| design | README answer in top 5 | asked function in top 5 |
|---|---|---|
| separate facts, no docstrings (first pass) | 84.9% | 95.8% |
| **function cards + docstrings (shipped)** | **85.3%** | 94.2% |

Gate (identifier OR similarity >= 0.70), 269 in-domain questions vs off-domain sets:

| set | pass rate |
|---|---|
| project questions | 98.9% |
| HumanEval problems | 0.6% |
| MBPP problems | 2.0% |
| general coding prompts | 11.1% |
| questions about another package | 19.9% |

The identifier rule alone passes 94.8% in-domain and 0.6/0.2/7.9/1.5% off-domain.

## 6. Verified state

- `tests/test_knowledge.py` — 32 unittest cases, all passing, runnable with no Git, no
  optional dependencies and no model (semantic logic is exercised through a fake
  embedder, needing only numpy). Covers extraction, passages, cards, cache refresh and
  hand-edited-cache recovery, exclusions, config, imports, the gate, grounded ask, CLI
  and MCP over stdio.
- `benchmarks/knowledge_retrieval.py` — deterministic retrieval smoke benchmark.
- CI runs the new test module and benchmark on Ubuntu and Windows, Python 3.9 and 3.13.
- Automatic: `bigbrain install` derives facts up front; `knowledge-search`/`ask` and the MCP tools re-derive on every call; `source-refresh`/`refresh_source_index` refresh knowledge too. The boot prompt tells agents the facts already exist. No separate enable step.
- MCP tools `search_knowledge` and `ask_knowledge`; CLI `knowledge-index`,
  `knowledge-search`, `ask`, `knowledge-add`; config under `knowledge:` in
  `.bigbrain/config.yml`; `[semantic]` extra in `pyproject.toml`; version 1.2.0.

## 7. What is left for a release

1. Tag `v1.2.0` and push: the trusted-publishing workflow publishes to PyPI on `v*` tags.
2. (Optional) an end-to-end `ask` quality number on a real repo with an actual local
   model, for the README. Not done in the measured pass; the retrieval numbers above are
   the current evidence.
3. (Optional) constrained decoding for `ask` output; not needed for the facts themselves.
