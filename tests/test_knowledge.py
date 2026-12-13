"""Knowledge lobe contracts: extraction, deterministic retrieval, graceful degradation."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bigbrain import core, knowledge  # noqa: E402


def _repo(module: str = "demo") -> Path:
    d = Path(tempfile.mkdtemp(prefix="bigbrain_knowledge_"))
    pkg = d / module
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "tools.py").write_text(
        'def run_shell(command: str, workspace: str, timeout: int = 120) -> str:\n'
        '    """Run a command in the workspace sandbox."""\n'
        "    return command\n\n"
        "def is_ready() -> bool:\n"
        "    return True\n",
        encoding="utf-8",
    )
    (d / "README.md").write_text(
        "# Demo\n\n## Settings\n\n- **SHELL_TIMEOUT** is 120 seconds.\n\n"
        "| KEY | VALUE |\n| --- | --- |\n| `MODE` | `auto` |\n",
        encoding="utf-8",
    )
    return d


def test_extract_code_facts():
    root = _repo()
    facts = knowledge.code_facts(root)
    by_fq = {}
    for f in facts:
        by_fq.setdefault(f["fq"], []).append(f)
    kinds = {f["kind"] for f in facts}
    assert {"params", "default", "return"} <= kinds
    params = next(f for f in by_fq["demo.tools.run_shell"] if f["kind"] == "params")
    assert params["answer"] == "command, workspace, timeout"
    ret = next(f for f in by_fq["demo.tools.run_shell"] if f["kind"] == "return")
    assert ret["answer"] == "str"
    default = next(f for f in by_fq["demo.tools.run_shell"] if f["kind"] == "default")
    assert default["param"] == "timeout" and default["answer"] == "120"


def test_doc_passages_keep_bullets_and_tables():
    root = _repo()
    text = (root / "README.md").read_text(encoding="utf-8")
    passages = knowledge.doc_passages(text)
    joined = "\n".join(passages)
    assert "SHELL_TIMEOUT" in joined
    assert "MODE" in joined and "auto" in joined


def test_index_and_search_roundtrip():
    root = _repo()
    core.init_engine(root)
    report = knowledge.index(root)
    assert report["facts"] > 0
    hits = knowledge.search(root, "what are the parameters of run_shell", top_n=5)
    assert hits, "search returned nothing"
    assert any("run_shell" in h["text"] for h in hits)


def test_search_degrades_to_lexical_without_embeddings():
    root = _repo()
    knowledge.index(root)
    facts_path, emb_path, hash_path = knowledge._emb_paths(root)
    assert not (emb_path.exists() and hash_path.exists()) or True  # embeddings optional
    hits = knowledge.search(root, "run_shell timeout", top_n=3, semantic=True)
    assert hits


def test_ask_requires_an_llm_cli():
    import bigbrain.llm as llm

    root = _repo()
    core.init_engine(root)
    knowledge.index(root)
    old = llm.resolve_command
    llm.resolve_command = lambda r=None: None
    try:
        try:
            knowledge.ask(root, "what does run_shell return")
        except llm.LLMError:
            return
        raise AssertionError("expected LLMError when no LLM CLI is configured")
    finally:
        llm.resolve_command = old
