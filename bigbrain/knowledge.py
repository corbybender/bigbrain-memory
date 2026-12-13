"""Knowledge lobes for BigBrain: derived project facts, findable by keyword or by meaning.

Memory is what people wrote down about a project. The source index is its files, by
line. A *knowledge lobe* is the layer in between: short, fact-level units derived
straight from the code and its documentation -- what a function takes, what it
returns, what an argument defaults to, what a paragraph of the README says -- so a
model can be handed the few facts that answer a question instead of a folder it has
to read first.

Contracts (design notes and measurements: docs/LOBE_INTEGRATION.md):

- Derived, never authored. Facts are rebuilt from the working tree into
  ``.bigbrain/cache/`` whenever their inputs change. Memory files are never touched.
- Deterministic first. Extraction is parsing only and keyword (BM25) search works
  with no optional dependencies. Semantic search needs the ``semantic`` extra
  (``pip install bigbrain-memory[semantic]``) and fuses an embedding model's ranking
  with the keyword ranking; without it, search quietly stays lexical.
- No Git required, and the source index's privacy and exclusion rules apply, so
  ``.env``, keys, virtualenvs and configured excludes never become facts.
- Exactly one model call exists, in :func:`ask`, which reuses :mod:`bigbrain.llm`:
  BigBrain itself never holds an API key.

Every public function takes an explicit ``root`` (the project directory), like the
rest of the engine.
"""
from __future__ import annotations

import ast
import contextlib
import hashlib
import json
import math
import os
import re
import stat
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, List, Optional

from . import core

CACHE_VERSION = 1
FACTS_FILE = "knowledge.jsonl"
META_FILE = "knowledge.meta.json"
EMB_FILE = "knowledge.emb.npz"
IMPORT_DIR = "knowledge"           # .bigbrain/knowledge/: passages a user imported by hand
DEFAULT_EMBED_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_DOCS = ["README.md", "docs/**/*.md", "doc/**/*.md"]
# Test and example code is rarely what a question is about, and it adds a lot of
# near-duplicate signatures. Override with `knowledge.skip_dirs` in config.yml.
DEFAULT_SKIP_DIRS = ["tests", "test", "examples", "benchmarks", "migrations"]
CODE_SUFFIXES = (".py",)
KINDS = ("params", "default", "return", "doc", "passage")
MAX_PASSAGE_CHARS = 900
# Directory names that merely hold a package (src/, lib/, ...): never the project's own name.
_PACKAGE_CONTAINERS = {"src", "lib", "libs", "pkg", "packages", "python"}
MAX_ANSWER_CHARS = 200

# One "what does it do" fact per documented function. The measured retrieval work
# covered signature facts only; the switch stays so that can be re-checked.
INCLUDE_DOCSTRINGS = True
# A README bullet is usually one fact ("`grep` — exact substring search..."). With this
# on each bullet is its own passage and wrapped continuation lines stay attached to it.
BULLETS_AS_PASSAGES = True
# How many candidates each of keyword and semantic ranking contribute before fusion.
FUSION_POOL = 50
# A function's facts (what it does, its parameters, defaults, return type) are retrieved
# as one compact card instead of four or five lines that all share its name and crowd
# out everything else. The facts file keeps the atomic facts either way.
GROUP_BY_FUNCTION = True
# `ask` declines a question that names nothing of the project unless the embedding
# similarity of its best fact reaches this. Calibrated on bge-small-en-v1.5 with the
# Wells request sets (docs/LOBE_INTEGRATION.md); "auto" leaves it off for other models.
DEFAULT_GATE_SIMILARITY = 0.70
_CALIBRATED_MODEL = "bge-small-en-v1.5"

_JUNK_DOCSTRINGS = {"args:", "arguments:", "attributes:", "example:", "examples:", "note", "notes:",
                    "parameters:", "raises:", "returns:", "todo", "usage:", "yields:"}

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# Never allowed to vote in keyword ranking: in BM25 a rare short word ("do", "its")
# outranks the words a question is actually about. Also excluded from the gate below.
_STOPWORDS = frozenset("""
a about above after again all am an and any are as at be been before being below between both
but by can could did do does doing down during each else etc few for from further had has have
having he her here hers him his how i if in into is it its itself just me more most my myself
no nor not now of off on once only or other our ours out over own same she should so some such
than that the their theirs them then there these they this those through to too under until up
us very was we were what when where which while who whom why will with would you your yours
""".split())

_HTML_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9]*(?:\s[^<>]*)?/?>")
_HTML_NAMES = frozenset("""
a abbr b blockquote body br center code details div em h1 h2 h3 h4 h5 h6 head hr html i img kbd li
link meta ol p pre small span strong style sub summary sup table tbody td th thead tr ul
""".split())


def _strip_html(text: str) -> str:
    """Remove real HTML tags but keep ``<placeholders>`` such as ``<path>`` or ``<file_id>``."""
    def replace(match: "re.Match") -> str:
        inner = match.group(0)[1:-1].strip()
        name = inner.split(None, 1)[0].strip("/").lower()
        return "" if (name in _HTML_NAMES or len(inner.split()) > 1 or inner.endswith("/")) else match.group(0)
    return _HTML_TAG.sub(replace, text)

class KnowledgeError(RuntimeError):
    """An actionable knowledge-lobe failure; memory and source remain usable."""


