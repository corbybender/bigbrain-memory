"""Knowledge lobe contracts: extraction, retrieval, cache refresh, imports, gate, ask,
CLI and MCP. Runs with no Git, no optional dependencies and no model: semantic search is
exercised through a deterministic fake embedder (needs only numpy)."""
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from bigbrain import cli, core, install, knowledge  # noqa: E402

try:
    import numpy as np
except ImportError:  # pragma: no cover - depends on the environment
    np = None

STUB_LLM = (
    "import sys\n"
    "open(sys.argv[1], 'w', encoding='utf-8').write(sys.stdin.read())\n"
    "print('STUB ANSWER')\n"
)

TOOLS = '''"""Tools for the demo project."""

def run_shell(command: str, workspace: str, timeout: int = 120) -> str:
    """Run a command in the workspace sandbox.

    Args:
        command: the command line to run.
    """
    return command


async def fetch(url: str, *, retries: int = 3, verbose: bool = False) -> bytes:
    return b""


def make_widget(color: str) -> str:
    return color


class Client:
    """A client that talks to the server."""

    def connect(self, host: str, port: int = 8080) -> bool:
        """Connect to ``host``."""
        return True

    def _secret(self):
        return 1


def _private(value):
    return value
'''

README = """# Demo

[Home](#home) [Settings](#settings)

<p align="center"><img src="logo.png" alt="Demo"></p>

## Settings

- **SHELL_TIMEOUT** is 120 seconds.
- **MODE** is `auto`
  unless overridden.

| Key | Value | Meaning |
| --- | --- | --- |
| `SHELL_TIMEOUT` | `120` | Max seconds for one shell command |
| `MODE` | `auto` | Safety policy |

## Notes

`bigbrain grep <term>` finds one line. This second sentence is here so the paragraph is
long enough to be kept, and it mentions `pineapples` for the keyword tests.
"""


class FakeEncoder:
    """Deterministic stand-in for the embedding model.

    Embeddings are indicator vectors over a large md5-hashed word space (so two texts are
    similar exactly when they share words -- no hash collisions to make unrelated text
    look related), plus one dimension shared by "widget" and "gadget" as a stand-in for
    synonymy. Every call is recorded.
    """
    DIM = 1025

    def __init__(self, model="fake-bge-small-en-v1.5"):
        self.model, self.query_prefix, self.calls = model, "", []

    def __call__(self, texts):
        self.calls.append(list(texts))
        rows = []
        for text in texts:
            words = set(knowledge._tokens(text)) - knowledge._STOPWORDS
            vector = np.zeros(self.DIM, dtype="float32")
            for word in words:
                vector[int(hashlib.md5(word.encode("utf-8")).hexdigest(), 16) % 1024] = 1.0
            if words & {"widget", "gadget"}:
                vector[1024] = 12.0
            norm = float(np.linalg.norm(vector))
            rows.append(vector / norm if norm else vector)
        return np.array(rows, dtype="float32")


class KnowledgeCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="bbknowledge_")   # no spaces: it goes into llm_command
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.put("app/__init__.py", "")
        self.put("app/tools.py", TOOLS)
        self.put("README.md", README)
        self.put("tests/test_app.py", "def test_thing(alpha):\n    return alpha\n")
        self.put("vendor/vendored.py", "def vendored(x):\n    return x\n")
        self.put("env/pyvenv.cfg", "home = /usr\n")
        self.put("env/lib/python3.9/site-packages/pkg/mod.py", "def installed(x):\n    return x\n")
        self.saved = (knowledge.BULLETS_AS_PASSAGES, knowledge.INCLUDE_DOCSTRINGS,
                      knowledge.GROUP_BY_FUNCTION, knowledge.FUSION_POOL, knowledge._ENCODER)
        knowledge._INDEX_CACHE.clear()
        # Tests never touch a real embedding model, whatever is installed: keyword-only
        # unless a test installs the fake embedder.
        knowledge._ENCODER = knowledge._NoEncoder()

    def tearDown(self):
        (knowledge.BULLETS_AS_PASSAGES, knowledge.INCLUDE_DOCSTRINGS, knowledge.GROUP_BY_FUNCTION,
         knowledge.FUSION_POOL, knowledge._ENCODER) = self.saved
        knowledge._INDEX_CACHE.clear()

    def put(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def index(self, **options):
        return knowledge.index(self.root, **options)

    def texts(self, query, **options):
        return [hit["text"] for hit in knowledge.search(self.root, query, **options)]

    def facts(self):
        """Atomic facts as stored on disk (not retrieval units)."""
        self.index()
        cache = knowledge._cache(self.root)
        return knowledge._read_facts(cache / knowledge.FACTS_FILE)

    def configure_llm(self, exit_code=0):
        """A local \"model\" that records its prompt; needs no API and no network."""
        stub = self.put(".bigbrain/stub_llm.py", STUB_LLM if not exit_code else
                        "import sys\nsys.stdin.read()\nsys.exit(%d)\n" % exit_code)
        received = self.root / ".bigbrain" / "received_prompt.txt"
        self.put(".bigbrain/config.yml", 'llm_command: "%s %s %s"\n'
                 % (Path(sys.executable).as_posix(), stub.as_posix(), received.as_posix()))
        return received


class ExtractionTests(KnowledgeCase):
    def test_facts_are_atomic_signature_and_docstring_facts(self):
        stored = self.facts()
        self.assertEqual(sorted({fact["kind"] for fact in stored}),
                         ["default", "doc", "params", "passage", "return"])
        by_key = {(fact["fq"], fact["kind"], fact.get("param")): fact for fact in stored}
        self.assertEqual(by_key[("app.tools.run_shell", "params", None)]["answer"], "command, workspace, timeout")
        self.assertEqual(by_key[("app.tools.run_shell", "default", "timeout")]["answer"], "120")
        self.assertEqual(by_key[("app.tools.run_shell", "return", None)]["answer"], "str")
        self.assertEqual(by_key[("app.tools.Client.connect", "params", None)]["answer"], "host, port")   # no `self`
        self.assertEqual(by_key[("app.tools.fetch", "default", "verbose")]["answer"], "False")           # keyword-only
        # the first sentence of a docstring, joined across its line wrap
        self.assertEqual(by_key[("app.tools.run_shell", "doc", None)]["answer"],
                         "Run a command in the workspace sandbox.")

    def test_function_cards_carry_signature_defaults_and_description(self):
        self.index()
        cards = {fact["fq"]: fact["text"] for fact in knowledge.search(self.root, "run_shell", top_n=20)
                 + knowledge.search(self.root, "fetch connect client", top_n=20) if fact["kind"] == "function"}
        self.assertEqual(
            cards["app.tools.run_shell"],
            "`app.tools.run_shell`: Run a command in the workspace sandbox. "
            "Parameters: command, workspace, timeout=120. Returns str.")
        self.assertEqual(cards["app.tools.fetch"], "`app.tools.fetch` Parameters: url, retries=3, verbose=False. Returns bytes.")
        self.assertEqual(cards["app.tools.Client.connect"],
                         "`app.tools.Client.connect`: Connect to ``host``. Parameters: host, port=8080. Returns bool.")
        self.assertIn("`app.tools.Client`: A client that talks to the server.",
                      [fact["text"] for fact in knowledge.search(self.root, "Client", top_n=20)])

    def test_private_test_vendored_and_virtualenv_code_never_become_facts(self):
        names = " ".join(fact["fq"] for fact in self.facts())
        for absent in ("_private", "_secret", "test_thing", "vendored", "installed"):
            self.assertNotIn(absent, names)
        files = {fact["file"] for fact in self.facts()}
        self.assertEqual(files, {"app/tools.py", "README.md"})   # __init__.py is empty

    def test_source_exclusions_apply_to_knowledge(self):
        self.put("generated/x.py", "def generated(x):\n    return x\n")
        self.put(".bigbrain/config.yml", "source:\n  exclude: [generated]\n")
        self.assertNotIn("generated", " ".join(fact["fq"] for fact in self.facts()))

    def test_doc_passages_are_bullets_and_table_rows_with_their_heading(self):
        passages = knowledge.doc_passages(README)
        self.assertIn("Settings: **SHELL_TIMEOUT** is 120 seconds.", passages)
        self.assertIn("Settings: **MODE** is `auto` unless overridden.", passages)      # wrapped line stays attached
        self.assertIn("Settings: `SHELL_TIMEOUT` | `120` | Max seconds for one shell command", passages)
        self.assertIn("Settings: `MODE` | `auto` | Safety policy", passages)
        notes = [p for p in passages if p.startswith("Notes:")]
        self.assertEqual(len(notes), 1)
        self.assertIn("`bigbrain grep <term>`", notes[0])                           # placeholder is not eaten as HTML
        self.assertIn("pineapples", notes[0])
        self.assertFalse(any("Home" in p or "logo.png" in p for p in passages))      # table of contents, badges

    def test_long_prose_splits_at_sentence_ends(self):
        prose = "First sentence about alpha here. Second sentence about beta follows now. " * 12
        passages = knowledge.doc_passages("## Story\n\n" + prose, limit=160)
        self.assertGreater(len(passages), 1)
        for passage in passages:
            self.assertTrue(passage.endswith("."), passage)

    def test_globs_span_zero_or_more_directories(self):
        match = lambda pattern, path: bool(knowledge._glob_regex(pattern).match(path))  # noqa: E731
        self.assertTrue(match("docs/**/*.md", "docs/a.md"))
        self.assertTrue(match("docs/**/*.md", "docs/x/y/z.md"))
        self.assertFalse(match("docs/**/*.md", "doc/a.md"))
        self.assertFalse(match("*.md", "docs/a.md"))


class IndexAndSearchTests(KnowledgeCase):
    def test_index_writes_only_to_the_disposable_cache(self):
        report = self.index()
        self.assertEqual(report["status"], "rebuilt")
        self.assertGreater(report["facts"], report["units"])            # several facts per function card
        cache = self.root / ".bigbrain" / "cache"
        self.assertEqual((cache / ".gitignore").read_text(encoding="utf-8"), "*\n")
        self.assertFalse((self.root / ".bigbrain" / "memory").exists())
        self.assertFalse((cache / "knowledge.lock").exists())
        self.assertEqual(self.index()["status"], "fresh")

    def test_keyword_search_finds_the_function_and_the_setting(self):
        self.index()
        self.assertTrue(self.texts("parameters of run_shell", top_n=1)[0].startswith("`app.tools.run_shell`"))
        self.assertTrue(self.texts("run a command in the sandbox", top_n=1)[0].startswith("`app.tools.run_shell`"))
        self.assertTrue(any("SHELL_TIMEOUT` | `120`" in text for text in self.texts("max seconds for one shell command")))
        self.assertTrue(any("pineapples" in text for text in self.texts("pineapples", top_n=1)))

    def test_a_stopword_in_the_question_does_not_decide_the_ranking(self):
        self.put("app/other.py", 'def export(data):\n    """Do not delete the exported data."""\n    return data\n')
        self.index(rebuild=True)
        self.assertTrue(self.texts("how do I export data", top_n=1)[0].startswith("`app.other.export`"))

    def test_facts_follow_code_changes_without_a_manual_step(self):
        self.index()
        self.assertNotIn("timeout=30", self.texts("parameters of run_shell", top_n=1)[0])
        self.put("app/tools.py", TOOLS.replace("timeout: int = 120", "timeout: int = 30"))
        self.assertEqual(self.index()["status"], "rebuilt")                     # picked up by the next call
        self.assertIn("timeout=30", self.texts("parameters of run_shell", top_n=1)[0])
        self.put("README.md", README.replace("`120`", "`45`"))
        self.assertTrue(any("`SHELL_TIMEOUT` | `45`" in text for text in self.texts("max seconds for one shell command")))
        self.assertEqual(self.index()["status"], "fresh")

    def test_without_the_semantic_extra_search_is_keyword_only(self):
        knowledge._ENCODER = knowledge._NoEncoder()
        report = self.index(semantic=True)
        self.assertFalse(report["semantic"])
        self.assertIn("not installed", report["semantic_reason"])
        self.assertNotIn("similarity", knowledge.search(self.root, "run_shell", top_n=1)[0])

    def test_rebuild_and_damaged_cache(self):
        self.index()
        self.assertEqual(self.index(rebuild=True)["status"], "rebuilt")
        (self.root / ".bigbrain" / "cache" / knowledge.FACTS_FILE).write_text("{not json\n", encoding="utf-8")
        knowledge._INDEX_CACHE.clear()
        report = self.index()
        self.assertEqual(report["facts"], self.index()["facts"])
        self.assertTrue(self.texts("run_shell", top_n=1))

    def test_invalid_input_is_an_error_not_a_crash(self):
        self.index()
        for query in ("", "   ", "x" * 2001, 5):
            with self.assertRaises(knowledge.KnowledgeError):
                knowledge.search(self.root, query)
        for top_n in (0, 51, "5", 2.5):
            with self.assertRaises(knowledge.KnowledgeError):
                knowledge.search(self.root, "run_shell", top_n=top_n)
        with self.assertRaises(knowledge.KnowledgeError):
            self.index(semantic="yes")
        self.put(".bigbrain/config.yml", "knowledge:\n  docs: []\n")
        with self.assertRaises(knowledge.KnowledgeError):
            self.index()

    def test_config_selects_documentation_and_skipped_directories(self):
        self.put("docs/guide.md", "# Guide\n\n- **RATE_LIMIT** is 5 requests.\n")
        self.put(".bigbrain/config.yml", "knowledge:\n  docs: [docs/**/*.md]\n  skip_dirs: [tests, test, vendor, app]\n")
        facts = self.facts()
        files = {fact["file"] for fact in facts}
        self.assertEqual(files, {"docs/guide.md"})
        self.assertTrue(any("RATE_LIMIT" in fact["text"] for fact in facts))


@unittest.skipIf(np is None, "numpy is not installed (it arrives with the semantic extra)")
class SemanticSearchTests(KnowledgeCase):
    def setUp(self):
        super().setUp()
        self.encoder = FakeEncoder()
        knowledge._ENCODER = self.encoder

    def test_meaning_finds_a_paraphrase_that_keywords_cannot(self):
        report = self.index()
        self.assertTrue(report["semantic"])
        self.assertEqual((report["embed_model"], report["embedded"]), (self.encoder.model, report["units"]))
        hits = knowledge.search(self.root, "what arguments does the gadget take", top_n=3)
        self.assertTrue(hits[0]["text"].startswith("`app.tools.make_widget`"))
        self.assertGreater(hits[0]["similarity"], 0.9)
        keywords_only = knowledge.search(self.root, "what arguments does the gadget take", top_n=3, semantic=False)
        self.assertFalse(any("make_widget" in hit["text"] for hit in keywords_only))

    def test_only_new_facts_are_embedded(self):
        before = len(self.encoder.calls)
        self.index()
        first = [len(call) for call in self.encoder.calls[before:]]
        self.index()
        self.assertEqual(len(self.encoder.calls) - before, len(first))         # unchanged: nothing embedded
        self.put("app/more.py", "def extra(scale: int = 2) -> int:\n    return scale\n")
        self.index()
        self.assertEqual([len(call) for call in self.encoder.calls[before:]], first + [1])
        self.assertIn("extra", knowledge.search(self.root, "extra", top_n=1)[0]["text"])

    def test_switching_embedding_model_re_embeds_everything(self):
        self.index()
        calls = len(self.encoder.calls)
        self.encoder.model = "other-embedding-model"
        self.index()
        self.assertEqual(len(self.encoder.calls), calls + 1)
        self.assertEqual(self.encoder.calls[-1], self.encoder.calls[0])

    def test_semantic_search_can_be_switched_off_in_config(self):
        self.put(".bigbrain/config.yml", "knowledge:\n  semantic: false\n")
        report = self.index()
        self.assertFalse(report["semantic"])
        self.assertFalse((self.root / ".bigbrain" / "cache" / knowledge.EMB_FILE).exists())


class ImportTests(KnowledgeCase):
    def test_json_lines_import_becomes_searchable(self):
        self.put("notes.jsonl", json.dumps({"content": "The migrate script must run before every deploy."}) + "\n"
                 + "\n" + json.dumps({"text": "too short"}) + "\n")
        report = knowledge.add_imports(self.root, str(self.root / "notes.jsonl"))
        self.assertEqual((report["passages"], report["skipped"]), (1, 1))
        self.assertEqual(report["file"], ".bigbrain/knowledge/notes.jsonl")
        hit = knowledge.search(self.root, "migrate deploy", top_n=1)[0]
        self.assertEqual((hit["source"], hit["line"], hit["kind"]), ("imported", 1, "passage"))
        self.index()
        self.assertEqual(self.index()["status"], "fresh")

    def test_markdown_and_text_imports_and_errors(self):
        knowledge.add_imports(self.root, str(self.put("guide.md", "# Guide\n\n- **RETRY** is 7.\n")), name="My Guide")
        self.assertTrue((self.root / ".bigbrain" / "knowledge" / "My_Guide.jsonl").is_file())
        self.put("raw.txt", "First paragraph about quotas.\n\nSecond paragraph about tokens.\n")
        self.assertEqual(knowledge.add_imports(self.root, str(self.root / "raw.txt"))["passages"], 2)
        self.assertTrue(any("quotas" in text for text in self.texts("quotas", top_n=3)))
        with self.assertRaises(knowledge.KnowledgeError):
            knowledge.add_imports(self.root, str(self.root / "missing.jsonl"))
        self.put("bad.jsonl", json.dumps({"text": "A perfectly good first passage."}) + "\n{not json\n")
        with self.assertRaisesRegex(knowledge.KnowledgeError, "bad.jsonl line 2"):
            knowledge.add_imports(self.root, str(self.root / "bad.jsonl"))
        self.assertFalse((self.root / ".bigbrain" / "knowledge" / "bad.jsonl").exists())   # nothing half-imported
        self.put("list.json", json.dumps([{"page_content": "JSON arrays import as well."}]))
        self.assertEqual(knowledge.add_imports(self.root, str(self.root / "list.json"))["passages"], 1)
        self.put("tiny.txt", "short\n")
        with self.assertRaises(knowledge.KnowledgeError):
            knowledge.add_imports(self.root, str(self.root / "tiny.txt"))


class GateTests(KnowledgeCase):
    def test_identifiers_are_the_projects_own_names(self):
        self.index()
        names = knowledge.identifiers(self.root)
        for name in ("app", "run_shell", "make_widget", "connect", "client"):
            self.assertIn(name, names)
        self.assertNotIn("tests", names)
        self.assertTrue(knowledge.in_domain(self.root, "what does run_shell return?"))
        self.assertFalse(knowledge.in_domain(self.root, "how do I reverse a list in python"))

    @unittest.skipIf(np is None, "numpy is not installed (it arrives with the semantic extra)")
    def test_similarity_gate_passes_project_questions_and_declines_unrelated_ones(self):
        knowledge._ENCODER = FakeEncoder()
        self.index()
        # "auto" resolves to the calibrated default only for the real model it was measured on
        self.assertEqual(knowledge.gate_threshold(self.root, self.encoder_model()), knowledge.DEFAULT_GATE_SIMILARITY)
        self.assertEqual(knowledge.gate_threshold(self.root, "some-other-model"), None)
        # the fake embedder's scale is arbitrary, so give it an explicit threshold
        self.put(".bigbrain/config.yml", "knowledge:\n  gate_similarity: 0.3\n")
        self.assertEqual(knowledge.gate_threshold(self.root, self.encoder_model()), 0.3)
        self.configure_llm()
        unrelated = knowledge.ask(self.root, "how do I configure a host on my network")
        self.assertEqual((unrelated["status"], unrelated["about_project"]), ("not_about_project", False))
        self.assertLess(unrelated["similarity"], 0.3)
        related = knowledge.ask(self.root, "what is the max seconds for one shell command")   # names no identifier
        self.assertEqual((related["status"], related["identifiers"]), ("answered", []))
        self.assertGreaterEqual(related["similarity"], 0.3)

    def encoder_model(self):
        return json.loads((self.root / ".bigbrain" / "cache" / knowledge.META_FILE).read_text(encoding="utf-8"))["embed_model"]

    def test_gate_threshold_follows_config_and_model(self):
        self.assertEqual(knowledge.gate_threshold(self.root, None), None)    # no embeddings: no semantic gate
        self.put(".bigbrain/config.yml", "knowledge:\n  gate_similarity: 0.9\n")
        self.assertEqual(knowledge.gate_threshold(self.root, "any-model"), 0.9)
        self.put(".bigbrain/config.yml", "knowledge:\n  gate_similarity: null\n")
        self.assertEqual(knowledge.gate_threshold(self.root, "x"), None)
        for bad in ("low", 2, -1):
            self.put(".bigbrain/config.yml", "knowledge:\n  gate_similarity: %s\n" % json.dumps(bad))
            with self.assertRaises(knowledge.KnowledgeError):
                knowledge.settings(self.root)


class AskTests(KnowledgeCase):
    def test_no_model_call_when_nothing_matches(self):
        self.index()
        received = self.configure_llm()
        result = knowledge.ask(self.root, "capital of france")
        self.assertEqual(result["status"], "no_material")
        self.assertIsNone(result["answer"])
        self.assertFalse(received.exists())

    def test_answer_is_grounded_in_facts_and_memory_with_sources(self):
        self.index()
        core.init_engine(self.root)
        memory = core.paths(self.root).memory_dir / "domain_knowledge.md"
        memory.write_text("---\nid: domain_knowledge\ndomain: Context\n---\n\n## Rules\n\n- Unrelated line.\n"
                          "- SHELL_TIMEOUT is 120 in production.\n- Another unrelated line.\n", encoding="utf-8")
        received = self.configure_llm()
        result = knowledge.ask(self.root, "what is run_shell timeout in production")
        self.assertEqual((result["status"], result["answer"]), ("answered", "STUB ANSWER"))
        self.assertEqual(result["identifiers"], ["run_shell"])
        prompt = received.read_text(encoding="utf-8")
        self.assertIn("Parameters: command, workspace, timeout=120. Returns str.", prompt)
        self.assertIn("SHELL_TIMEOUT is 120 in production.", prompt)
        self.assertIn("If the material does not contain the answer", prompt)
        self.assertEqual(result["sources"][0], {"file": "app/tools.py", "line": 3, "kind": "function"})
        self.assertEqual(result["memory"][0]["file_id"], "domain_knowledge")

    def test_gate_never_refuses_a_related_question_without_embeddings(self):
        self.index()
        self.configure_llm()
        question = "which setting limits the seconds one shell command may take"   # names no identifier
        self.assertTrue(knowledge.in_domain(self.root, "run_shell"))
        self.assertEqual(knowledge.ask(self.root, question)["status"], "answered")

    @unittest.skipIf(np is None, "numpy is not installed (it arrives with the semantic extra)")
    def test_gate_can_be_turned_off_and_reports_what_it_saw(self):
        knowledge._ENCODER = FakeEncoder()
        self.put(".bigbrain/config.yml", "knowledge:\n  gate_similarity: 0.3\n")
        self.index()
        self.configure_llm()
        question = "how do I configure a host on my network"
        declined = knowledge.ask(self.root, question)
        self.assertEqual((declined["status"], declined["about_project"]), ("not_about_project", False))
        forced = knowledge.ask(self.root, question, gate=False)
        self.assertEqual(forced["status"], "answered")
        self.assertEqual(forced["answer"], "STUB ANSWER")
        for bad in ("yes", 1, None):
            with self.assertRaises(knowledge.KnowledgeError):
                knowledge.ask(self.root, question, gate=bad)

    def test_a_failing_model_is_a_clean_error(self):
        self.index()
        self.configure_llm(exit_code=2)
        with self.assertRaises(knowledge.KnowledgeError):
            knowledge.ask(self.root, "what does run_shell do")


class CliTests(KnowledgeCase):
    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main([*args, "--path", str(self.root)])
        return code, out.getvalue()

    def test_knowledge_commands(self):
        code, out = self.run_cli("knowledge-index")
        self.assertEqual((code, json.loads(out)["status"]), (0, "rebuilt"))
        code, out = self.run_cli("knowledge-search", "run_shell timeout", "--top", "1")
        self.assertEqual(code, 0)
        self.assertIn("- [function] (app/tools.py:3) `app.tools.run_shell`", out)
        code, out = self.run_cli("knowledge-search", "run_shell", "--json")
        self.assertEqual(json.loads(out)[0]["kind"], "function")
        self.put("notes.jsonl", json.dumps({"text": "Deploys freeze the schema first."}) + "\n")
        code, out = self.run_cli("knowledge-add", str(self.root / "notes.jsonl"))
        self.assertEqual(json.loads(out)["passages"], 1)
        self.assertIn("freeze the schema", self.run_cli("knowledge-search", "deploy schema", "--top", "1")[1])
        self.configure_llm()
        code, out = self.run_cli("ask", "what does run_shell return")
        self.assertEqual(code, 0)
        self.assertIn("STUB ANSWER", out)
        self.assertIn("- app/tools.py:3", out)
        code, out = self.run_cli("ask", "capital of france")
        self.assertEqual(code, 1)
        self.assertIn("No project fact or memory matched", out)
        code, out = self.run_cli("ask", "what does run_shell return", "--json")
        self.assertEqual(json.loads(out)["status"], "answered")

    def test_errors_are_reported_not_raised(self):
        code, out = self.run_cli("knowledge-search", "x" * 2001)
        self.assertEqual((code, out), (1, ""))
        code, out = self.run_cli("knowledge-add", str(self.root / "missing.jsonl"))
        self.assertEqual((code, out), (1, ""))


class AutomaticTests(unittest.TestCase):
    """The lobe must be automatic: install derives it, and re-indexing a repo refreshes it.

    The encoder is pinned here (no real sentence-transformers), so install's
    "semantic search ON/OFF" report is deterministic on every machine.
    """

    def setUp(self):
        self._saved = (knowledge._ENCODER, dict(knowledge._INDEX_CACHE))
        knowledge._ENCODER = knowledge._NoEncoder()
        knowledge._INDEX_CACHE.clear()

    def tearDown(self):
        knowledge._ENCODER, cache = self._saved
        knowledge._INDEX_CACHE.clear()
        knowledge._INDEX_CACHE.update(cache)

    def git(self, root):
        for args in (["init", "-q"], ["config", "user.email", "t@e.invalid"], ["config", "user.name", "T"]):
            subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)

    def test_install_derives_knowledge_without_any_extra_command(self):
        with tempfile.TemporaryDirectory(prefix="bbauto_") as directory:
            root = Path(directory)
            (root / "app.py").write_text('def run(command: str, timeout: int = 30) -> str:\n    """Run it."""\n    return command\n', encoding="utf-8")
            report = install.install(root)
            lines = "\n".join(report.lines)
            self.assertIn("knowledge facts", lines)
            self.assertIn("Semantic search: off", lines)            # not installed -> optional, keyword-only
            self.assertIn("`ask`", lines)                           # the other runtime dependency is reported too
            cache = root / ".bigbrain" / "cache"
            self.assertTrue((cache / knowledge.FACTS_FILE).exists())
            self.assertTrue(any("Parameters: command, timeout=30" in hit["text"]
                                for hit in knowledge.search(root, "run command", top_n=2)))

    @unittest.skipIf(np is None, "numpy is not installed (it arrives with the semantic extra)")
    def test_install_detects_semantic_when_already_present(self):
        knowledge._ENCODER = FakeEncoder()
        with tempfile.TemporaryDirectory(prefix="bbauto_") as directory:
            root = Path(directory)
            (root / "app.py").write_text('def run(command: str, timeout: int = 30) -> str:\n    """Run a shell command inside the sandbox."""\n    return command\n', encoding="utf-8")
            report = install.install(root)
            self.assertIn("Semantic search: ON", "\n".join(report.lines))

    def test_source_refresh_also_refreshes_knowledge(self):
        with tempfile.TemporaryDirectory(prefix="bbauto_") as directory:
            root = Path(directory)
            self.git(root)
            source_code = 'def run(command: str, timeout: int = 30) -> str:\n    """Run a shell command inside the sandbox."""\n    return command\n'
            (root / "app.py").write_text(source_code, encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = cli.main(["source-refresh", "--path", str(root)])
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue())
            self.assertIn("knowledge", payload)
            self.assertEqual(payload["knowledge"]["facts"], 4)          # params + default + return + doc
            (root / "app.py").write_text(source_code.replace("timeout: int = 30", "timeout: int = 45"), encoding="utf-8")
            self.assertTrue(any("timeout=45" in hit["text"] for hit in knowledge.search(root, "run command", top_n=2)))


