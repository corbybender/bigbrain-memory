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

- [x] `bigbrain/knowledge.py` written and `python3 -m py_compile` clean.
- [x] `knowledge-index` works: extracted 159 facts from the BigBrain repo itself
  (deterministic path, no embeddings installed in system Python).
- [x] `knowledge-search` returns ranked facts.
- [x] `ask` returns a clean `[BigBrain] Error: ...` when the LLM CLI fails.
- [ ] **Not yet run end-to-end with embeddings.** `sentence-transformers` is installed only
  in `~/sparky/.venv`, not the system Python. To enable semantic search: `pip install
  sentence-transformers`, then `knowledge-index --rebuild` and confirm `embeddings: true`.
- [ ] **No tests added.** There are existing tests in `tests/` (`test_core.py`,
  `test_source.py`); a `tests/test_knowledge.py` should cover: extract on a tiny fixture
  repo, index→search round-trip, deterministic fallback, cache gitignore.
- [ ] **The router is not wired in.** The identifier rule from Sparky (section 2) is not yet
  in BigBrain. It belongs either as a `knowledge-search --router` gate or inside `ask`.

## 6. Remaining work (ordered)

1. **Add `tests/test_knowledge.py`.** Highest priority for trust. Use a tiny temp repo with
   one typed function and a small README; assert fact kinds and a search hit.
2. **Enable + verify semantic search** in an environment with `sentence-transformers`
   installed (or `BIGBRAIN_EMBED_MODEL` pointed at a local model). Confirm `embeddings: true`
   and that a paraphrase query ("which checker runs after a write?") returns the ruff fact.
3. **Wire the identifier router** (optional but recommended): expose the project's own
   identifiers from facts and add a `--router`/gate flag to `ask` so it answers only when
   the question is in-domain.
4. **Expose knowledge through MCP** (`bigbrain/mcp_server.py`): add `knowledge_search` and
   `knowledge_ask` tools so hosts with native tool-calling get the lobe for free.
5. **Docs**: add a "Knowledge lobes" section to `README.md` (the three commands, what they
   do, the "embedding is opt-in" note).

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