# --------------------------------------------------------------------------
# configuration
# --------------------------------------------------------------------------
def settings(root: Optional[Path] = None) -> Dict[str, Any]:
    """Validated `knowledge:` section of .bigbrain/config.yml, with defaults."""
    raw = core.load_config(root).get("knowledge", {})
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise KnowledgeError("knowledge config must be a mapping.")
    docs = raw.get("docs", DEFAULT_DOCS)
    skip = raw.get("skip_dirs", DEFAULT_SKIP_DIRS)
    semantic = raw.get("semantic", True)
    gate = raw.get("gate_similarity", "auto")
    if (not isinstance(docs, list) or not docs
            or not all(isinstance(x, str) and x.strip() for x in docs)):
        raise KnowledgeError("knowledge.docs must be a non-empty list of glob patterns.")
    if not isinstance(skip, list) or not all(isinstance(x, str) and x.strip() for x in skip):
        raise KnowledgeError("knowledge.skip_dirs must be a list of directory names.")
    if type(semantic) is not bool:
        raise KnowledgeError("knowledge.semantic must be true or false.")
    if gate != "auto" and gate is not None and not (isinstance(gate, (int, float)) and 0 <= gate <= 1):
        raise KnowledgeError('knowledge.gate_similarity must be "auto", null, or a number from 0 to 1.')
    return {"docs": [x.strip() for x in docs],
            "skip": {x.strip().lower() for x in skip},
            "semantic": semantic,
            "gate_similarity": gate if gate is None or gate == "auto" else float(gate)}


def _glob_regex(pattern: str) -> "re.Pattern":
    """Project-relative glob -> regex. `**/` spans zero or more directories, `*` stays inside one."""
    pattern = pattern.replace("\\", "/")
    if pattern.startswith("./"):
        pattern = pattern[2:]
    out: List[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:[^/]+/)*")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z", re.IGNORECASE)