class McpTests(KnowledgeCase):
    def test_search_and_ask_over_stdio(self):
        self.index()
        self.configure_llm()
        call = lambda name, arguments: {"jsonrpc": "2.0", "id": 1, "method": "tools/call",  # noqa: E731
                                        "params": {"name": name, "arguments": arguments}}
        messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                    call("search_knowledge", {"query": "sandbox command", "top_n": 1}),
                    call("search_knowledge", {"query": ""}),
                    call("ask_knowledge", {"question": "what does run_shell return"}),
                    call("ask_knowledge", {"question": "capital of france"}),
                    {"jsonrpc": "2.0", "method": "exit"}]
        proc = subprocess.run([sys.executable, "-m", "bigbrain.cli", "--path", str(self.root), "serve-mcp"],
                              input="\n".join(json.dumps(m) for m in messages) + "\n", text=True,
                              capture_output=True, timeout=60, cwd=str(REPO), env=knowledge_env())
        self.assertEqual(proc.returncode, 0, proc.stderr)
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertTrue({"search_knowledge", "ask_knowledge"} <= {t["name"] for t in replies[1]["result"]["tools"]})
        self.assertTrue(replies[2]["result"]["content"][0]["text"].startswith("- [function] (app/tools.py:3) `app.tools.run_shell`"))
        self.assertTrue(replies[3]["result"]["isError"])
        self.assertTrue(replies[4]["result"]["content"][0]["text"].startswith("STUB ANSWER\nSources:\n- app/tools.py:3"))
        self.assertFalse(replies[4]["result"]["isError"])
        self.assertIn("No project fact or memory matched", replies[5]["result"]["content"][0]["text"])


def knowledge_env():
    """The stub LLM is addressed by an absolute path; the child only needs this package.

    Semantic search is forced off so the subprocess never touches a real embedding model
    (which may or may not be installed and would need a network download): the MCP contract
    under test is keyword retrieval + grounded ask, not the optional semantic layer.
    """
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.pop("BIGBRAIN_EMBED_MODEL", None)
    env["BIGBRAIN_SEMANTIC"] = "0"
    return env


if __name__ == "__main__":
    unittest.main()
