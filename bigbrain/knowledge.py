"""Knowledge lobe for BigBrain: project facts, derived and retrievable.

BigBrain's memory is human-authored Markdown; its source index is file/line chunks.
A *knowledge lobe* adds the missing layer the lobe work proved out: short, fact-level
units (function signatures, defaults, return types, and doc passages) plus optional
semantic (embedding) retrieval fused with lexical search.

Design invariants (match plan.md's principles):
- Facts are DERIVED, not authored. They are rebuilt from the working tree into
  `.bigbrain/cache/knowledge.jsonl` and never written into `memory/*.md`.
- Deterministic-first. Lexical (BM25) search always works with no dependencies.
  Embeddings are an opt-in upgrade; if `sentence-transformers` is absent the
  hybrid search silently degrades to lexical.
- No model calls to *index*. Extraction is AST/parsing only, like the source index.
- `ask` is the only model call, and it reuses `bigbrain.llm.run_llm`, so BigBrain
  still never holds an API key.

Every function takes an explicit `root` like the rest of the engine.
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import core

FACTS_FILE = "knowledge.jsonl"
EMB_FILE = "knowledge.emb.npy"
EMB_HASH_FILE = "knowledge.emb.hash"

_SKIP_DIRS = {"tests", "test", "__pycache__", "venv", ".venv", "node_modules",
              "migrations", "build", "dist", "generated", "vendor"}
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


# ---- fact extraction (no model, mirrors the lobe code-fact + doc-chunk logic) ----
def _tokens(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", _CAMEL.sub(" ", text).lower().replace("_", " "))


def code_facts(root: Path, exclude=None) -> List[Dict[str, Any]]:
    skip = _SKIP_DIRS | set(exclude or [])
    facts: List[Dict[str, Any]] = []
    seen = set()
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if any(p in skip or p.startswith(".") for p in rel.parts[:-1]) or path.name.startswith("_"):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(text)
        except Exception:
            continue
        mod = ".".join(rel.with_suffix("").parts)
        lines = text.splitlines()
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef) or node.name.startswith("_"):
                continue
            fq = f"{mod}.{node.name}"
            if fq in seen:
                continue
            seen.add(fq)
            src = lines[node.lineno - 1].strip() if node.lineno <= len(lines) else ""
            base = {"fq": fq, "src": src, "file": str(rel), "line": node.lineno, "kind": ""}
            args = [x.arg for x in node.args.args]
            if args:
                facts.append(dict(base, kind="params", answer=", ".join(args),
                                  text=f"The parameters of `{fq}` are"))
            first = len(args) - len(node.args.defaults)
            for i, d in enumerate(node.args.defaults):
                if d is not None:
                    facts.append(dict(base, kind="default", param=args[first + i],
                                      answer=ast.unparse(d),
                                      text=f"The default value of `{args[first + i]}` in `{fq}` is"))
            if node.returns and ast.unparse(node.returns) != "None":
                facts.append(dict(base, kind="return", answer=ast.unparse(node.returns),
                                  text=f"`{fq}` returns"))
    return facts


def doc_passages(text: str, limit: int = 500) -> List[str]:
    out, buf, heading, code = [], [], "", False

    def flush():
        if buf:
            p = " ".join(buf).strip()
            if heading and not p.startswith(heading):
                p = heading + ": " + p
            if len(p) > 20:
                out.append(p[:900])
        buf.clear()

    def emit(s):
        s = s.strip()
        if s and len(s) > 12:
            if heading and not s.startswith(heading):
                s = heading + ": " + s
            out.append(s[:900])

    for line in text.splitlines():
        raw = line.strip()
        if raw.startswith("```"):
            code = not code
            continue
        if code or raw.startswith("<!--"):
            continue
        s = re.sub(r"<[^>]+>", "", raw).strip()
        if raw.count("](#") >= 2 or "![" in raw:
            continue
        s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s).strip()
        s = re.sub(r"^[*+-]\s+|\d+\.\s+", "", s)
        if not s or re.fullmatch(r"[|:\- ]+", s):
            continue
        if s.startswith("#"):
            flush()
            heading = re.sub(r"^#+\s*", "", s).strip()
            continue
        if s.startswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                emit(" | ".join(cells))
            continue
        buf.append(s)
        if len(" ".join(buf)) > limit:
            flush()
    flush()
    return out


def _fact_line(f: Dict[str, Any]) -> str:
    if f["kind"] == "passage":
        return f["answer"]
    return f["text"] + " " + f["answer"] + "."


def identifiers(root: Optional[Path] = None) -> List[str]:
    """The project's own names, for a model-free 'is this about the project?' gate.

    Derived from fact qualified names (module and function parts long or
    distinct enough to be project-specific) plus the repo directory name. A
    request that names none of these is very unlikely to be about this project.
    """
    root = core.paths(root).root
    facts = _load_facts(root)
    ids = {root.name.lower()} if root.name else set()
    for f in facts:
        if f.get("kind") == "passage":
            continue
        for part in f.get("fq", "").split(".")[:-1]:
            if len(part) >= 4 and ("_" in part or re.search(r"[A-Z0-9]", part) or len(part) >= 7):
                ids.add(part.lower())
    return sorted(ids)


def extract(root: Optional[Path] = None, doc_globs=None) -> List[Dict[str, Any]]:
    """All derived facts: code facts plus documentation passages."""
    root = core.paths(root).root
    facts = code_facts(root)
    for g in doc_globs or ["README.md", "docs/**/*.md"]:
        for p in sorted(root.glob(g)):
            if p.is_file():
                try:
                    text = p.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    continue
                for i, passage in enumerate(doc_passages(text)):
                    facts.append({"kind": "passage", "fq": f"{p}#{i}", "answer": passage,
                                  "src": "", "file": str(p), "line": 0})
    return facts


# ---- retrieval (deterministic BM25 + optional embeddings) ----
class BM25:
    def __init__(self, docs: List[str]):
        self.docs = [_tokens(d) for d in docs]
        self.n = len(self.docs)
        self.avg = sum(len(d) for d in self.docs) / max(1, self.n)
        self.df: Dict[str, int] = {}
        for d in self.docs:
            for t in set(d):
                self.df[t] = self.df.get(t, 0) + 1

    def rank(self, query: str, k: int) -> List[int]:
        q = set(_tokens(query))
        scored = []
        for i, d in enumerate(self.docs):
            tf: Dict[str, int] = {}
            for t in d:
                if t in q:
                    tf[t] = tf.get(t, 0) + 1
            s = 0.0
            for t, f in tf.items():
                idf = math.log(1 + (self.n - self.df[t] + 0.5) / (self.df[t] + 0.5))
                s += idf * f * 2.2 / (f + 1.5 * (1 - 0.75 + 0.75 * len(d) / self.avg))
            if s > 0:
                scored.append((s, i))
        scored.sort(reverse=True)
        return [i for _, i in scored[:k]]


def _embed(texts: List[str]):
    """Embeddings if sentence-transformers is installed; else None (deterministic fallback)."""
    try:
        import numpy as np
        from sentence_transformers import SentenceTransformer
        import os
        model = SentenceTransformer(os.environ.get("BIGBRAIN_EMBED_MODEL", "BAAI/bge-small-en-v1.5"))
        return np.asarray(model.encode(texts, normalize_embeddings=True), dtype="float32")
    except Exception:
        return None


def _emb_paths(root: Path):
    cache = root / ".bigbrain" / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    ignore = cache / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    return cache / FACTS_FILE, cache / EMB_FILE, cache / EMB_HASH_FILE


def _load_embeddings(root: Path, facts_path: Path, emb_path: Path, hash_path: Path):
    if not (emb_path.exists() and hash_path.exists()):
        return None
    try:
        body = facts_path.read_text(encoding="utf-8")
        if hash_path.read_text(encoding="utf-8").strip() != hashlib.md5(body.encode()).hexdigest():
            return None
        import numpy as np
        return np.load(emb_path)
    except Exception:
        return None


def index(root: Optional[Path] = None, rebuild: bool = False) -> Dict[str, Any]:
    """Rebuild the derived knowledge facts (and embeddings) into the cache."""
    p = core.paths(root)
    facts_path, emb_path, hash_path = _emb_paths(p.root)
    facts = extract(p.root)
    facts_path.write_text("".join(json.dumps(f) + "\n" for f in facts), encoding="utf-8")
    emb = None
    if rebuild or not _load_embeddings(p.root, facts_path, emb_path, hash_path):
        emb = _embed([_fact_line(f) for f in facts])
        if emb is not None:
            import numpy as np
            np.save(emb_path, emb)
            hash_path.write_text(hashlib.md5(facts_path.read_bytes()).hexdigest(), encoding="utf-8")
    return {"facts": len(facts), "embeddings": bool(emb is not None or (emb_path.exists() and hash_path.exists()))}


def _load_facts(root: Path) -> List[Dict[str, Any]]:
    facts_path, _, _ = _emb_paths(root)
    if not facts_path.exists():
        return []
    return [json.loads(line) for line in facts_path.read_text(encoding="utf-8").splitlines() if line.strip()]


def search(root: Optional[Path] = None, query: str = "", top_n: int = 8, semantic: bool = True):
    """Hybrid retrieval over knowledge facts: BM25 fused with embeddings (if present)."""
    p = core.paths(root)
    facts = _load_facts(p.root)
    if not facts:
        return []
    lines = [_fact_line(f) + " " + f.get("src", "") for f in facts]
    bm = BM25(lines)
    lex = bm.rank(query, max(top_n * 4, 20))
    ids = list(lex)
    if semantic:
        facts_path, emb_path, hash_path = _emb_paths(p.root)
        emb = _load_embeddings(p.root, facts_path, emb_path, hash_path)
        if emb is not None:
            v = _embed([query])
            if v is not None:
                import numpy as np
                sims = emb @ v[0]
                dense = list(np.argsort(-sims)[: max(top_n * 4, 20)])
                score: Dict[int, float] = {}
                for rank, i in enumerate(lex):
                    score[i] = score.get(i, 0) + 1.0 / (60 + rank + 1)
                for rank, i in enumerate(dense):
                    score[i] = score.get(i, 0) + 1.0 / (60 + rank + 1)
                ids = [i for i, _ in sorted(score.items(), key=lambda kv: -kv[1])]
    out = []
    for i in ids[:top_n]:
        f = facts[i]
        out.append({"fq": f.get("fq", ""), "kind": f["kind"], "text": lines[i],
                    "answer": f.get("answer", ""), "file": f.get("file", ""), "line": f.get("line", 0)})
    return out


def ask(root: Optional[Path] = None, question: str = "", top_n: int = 6, timeout: int = 120):
    """Answer a question from memory + knowledge using the configured LLM CLI."""
    from . import llm
    p = core.paths(root)
    facts = search(p.root, question, top_n=top_n)
    mem = core.search(p.root, question, top_n=4)
    parts = ["Answer the question using only the reference material. Be short and exact.\n"]
    if facts:
        parts.append("Reference facts:\n" + "\n".join("- " + f["text"] for f in facts))
    if mem:
        parts.append("Relevant memory:\n" + "\n".join("- " + m["snippet"] for m in mem))
    parts.append(f"\nQuestion: {question}")
    return llm.run_llm(p.root, "\n".join(parts), timeout=timeout)