# --------------------------------------------------------------------------
# text
# --------------------------------------------------------------------------
def _tokens(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", _CAMEL.sub(" ", text).lower().replace("_", " "))


def _content(text: str) -> set:
    """Words that carry meaning: three or more characters, not a stopword."""
    return {t for t in _tokens(text) if len(t) >= 3 and t not in _STOPWORDS}


def _is_identifier(part: str) -> bool:
    """A name specific enough to mark a request as being about this project."""
    if len(part) < 4:
        return False
    return "_" in part or bool(re.search(r"[A-Z0-9]", part)) or len(part) >= 7


def _one_line(text: str, limit: int) -> str:
    line = re.sub(r"\s+", " ", text).strip()
    return line[:limit]


def _sentence(text: str) -> str:
    text = text.strip()
    return text if not text or text[-1] in ".!?:)" else text + "."


# --------------------------------------------------------------------------
# extraction (parsing only: no model, no network)
# --------------------------------------------------------------------------
def _module_name(rel: str) -> str:
    parts = list(PurePosixPath(rel).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def code_facts(rel: str, text: str) -> List[Dict[str, Any]]:
    """Signature and docstring facts for the public functions and methods in one module."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return []
    lines = text.splitlines()
    module = _module_name(rel)
    facts: List[Dict[str, Any]] = []
    seen = set()

    def add(fact: Dict[str, Any]) -> None:
        key = (fact["fq"], fact["kind"], fact.get("param"), fact["answer"])
        if key not in seen:
            seen.add(key)
            facts.append(fact)

    def visit(nodes: List[Any], prefix: str, in_class: bool) -> None:
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name.startswith("_"):
                    continue
                fq = f"{prefix}.{node.name}"
                base = {"fq": fq, "file": rel, "source": "code"}
                if 0 < node.lineno <= len(lines):
                    base["line"] = node.lineno
                    base["src"] = lines[node.lineno - 1].strip()
                args = node.args
                positional = [x.arg for x in list(getattr(args, "posonlyargs", [])) + list(args.args)]
                public = list(positional)
                if in_class and public and public[0] in ("self", "cls"):
                    public = public[1:]
                if public:
                    add(dict(base, kind="params", answer=", ".join(public),
                             text=f"The parameters of `{fq}` are {', '.join(public)}."))
                first_default = len(positional) - len(args.defaults)
                defaults = [(positional[first_default + i], d) for i, d in enumerate(args.defaults)
                            if first_default + i < len(positional)]
                defaults += [(k.arg, d) for k, d in zip(args.kwonlyargs, args.kw_defaults)]
                for name, value in defaults:
                    if value is None:
                        continue
                    try:
                        rendered = ast.unparse(value)
                    except Exception:  # noqa: BLE001 - exotic default expressions are simply skipped
                        continue
                    if len(rendered) > MAX_ANSWER_CHARS:
                        continue
                    add(dict(base, kind="default", param=name, answer=rendered,
                             text=f"The default value of `{name}` in `{fq}` is {rendered}."))
                if node.returns is not None:
                    try:
                        returns = ast.unparse(node.returns)
                    except Exception:  # noqa: BLE001
                        returns = ""
                    if returns and returns != "None" and len(returns) <= MAX_ANSWER_CHARS:
                        add(dict(base, kind="return", answer=returns, text=f"`{fq}` returns {returns}."))
                if INCLUDE_DOCSTRINGS:
                    doc = _docstring(node)
                    if doc:
                        add(dict(base, kind="doc", answer=doc, text=f"`{fq}`: {doc}"))
            elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                class_path = f"{prefix}.{node.name}"
                if INCLUDE_DOCSTRINGS:
                    doc = _docstring(node)
                    if doc:
                        add({"fq": class_path, "file": rel, "source": "code", "kind": "doc",
                             "answer": doc, "text": f"`{class_path}`: {doc}"})
                visit(node.body, class_path, True)

    visit(tree.body, module, False)
    return facts


_ABBREVIATIONS = {"e.g", "i.e", "vs", "etc", "eg", "ie", "cf"}


def _first_sentence(text: str) -> str:
    """The first sentence of `text`, joined across line wraps; abbreviations don't end it."""
    text = _one_line(text, 4000)
    for match in re.finditer(r"[.!?](?=\s|$)", text):
        before = text[:match.start()]
        if len(before) >= 8 and before.rsplit(" ", 1)[-1].lower() not in _ABBREVIATIONS:
            return _one_line(before + text[match.start()], MAX_ANSWER_CHARS)
    return _one_line(text, MAX_ANSWER_CHARS)


def _docstring(node: Any) -> str:
    doc = ast.get_docstring(node)
    if not doc:
        return ""
    first = _first_sentence(doc).strip()
    if len(first) < 8 or first.lower().rstrip(".").rstrip(":") in _JUNK_DOCSTRINGS:
        return ""
    return _sentence(first)


def _prose_cut(text: str, limit: int) -> int:
    """Where to split over-long prose: the sentence end nearest the limit, else a space."""
    window = re.compile(r"[.!?](?=\s)")
    ends = [m.end() for m in window.finditer(text) if limit * 0.5 <= m.end() <= limit * 1.5]
    if ends:
        return min(ends, key=lambda position: abs(position - limit))
    space = text.rfind(" ", limit // 2, limit * 3 // 2)
    return space + 1 if space > 0 else limit


def doc_passages(text: str, limit: int = 500) -> List[str]:
    """Documentation split into passages.

    A bullet is one passage and a table row is one passage, because that is where
    configuration facts live ("`SHELL_TIMEOUT` | `120` | Max seconds..."). Prose is
    split at sentence boundaries near `limit` characters, never mid-sentence. Every
    passage is prefixed with its heading path so it carries its context. Code blocks,
    HTML, badges and tables of contents are dropped.
    """
    out: List[str] = []
    buf: List[str] = []
    state = {"heading": "", "bullet": None}

    def prefix(text: str) -> str:
        heading = state["heading"]
        return text if not heading or text.startswith(heading) else f"{heading}: {text}"

    def push(text: str) -> None:
        text = prefix(text.strip())
        if len(text) > 20:
            out.append(text)

    def flush() -> None:
        text, buf[:] = _one_line(" ".join(buf), 10 ** 7), []
        state["bullet"] = None
        while len(text) > limit:
            cut = _prose_cut(text, limit)
            push(text[:cut])
            text = text[cut:].strip()
        if text:
            push(text)

    for line in text.splitlines():
        raw = line.strip()
        if raw.startswith("```"):
            state["code"] = not state.get("code", False)
            continue
        if state.get("code") or raw.startswith("<!--"):
            continue
        s = _strip_html(raw).strip()
        if raw.count("](#") >= 2 or "![" in raw:
            continue
        s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s).strip()
        if not s or re.fullmatch(r"[|:\- ]+", s):
            continue
        if s.startswith("#"):
            flush()
            state["heading"] = re.sub(r"^#+\s*", "", s).strip()
            continue
        if s.startswith("|"):
            flush()
            cells = [c.strip() for c in s.strip("|").split("|")]
            if cells and not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                push(" | ".join(cells))
            continue
        item = re.sub(r"^[*+-]\s+|\d+\.\s+", "", s)
        if BULLETS_AS_PASSAGES:
            indent = len(line) - len(line.lstrip())
            if state["bullet"] is not None and indent >= 2:
                bullet = state["bullet"]
                out[bullet] = _one_line(out[bullet] + " " + s, MAX_PASSAGE_CHARS)
                continue
            if item != s:
                flush()
                push(item)
                if out and out[-1].startswith(prefix(item[:12])):
                    state["bullet"] = len(out) - 1
                continue
        elif item != s:
            # measured behaviour of the first version: bullets are merged into the prose
            s = item
        state["bullet"] = None
        buf.append(s)
    flush()
    return out


# --------------------------------------------------------------------------
# discovery: which files facts may be derived from
# --------------------------------------------------------------------------
def _is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _wanted(rel: str, doc_patterns: List["re.Pattern"]) -> bool:
    lower = rel.lower()
    if lower.endswith(CODE_SUFFIXES):
        name = lower.rsplit("/", 1)[-1]
        return name == "__init__.py" or not name.startswith("_")
    return any(pattern.match(rel) for pattern in doc_patterns)


def _inputs(root: Path, cfg: Dict[str, Any]) -> Dict[str, str]:
    """{relative path: text} of every file facts are derived from, respecting the
    source index's exclusions. No Git needed, so this works in any folder."""
    from . import source  # local import: knowledge is an optional layer

    rules = source._settings(root)             # same exclude patterns and size cap as source
    doc_patterns = [_glob_regex(pattern) for pattern in cfg["docs"]]
    files: Dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        keep = []
        for name in sorted(dirnames):
            rel = _relative(here / name, root)
            if (source._excluded(rel, rules) or name.lower() in cfg["skip"] or _is_link(here / name)
                    or name.endswith((".egg-info", ".dist-info")) or (here / name / "pyvenv.cfg").is_file()):
                continue
            keep.append(name)
        dirnames[:] = keep
        for name in sorted(filenames):
            path = here / name
            rel = _relative(path, root)
            if (source._excluded(rel, rules) or _is_link(path) or not _wanted(rel, doc_patterns)):
                continue
            try:
                info = path.stat()
                if not stat.S_ISREG(info.st_mode) or info.st_size > rules["max_file_bytes"]:
                    continue
                text = path.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError):
                continue
            if "\0" not in text:
                files[rel] = text
    return files


def _imports(root: Path) -> List[Dict[str, Any]]:
    """Passages a user imported with `bigbrain knowledge-add` (.bigbrain/knowledge/*.jsonl)."""
    folder = root / ".bigbrain" / IMPORT_DIR
    facts: List[Dict[str, Any]] = []
    if not folder.is_dir():
        return facts
    for path in sorted(folder.glob("*.jsonl")):
        if _is_link(path):
            continue
        name = _relative(path, root)
        count = 0
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                raise KnowledgeError(f"{name} line {number} is not valid JSON.") from None
            text = _one_line(str(row.get("text", "")), MAX_PASSAGE_CHARS) if isinstance(row, dict) else ""
            if text:
                count += 1
                facts.append({"fq": f"imported/{path.stem}#{count - 1}", "kind": "passage", "answer": text,
                              "text": text, "src": "", "file": name, "line": number, "source": "imported"})
    return facts


def _extract(inputs: Dict[str, str], imports: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    facts: List[Dict[str, Any]] = []
    seen = set()
    for rel in sorted(inputs):
        text = inputs[rel]
        if rel.lower().endswith(CODE_SUFFIXES):
            facts.extend(code_facts(rel, text))
            continue
        for number, passage in enumerate(doc_passages(text)):
            facts.append({"fq": f"{rel}#{number}", "kind": "passage", "answer": passage, "text": passage,
                          "src": "", "file": rel, "line": 0, "source": "docs"})
    facts.extend(imports)
    unique = []
    for fact in facts:
        key = (fact["file"], fact.get("line", 0), fact["kind"], fact["text"])
        if key not in seen:
            seen.add(key)
            unique.append(fact)
    return unique


def _fingerprint(inputs: Dict[str, str], imports: List[Dict[str, Any]], cfg: Dict[str, Any]) -> str:
    """Changes whenever the derived facts could change."""
    digest = hashlib.md5()
    digest.update(json.dumps([CACHE_VERSION, INCLUDE_DOCSTRINGS, BULLETS_AS_PASSAGES, GROUP_BY_FUNCTION, cfg["docs"],
                             sorted(cfg["skip"])],
                             sort_keys=True).encode("utf-8"))
    for rel in sorted(inputs):
        digest.update(rel.encode("utf-8"))
        digest.update(hashlib.md5(inputs[rel].encode("utf-8")).digest())
    for fact in imports:
        digest.update(json.dumps([fact["file"], fact["line"], fact["text"]], sort_keys=True).encode("utf-8"))
    return digest.hexdigest()


# --------------------------------------------------------------------------
# retrieval: BM25, optional embeddings, fusion
# --------------------------------------------------------------------------
def _card(group: List[Dict[str, Any]]) -> Dict[str, Any]:
    """One retrieval unit for one function, e.g.
    `` `wells.sandbox.run_shell`: Run a command in the sandbox. Parameters: command, workspace, timeout=120. Returns str.``"""
    first = group[0]
    names = next((fact["answer"].split(", ") for fact in group if fact["kind"] == "params"), [])
    defaults = {fact["param"]: fact["answer"] for fact in group if fact["kind"] == "default"}
    doc = next((fact["answer"] for fact in group if fact["kind"] == "doc"), "")
    returns = next((fact["answer"] for fact in group if fact["kind"] == "return"), "")
    order = list(names) + [name for name in defaults if name not in names]
    text = f"`{first['fq']}`"
    if doc:
        text += f": {doc}"
    if order:
        text += " Parameters: " + ", ".join(f"{name}={defaults[name]}" if name in defaults else name
                                            for name in order) + "."
    if returns:
        text += f" Returns {returns}."
    return {"fq": first["fq"], "kind": "function", "text": text, "src": " ".join(
        dict.fromkeys(fact.get("src", "") for fact in group)), "file": first.get("file", ""),
        "line": first.get("line", 0), "source": "code"}


def _units(facts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """What retrieval actually ranks: one unit per function, one per passage."""
    out: List[Dict[str, Any]] = []
    i = 0
    while i < len(facts):
        fact = facts[i]
        if fact.get("source") != "code":
            out.append(fact)
            i += 1
            continue
        j = i
        while j < len(facts) and facts[j].get("source") == "code" and facts[j].get("fq") == fact.get("fq"):
            j += 1
        out.append(_card(facts[i:j]) if GROUP_BY_FUNCTION else fact)
        i = j if GROUP_BY_FUNCTION else i + 1
    return out


class BM25:
    """Keyword ranking over fact lines. Pure Python, no dependencies."""

    def __init__(self, docs: List[str]):
        self.docs = [_tokens(d) for d in docs]
        self.n = len(self.docs)
        self.avg = sum(len(d) for d in self.docs) / max(1, self.n)
        self.df: Dict[str, int] = {}
        for doc in self.docs:
            for term in set(doc):
                self.df[term] = self.df.get(term, 0) + 1

    def score(self, query: str, i: int) -> float:
        """BM25 of fact `i` for `query`. Stopwords in the query never vote: in BM25 a rare
        short word ("do", "its") would otherwise outrank the words a question is about."""
        terms = {term for term in _tokens(query) if term not in _STOPWORDS}
        doc = self.docs[i]
        total = 0.0
        for term in set(doc) & terms:
            count = doc.count(term)
            idf = math.log(1 + (self.n - self.df[term] + 0.5) / (self.df[term] + 0.5))
            total += idf * count * 2.2 / (count + 1.5 * (1 - 0.75 + 0.75 * len(doc) / self.avg))
        return total

    def rank(self, query: str, k: int) -> List[int]:
        terms = {term for term in _tokens(query) if term not in _STOPWORDS}
        scored = []
        for i, doc in enumerate(self.docs):
            common = set(doc) & terms
            if not common:
                continue
            value = 0.0
            for term in common:
                count = doc.count(term)
                idf = math.log(1 + (self.n - self.df[term] + 0.5) / (self.df[term] + 0.5))
                value += idf * count * 2.2 / (count + 1.5 * (1 - 0.75 + 0.75 * len(doc) / self.avg))
            scored.append((value, i))
        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        return [i for _, i in scored[:k]]


class _NoEncoder:
    """Stand-in while semantic search is unavailable: every call yields None.

    Carries the human reason so the install report and `knowledge-index` can tell
    the user exactly why meaning-based search is not active.
    """

    def __init__(self, reason="sentence-transformers is not installed"):
        self.model = None
        self.query_prefix = ""
        self.reason = reason

    def __call__(self, texts: List[str]):
        return None


class _TransformerEncoder:
    def __init__(self, model: Any, name: str, query_prefix: str, batch_size: int = 64):
        import numpy as np
        self._np, self._model, self._batch_size = np, model, batch_size
        self.model, self.query_prefix = name, query_prefix

    def __call__(self, texts: List[str]):
        vectors = self._np.asarray(
            self._model.encode(list(texts), normalize_embeddings=True, batch_size=self._batch_size),
            dtype="float32")
        if vectors.ndim != 2 or len(vectors) != len(texts):
            return None
        return vectors


_ENCODER: Optional[Callable[[List[str]], Any]] = None


def _load_encoder():
    """Cached texts -> row-normalised matrix callable, or a stand-in that says why not.

    Detection happens here, at runtime, so semantic search turns on automatically
    when the optional dependency is already present, and stays keyword-only (with a
    clear reason) when it is not. No configuration is required either way.
    """
    global _ENCODER
    if _ENCODER is None:
        try:
            import sentence_transformers  # noqa: F401  - present and importable?
        except Exception:  # noqa: BLE001
            _ENCODER = _NoEncoder("sentence-transformers is not installed; "
                                  "install 'bigbrain-memory[semantic]' (CPU-only, ~300 MB) for meaning-based search")
        else:
            try:
                from sentence_transformers import SentenceTransformer
                name = os.environ.get("BIGBRAIN_EMBED_MODEL", DEFAULT_EMBED_MODEL)
                # BGE v1.5 "en" models are trained with this prefix on retrieval queries.
                prefix = ("Represent this sentence for searching relevant passages: "
                          if "bge" in name.lower() and "v1.5" in name.lower() and "m3" not in name.lower() else "")
                _ENCODER = _TransformerEncoder(SentenceTransformer(name), name, prefix)
            except Exception:  # noqa: BLE001 - e.g. the model is not downloaded yet and there is no network
                _ENCODER = _NoEncoder("sentence-transformers is installed, but the embedding model "
                                      "could not be loaded (it downloads on first use and needs network)")
    return _ENCODER


def _fuse(lexical: List[int], dense: List[int], k: int = 60) -> List[int]:
    """Reciprocal-rank fusion: each list votes 1/(k + rank) per item."""
    score: Dict[int, float] = {}
    for ranking in (lexical, dense):
        for rank, i in enumerate(ranking):
            score[i] = score.get(i, 0.0) + 1.0 / (k + rank + 1)
    return [i for i, _ in sorted(score.items(), key=lambda pair: (-pair[1], pair[0]))]


# --------------------------------------------------------------------------
# cache
# --------------------------------------------------------------------------
def _cache(root: Path) -> Path:
    cache = root / ".bigbrain" / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    ignore = cache / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    return cache


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_facts(path: Path) -> List[Dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    facts = []
    for line in lines:
        if line.strip():
            try:
                facts.append(json.loads(line))
            except ValueError:
                return []          # a torn or hand-edited cache simply gets rebuilt
    return facts


def _text_key(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _read_store(path: Path) -> Dict[str, Any]:
    """Saved embeddings: {model, keys (text hashes), vecs}."""
    empty = {"model": None, "keys": [], "vecs": None}
    if not path.is_file():
        return empty
    try:
        import numpy as np
        with np.load(str(path), allow_pickle=False) as data:
            keys = [str(key) for key in data["keys"].tolist()]
            vectors = data["vecs"]
            model = str(data["model"])
        if vectors.ndim != 2 or len(keys) != len(vectors):
            return empty
        return {"model": model, "keys": keys, "vecs": vectors}
    except Exception:  # noqa: BLE001 - unreadable derived data is rebuilt, never fatal
        return empty


def _write_store(path: Path, keys: List[str], vectors: Any, model: str) -> None:
    import numpy as np
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp.npz")
    np.savez(str(tmp), keys=np.array(keys), vecs=np.asarray(vectors, dtype="float32"),
             model=np.array(model))
    os.replace(str(tmp), str(path))


class _Index:
    """Facts plus everything search needs, cached per project for the life of the process."""

    def __init__(self, cache: Path, facts_hash: str):
        self.facts_hash = facts_hash
        atomic = _read_facts(cache / FACTS_FILE)
        self.count = len(atomic)                  # facts as stored on disk
        self.facts = _units(atomic) if atomic else []
        self.keys = [_text_key(fact.get("text", "")) for fact in self.facts]
        self.bm = BM25([fact.get("text", "") + " " + fact.get("src", "") for fact in self.facts])
        self.positions: Dict[str, int] = {}
        for i, key in enumerate(self.keys):
            self.positions.setdefault(key, i)
        self.emb = None
        self._dense_for = None

    def dense(self, cache: Path, model: Optional[str]):
        """Row-aligned embedding matrix (rows without a stored vector stay zero), or None."""
        if self._dense_for != (model, len(self.facts)):
            store = _read_store(cache / EMB_FILE)
            emb = None
            if model and store["model"] == model and store["vecs"] is not None and len(store["keys"]):
                emb = store["vecs"].__class__((len(self.facts), store["vecs"].shape[1]))
                emb[:] = 0
                for key, row in zip(store["keys"], store["vecs"]):
                    position = self.positions.get(key)
                    if position is not None:
                        emb[position] = row
            self.emb, self._dense_for = emb, (model, len(self.facts))
        return self.emb

    def similarities(self, query: str):
        """Cosine similarity of `query` to every unit (0 where a unit has no vector), or None."""
        if self.emb is None or not len(self.facts):
            return None
        encoder = _load_encoder()
        vector = encoder([encoder.query_prefix + query])
        if vector is None:
            return None
        return self.emb @ vector[0]

    @staticmethod
    def most_similar(similarities: Any, pool: int) -> List[int]:
        order = list((-similarities).argsort())[:pool]
        return [int(i) for i in order if float(similarities[int(i)]) > 0]


_INDEX_CACHE: Dict[str, _Index] = {}


def _index_for(root: Path, cache: Path, facts_hash: Optional[str]) -> _Index:
    """The in-memory index for this project, rebuilt if the facts file changed underneath us."""
    key = str(root)
    index = _INDEX_CACHE.get(key)
    if index is None or index.facts_hash != facts_hash:
        try:
            facts_hash = hashlib.md5((cache / FACTS_FILE).read_bytes()).hexdigest()
        except OSError:
            facts_hash = ""
        index = _INDEX_CACHE[key] = _Index(cache, facts_hash)
    return index


def _forget(root: Path) -> None:
    _INDEX_CACHE.pop(str(root), None)


def _facts_hash(path: Path) -> str:
    try:
        return hashlib.md5(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _sync_embeddings(cache: Path, index: _Index, meta: Dict[str, Any], wanted: bool,
                   tell: Callable[[str], None] = lambda message: None) -> Dict[str, Any]:
    """Make saved embeddings match the current facts, embedding only texts not seen before."""
    report: Dict[str, Any] = {"semantic": False, "embedded": 0, "embed_model": None}
    if not wanted or not index.facts:
        return report
    encoder = _load_encoder()
    if encoder.model is None:
        return dict(report, semantic_reason=getattr(encoder, "reason", "semantic search unavailable"))
    if meta.get("emb_for") == meta["facts"] and meta.get("embed_model") in (None, encoder.model):
        return dict(report, semantic=meta.get("embedded", 0) > 0, embedded=meta.get("embedded", 0),
                    embed_model=encoder.model)
    store = _read_store(cache / EMB_FILE)
    if store["model"] != encoder.model:
        store = {"model": encoder.model, "keys": [], "vecs": None}
    have = set(store["keys"])
    keep = [i for i, key in enumerate(store["keys"]) if key in index.positions]
    keys = [store["keys"][i] for i in keep]
    vectors = [store["vecs"][i] for i in keep]
    missing, seen = [], set()
    for fact, key in zip(index.facts, index.keys):
        if fact["text"] and key not in have and key not in seen:
            seen.add(key)
            missing.append(fact["text"])
    if missing:
        tell(f"Embedding {len(missing)} new fact(s) with {encoder.model}...")
        fresh = encoder(missing)
        if fresh is None:
            return dict(report, semantic_reason="embedding failed")
        for text, row in zip(missing, fresh):
            keys.append(_text_key(text))
            vectors.append(row)
    embedded = len(keys)
    try:
        _write_store(cache / EMB_FILE, keys, vectors, encoder.model)
    except Exception:  # noqa: BLE001 - unwritable cache: search stays lexical
        return dict(report, semantic_reason="embedding cache is not writable")
    meta.update(emb_for=meta["facts"], embedded=embedded, embed_model=encoder.model)
    try:
        core._atomic_write(cache / META_FILE, json.dumps(meta, indent=2, sort_keys=True) + "\n")
    except OSError:
        pass
    return dict(report, semantic=embedded > 0, embedded=embedded, embed_model=encoder.model)


# --------------------------------------------------------------------------
# public: index / search / ask
# --------------------------------------------------------------------------
def _packages(inputs: Dict[str, str]) -> List[str]:
    """Top-level Python package names of the project, taken from its ``__init__.py`` files."""
    names = set()
    for rel in inputs:
        if rel.lower().endswith("/__init__.py") or rel.lower() == "__init__.py":
            parts = [part for part in rel[:-len("__init__.py")].strip("/").split("/") if part]
            for part in parts:
                if part.lower() not in _PACKAGE_CONTAINERS:
                    if len(part) >= 3:
                        names.add(part.lower())
                    break
    return sorted(names)


def _derive(cache: Path, inputs: Dict[str, str], imports: List[Dict[str, Any]], stamp: str) -> Dict[str, Any]:
    """Write facts + metadata for the given inputs and return the metadata."""
    facts = _extract(inputs, imports)
    body = "".join(json.dumps(fact, sort_keys=True, ensure_ascii=False) + "\n" for fact in facts)
    core._atomic_write(cache / FACTS_FILE, body)
    meta = {"version": CACHE_VERSION, "inputs": stamp, "facts": _text_key(body), "count": len(facts),
            "by_kind": _count_kinds(facts), "packages": _packages(inputs), "updated": core._now()}
    core._atomic_write(cache / META_FILE, json.dumps(meta, indent=2, sort_keys=True) + "\n")
    return meta


def index(root: Optional[Path] = None, rebuild: bool = False, semantic: Optional[bool] = None,
          progress: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Make the knowledge cache match the working tree, and report what it holds.

    Every search calls this, so it only rebuilds when an input file changed. Facts
    are written atomically under a lock, and embeddings are extended
    incrementally: only fact lines not embedded before are sent to the model.
    `rebuild` discards the cache first; `semantic=False` leaves embeddings alone.
    """
    root = Path(root).resolve() if root is not None else Path.cwd().resolve()
    if type(rebuild) is not bool:
        raise KnowledgeError("rebuild must be a boolean.")
    if semantic is not None and type(semantic) is not bool:
        raise KnowledgeError("semantic must be true or false.")
    cfg = settings(root)
    cache = _cache(root)
    tell = progress or (lambda message: None)
    lock = replace(core.paths(root), lock_file=cache / "knowledge.lock")
    with core.file_lock(lock, timeout=120, stale_after=3600):
        if rebuild:
            with contextlib.suppress(OSError):
                (cache / FACTS_FILE).unlink()
            _forget(root)
        inputs = _inputs(root, cfg)
        imports = _imports(root)
        stamp = _fingerprint(inputs, imports, cfg)
        meta = _read_json(cache / META_FILE)
        fresh = (bool(meta) and meta.get("version") == CACHE_VERSION and meta.get("inputs") == stamp
                 and meta.get("facts") == _facts_hash(cache / FACTS_FILE) and bool(meta.get("facts")))
        if not fresh:
            tell(f"Deriving knowledge facts from {len(inputs)} file(s)...")
            meta = _derive(cache, inputs, imports, stamp)
        current = _index_for(root, cache, meta.get("facts"))
        if current.count != meta.get("count"):
            # Torn or hand-edited cache, or another writer mid-update: derive again.
            meta = _derive(cache, inputs, imports, stamp)
            current = _index_for(root, cache, meta.get("facts"))
        if rebuild and (cache / EMB_FILE).exists():
            with contextlib.suppress(OSError):
                (cache / EMB_FILE).unlink()
        report = {"facts": meta["count"], "units": len(current.facts), "by_kind": meta["by_kind"],
                  "files": len(inputs), "status": "fresh" if fresh else "rebuilt",
                  "updated": meta.get("updated"), "facts_hash": meta["facts"]}
        wanted = cfg["semantic"] if semantic is None else semantic
        if os.environ.get("BIGBRAIN_SEMANTIC") == "0":
            wanted = False                      # escape hatch: force keyword-only, e.g. offline/CI
        report.update(_sync_embeddings(cache, current, meta, wanted, tell))
        return report


def _count_kinds(facts: List[Dict[str, Any]]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for fact in facts:
        counts[fact["kind"]] = counts.get(fact["kind"], 0) + 1
    return dict(sorted(counts.items()))


def _check_query(query: Any) -> str:
    if not isinstance(query, str) or not query.strip() or len(query) > 2000:
        raise KnowledgeError("query must contain 1 to 2000 characters.")
    return query.strip()


def _check_top_n(top_n: Any, maximum: int = 50) -> int:
    if type(top_n) is not int or not 1 <= top_n <= maximum:
        raise KnowledgeError(f"top_n must be an integer between 1 and {maximum}.")
    return top_n


def search(root: Optional[Path] = None, query: str = "", top_n: int = 8,
           semantic: Optional[bool] = None,
           progress: Optional[Callable[[str], None]] = None) -> List[Dict[str, Any]]:
    """Facts that answer `query`, best first.

    Keyword ranking always. With `semantic` not False and embeddings available,
    the embedding model's ranking is fused in, which is what lets a question
    phrased in different words than the docs still find its fact.
    """
    root = Path(root).resolve() if root is not None else Path.cwd().resolve()
    query = _check_query(query)
    top_n = _check_top_n(top_n)
    if semantic is not None and type(semantic) is not bool:
        raise KnowledgeError("semantic must be true or false.")
    report = index(root, semantic=False if semantic is False else None, progress=progress)
    cache = _cache(root)
    index_ = _index_for(root, cache, report.get("facts_hash"))
    if not index_.facts:
        return []
    pool = max(FUSION_POOL, top_n * 4)
    ranked = index_.bm.rank(query, pool)
    similarities = None
    if semantic is not False and report.get("semantic"):
        if index_.dense(cache, report.get("embed_model")) is not None:
            similarities = index_.similarities(query)
            if similarities is not None:
                ranked = _fuse(ranked, index_.most_similar(similarities, pool))
    hits = []
    for i in ranked[:top_n]:
        hit = dict(index_.facts[i])
        if similarities is not None:
            hit["similarity"] = round(float(similarities[i]), 3)
        hits.append(hit)
    return hits


def identifiers(root: Optional[Path] = None, refresh: bool = True) -> List[str]:
    """The project's own names: its folder, its Python package, and the module, class
    and function names distinctive enough to mark a request as being about it. This is
    a model-free way to tell whether a request concerns this project at all."""
    root = Path(root).resolve() if root is not None else Path.cwd().resolve()
    if refresh:
        index(root, semantic=False)
    cache = _cache(root)
    meta = _read_json(cache / META_FILE)
    names = set(meta.get("packages") or [])
    if root.name:
        names.add(root.name.lower())
    for fact in _index_for(root, cache, meta.get("facts")).facts:
        if fact.get("source") == "code":
            for part in fact.get("fq", "").split("."):
                if _is_identifier(part):
                    names.add(part.lower())
    return sorted(names)


def identifier_hits(root: Optional[Path], text: str, refresh: bool = True) -> set:
    """Project identifiers that `text` mentions."""
    words = {word.lower() for word in _WORD.findall(text)}
    return words.intersection(identifiers(root, refresh=refresh))


def in_domain(root: Optional[Path], question: str, hits: Optional[List[Dict[str, Any]]] = None) -> bool:
    """True when `question` names something that belongs to this project.

    This is deliberately a narrow test: it answers "does this request mention the
    project or one of its own names?", which is cheap and almost never wrong when
    it says yes. It is not a general relevance classifier -- measured on real
    requests, a word-overlap test let over 90% of unrelated coding problems
    through, so none is attempted here.
    """
    return bool(identifier_hits(root, question, refresh=hits is None))


def gate_threshold(root: Path, embed_model: Optional[str]) -> Optional[float]:
    """Similarity a question must reach to be answered when it names no identifier.

    None when the semantic gate does not apply (no embeddings, an uncalibrated
    embedding model, or `gate_similarity: null` in config.yml).
    """
    gate = settings(root)["gate_similarity"]
    if gate is None:
        return None
    if gate != "auto":
        return gate
    calibrated = bool(embed_model) and _CALIBRATED_MODEL in embed_model
    return DEFAULT_GATE_SIMILARITY if calibrated and embed_model == _load_encoder().model else None


def _related(question: str, facts: List[Dict[str, Any]]) -> bool:
    """Does the best fact match at least two different meaningful words of the question?
    A weak, permissive stand-in used only when there are no embeddings to compare with."""
    wanted = _content(question)
    best = max((len(wanted & _content(fact.get("text", ""))) for fact in facts), default=0)
    return best >= 2


NOT_ABOUT_PROJECT = ("That question names nothing from this project and is not close to any of its facts, "
                     "so no facts were used and no answer was attempted. Name a function, class or "
                     "setting from the project, or call again with gate=false to answer anyway.")
NO_MATERIAL = "No project fact or memory matched that question."

_PROMPT = """Answer the question using only the reference material below. Be short and exact: quote names, defaults and values exactly as written. If the material does not contain the answer, reply with exactly: Not found in project memory or facts.

{material}
Question: {question}
Answer:"""


def _memory_context(root: Path, query: str, limit: int = 3, max_chars: int = 1200) -> List[Dict[str, str]]:
    """The most relevant window of the memory files that match `query`."""
    wanted = _content(query)
    if not wanted:
        return []
    context = []
    for hit in core.search(root, query, top_n=limit):
        try:
            _, body = core.parse_frontmatter(core.read_memory(root, hit["file_id"]))
        except (FileNotFoundError, OSError):
            continue
        lines = body.splitlines()
        if not lines:
            continue
        overlap = [len(wanted & _content(line)) for line in lines]
        best = max(range(len(lines)), key=lambda i: (overlap[i], -i))
        excerpt = "\n".join(lines[max(0, best - 3):best + 9]).strip()[:max_chars]
        if excerpt:
            context.append({"file_id": hit["file_id"], "path": hit["path"], "excerpt": excerpt})
    return context


def ask(root: Optional[Path] = None, question: str = "", top_n: int = 6, timeout: int = 120,
        gate: bool = True, progress: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Answer `question` from the project's facts and memory, through the configured LLM CLI.

    The retrieved material is put in the prompt and returned alongside the answer
    (`facts`, `memory`), so a caller can see what the answer rests on. No model is
    called when there is nothing to ground an answer in, which is reported as
    `status`: "answered", "not_about_project" (with `gate`) or "no_material".
    """
    from . import llm

    root = Path(root).resolve() if root is not None else Path.cwd().resolve()
    question = _check_query(question)
    top_n = _check_top_n(top_n, 20)
    if type(gate) is not bool:
        raise KnowledgeError("gate must be a boolean.")
    facts = search(root, question, top_n=top_n, progress=progress)
    memory = _memory_context(root, question)
    named = sorted(identifier_hits(root, question, refresh=False))
    similarity = max((fact.get("similarity", 0.0) for fact in facts), default=0.0)
    semantic = bool(facts) and "similarity" in facts[0]
    result: Dict[str, Any] = {"answer": None, "status": "answered", "facts": facts, "memory": memory,
                              "sources": [{"file": f.get("file", ""), "line": f.get("line", 0),
                                           "kind": f["kind"]} for f in facts],
                              "identifiers": named, "similarity": round(similarity, 3) if semantic else None,
                              "about_project": True}
    if not facts and not memory:
        return dict(result, status="no_material", about_project=False)
    # The gate exists to keep `ask` from dressing an unrelated question in project
    # facts. It passes a question that names something of the project, or that comes
    # close to one of its facts; measured on real requests, that lets ~99% of project
    # questions through while turning away most unrelated coding problems.
    if gate and not named:
        threshold = gate_threshold(root, _read_json(_cache(root) / META_FILE).get("embed_model")) if semantic else None
        related = similarity >= threshold if threshold is not None else _related(question, facts)
        if not related:
            return dict(result, status="not_about_project", about_project=False)
    blocks = []
    if facts:
        blocks.append("Reference facts:\n" + "\n".join("- " + f["text"] for f in facts))
    if memory:
        blocks.append("Project memory:\n" + "\n".join(f"[{m['file_id']}] {m['excerpt']}" for m in memory))
    prompt = _PROMPT.format(material="\n\n".join(blocks), question=question)
    try:
        result["answer"] = llm.run_llm(root, prompt, timeout=timeout)
    except llm.LLMError as exc:
        raise KnowledgeError(str(exc)) from exc
    return result


# --------------------------------------------------------------------------
# imported passages ("existing RAG" corpora, notes, anything textual)
# --------------------------------------------------------------------------
def add_imports(root: Optional[Path], source_file: str, field: str = "text",
                name: Optional[str] = None) -> Dict[str, Any]:
    """Import a file of passages so they become searchable facts.

    `.jsonl`/`.json`: one JSON object per line (or a JSON list); `field` names the
    text property (tried in order: the given field, text, content, chunk,
    page_content, body). `.md`: split like documentation. Anything else: one
    passage per blank-line-separated paragraph. The passages are stored as
    `.bigbrain/knowledge/<name>.jsonl`, which is yours: commit it or delete it.
    """
    root = Path(root).resolve() if root is not None else Path.cwd().resolve()
    path = Path(source_file)
    if not path.is_file():
        raise KnowledgeError(f"Import file not found: {source_file}")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise KnowledgeError(f"Import file could not be read as text: {source_file}") from exc
    suffix = path.suffix.lower()
    rows: List[Dict[str, Any]]
    if suffix in (".jsonl", ".json"):
        try:
            whole = json.loads(text)
        except ValueError:
            whole = None
        if isinstance(whole, list):                       # one JSON array of objects
            rows = whole
        else:                                             # JSON Lines: one object per line
            rows = []
            for number, line in enumerate(text.splitlines(), start=1):
                if not line.strip():
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    raise KnowledgeError(f"{path.name} line {number} is not valid JSON; "
                                         "nothing was imported.") from None
        if not all(isinstance(row, dict) for row in rows):
            raise KnowledgeError("Expected JSON Lines objects or a JSON list of objects.")
    else:
        paragraphs = (doc_passages(text) if suffix in (".md", ".markdown")
                      else [_one_line(p, MAX_PASSAGE_CHARS) for p in re.split(r"\n\s*\n", text)])
        rows = [{"text": paragraph} for paragraph in paragraphs]
    passages = []
    for row in rows:
        value = None
        for key in [field, "text", "content", "chunk", "page_content", "body"]:
            if isinstance(row.get(key), str) and row[key].strip():
                value = _one_line(row[key], MAX_PASSAGE_CHARS)
                break
        if value and len(value) >= 20:
            passages.append({"text": value, "source": path.name})
    if not passages:
        raise KnowledgeError("No passages of at least 20 characters found in that file.")
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", (name or path.stem).strip()) or "imported"
    target = root / ".bigbrain" / IMPORT_DIR / f"{stem}.jsonl"
    target.parent.mkdir(parents=True, exist_ok=True)
    core._atomic_write(target, "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in passages))
    _forget(root)
    return {"file": _relative(target, root), "passages": len(passages),
            "skipped": len(rows) - len(passages)}
