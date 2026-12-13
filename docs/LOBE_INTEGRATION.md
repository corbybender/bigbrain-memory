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

## 5. Current status (what is done / verified)

- [x] `bigbrain/knowledge.py` written and compiling.
- [x] `knowledge-index` works (176 facts from the BigBrain repo, deterministic path).
- [x] `knowledge-search` returns ranked facts.
- [x] `ask` returns a clean error when the LLM CLI fails.
- [x] `tests/test_knowledge.py` — 5 tests, all passing (extraction, doc passages,
  index→search round-trip, deterministic fallback, ask-requires-llm).
- [x] Semantic path verified end-to-end under a venv with `sentence-transformers`:
  `index` reports `embeddings: True` and a paraphrase query returns the right facts.
- [x] MCP tools `search_knowledge` and `ask_knowledge` added and smoke-tested.
- [x] `knowledge.identifiers()` added (the model-free router primitive).
- [x] README "Knowledge lobes" section added; command table updated.
- [ ] **Router not yet *wired* into `ask`.** `identifiers()` exists; the gate
  ("answer only if the question names a project identifier") is not yet applied.

## 6. Remaining work (ordered)

1. **Wire the identifier router** into `ask` (and/or a `knowledge-search --require-id`
   flag): use `knowledge.identifiers()` to decide in-domain vs. out-of-domain, so `ask`
   can answer "not about this project" instead of hallucinating. (Primitive exists.)
2. **Packaging/deps.** Decide whether `sentence-transformers` becomes an optional extra
   (e.g. `pip install bigbrain-memory[semantic]`) vs. a documented manual install.
   Currently it is documented as a manual install only.
3. **Release.** Bump version in `pyproject.toml`, tag, and let the existing PyPI
   trusted-publish workflow ship it.
4. (Nice-to-have) Evaluate `ask` quality on a real repo and add the number to the README.

## 7. How to verify the whole thing, fresh

```bash
cd <some python project>            # any repo with typed Python functions
pip install sentence-transformers   # optional, enables semantic search
bigbrain knowledge-index            # builds .bigbrain/cache/knowledge.jsonl (+ embeddings)
bigbrain knowledge-search "what is the default timeout"
bigbrain ask "how do I run a shell command in a sandbox"   # needs a working llm_command
```

Expected: `knowledge-search` returns fact lines with `[params]` / `[default]` / `[return]` /
`[passage]` kinds and file:line. `ask` returns a grounded answer when `llm_command` is set
in `.bigbrain/config.yml` (e.g. `llm_command: "claude -p"`).

## 8. Key file locations

- `bigbrain/knowledge.py` — the whole lobe (extract / index / search / ask).
- `bigbrain/cli.py` — `knowledge-index`, `knowledge-search`, `ask` + `_cmd_knowledge`.
- `.bigbrain/cache/` — derived facts + embeddings (gitignored, disposable).
- `plan.md` — BigBrain's core principles (read before changing anything).

## 9. The honest framing (so it isn't oversold)

This is a **knowledge / retrieval** upgrade, not a "small model becomes a big model"
breakthrough. It makes a local model *know a project* for free. It does not make a small
model *reason or code* at frontier quality — that is the model's own ability, and the
Sparky measurements were explicit about it. Keep that framing in any README text.
