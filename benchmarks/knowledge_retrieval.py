"""Repeatable knowledge-lobe smoke benchmark, not an agent-success claim.

Copies the current package into a temporary project (no Git), derives facts, and checks
that keyword search finds the function a question is about. Deterministic and offline:
no embedding model, no network, no Git.
Run: python benchmarks/knowledge_retrieval.py
"""
import json
import platform
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bigbrain import knowledge

CASES = [
    ("what are the parameters of compile_memory", "bigbrain.core.compile_memory"),
    ("atomically appends a transaction log entry", "bigbrain.core.append_log"),
    ("what does rebuild_index return", "bigbrain.core.rebuild_index"),
    ("LLM command times out reading the prompt", "bigbrain.llm.run_llm"),
    ("make the knowledge cache match the working tree", "bigbrain.knowledge.index"),
]


def main():
    with tempfile.TemporaryDirectory(prefix="bigbrain knowledge benchmark ") as directory:
        root = Path(directory) / "demo"
        shutil.copytree(Path(__file__).resolve().parents[1] / "bigbrain", root / "bigbrain",
                        ignore=shutil.ignore_patterns("__pycache__"))
        knowledge._ENCODER = knowledge._NoEncoder()
        start = time.perf_counter()
        cold = knowledge.index(root)
        cold_ms = (time.perf_counter() - start) * 1000
        start = time.perf_counter()
        warm = knowledge.index(root)
        warm_ms = (time.perf_counter() - start) * 1000
        cases = []
        for query, expected in CASES:
            start = time.perf_counter()
            hits = knowledge.search(root, query, 5)
            found = any(hit["fq"].endswith(expected) for hit in hits)
            cases.append({"query": query, "expected": expected, "found": found,
                          "ms": round((time.perf_counter() - start) * 1000, 2),
                          "top": [hit["fq"] for hit in hits[:2]]})
        report = {"scope": "five keyword questions over BigBrain package facts; no model, no embeddings",
                  "environment": {"os": platform.system(), "python": platform.python_version()},
                  "facts": cold["facts"], "units": cold["units"], "cold_index_ms": round(cold_ms, 2),
                  "unchanged_refresh_ms": round(warm_ms, 2), "status_second_call": warm["status"],
                  "recall_at_5": sum(case["found"] for case in cases) / len(cases), "cases": cases}
        print(json.dumps(report, indent=2))
        return 0 if all(case["found"] for case in cases) else 1


if __name__ == "__main__":
    sys.exit(main())
