"""Minimal MCP (Model Context Protocol) stdio server for BigBrain.

Implements just enough of the MCP spec (JSON-RPC 2.0, newline-delimited
messages over stdio) to expose memory and source tools natively to any
MCP-capable host (Claude Code, Cursor, etc.). No SDK dependency, so it
works anywhere the `bigbrain` package is installed.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from . import __version__, core, schemas

SERVER_NAME = "bigbrain"


def _mcp_tools() -> list:
    return [
        {
            "name": t["name"],
            "description": t["description"],
            "inputSchema": t["parameters"],
        }
        for t in schemas.TOOLS
    ]


def _text_result(text: str, is_error: bool = False) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _call_tool(root: Path, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    try:
        if name in ("source_status", "refresh_source_index", "search_source", "read_source", "list_source_files"):
            from . import source
            if name == "source_status":
                result = source.status(root)
            elif name == "refresh_source_index":
                rebuild = arguments.get("rebuild", False)
                if type(rebuild) is not bool:
                    raise ValueError("rebuild must be a boolean")
                result = source.refresh(root, rebuild=rebuild)
            if name in ("source_status", "refresh_source_index"):
                from . import knowledge
                result["knowledge"] = knowledge.index(root, semantic=False)
            elif name == "search_source":
                result = source.search(root, arguments["query"], arguments.get("top_n", 8))
            elif name == "list_source_files":
                result = source.list_files(root, arguments.get("prefix", ""), arguments.get("limit", 100),
                                           arguments.get("offset", 0))
            else:
                result = source.read(root, arguments["path"], arguments.get("start_line", 1),
                                     arguments.get("max_lines", 80))
            return _text_result(json.dumps(result, indent=2))
        if name == "read_index":
            return _text_result(core.read_index(root))
        if name == "read_memory_file":
            return _text_result(core.read_memory(root, arguments["file_id"]))
        if name == "append_transaction_log":
            core.append_log(
                root,
                arguments["type"],
                arguments["target_file_id"],
                arguments["summary"],
                arguments["details"],
            )
            return _text_result(f"Logged {arguments['type']} targeting '{arguments['target_file_id']}'.")
        if name == "compile_memory":
            result = core.compile_memory(
                root,
                reason=arguments.get("reason", "unspecified"),
                use_llm=bool(arguments.get("use_llm", False)),
            )
            return _text_result(json.dumps(result, indent=2))
        if name == "search_memory":
            hits = core.search(root, arguments["query"], top_n=int(arguments.get("top_n", 8)))
            if not hits:
                return _text_result("No relevant memory files found.")
            text = "\n".join(f"{h['file_id']} (score={h['score']}, {h['path']}): {h['snippet']}" for h in hits)
            return _text_result(text)
        if name == "grep_memory":
            hits = core.grep(root, arguments["term"], include_log=bool(arguments.get("include_log", False)))
            if not hits:
                return _text_result("No matches.")
            text = "\n".join(f"{h['file_id']} ({h['path']}:{h['line']}): {h['text']}" for h in hits)
            return _text_result(text)
        if name == "search_knowledge":
            from . import knowledge
            hits = knowledge.search(root, arguments["query"], top_n=int(arguments.get("top_n", 8)),
                                    semantic=bool(arguments.get("semantic", True)))
            if not hits:
                return _text_result("No project facts matched.")
            lines = []
            for hit in hits:
                where = str(hit.get("file") or hit.get("fq") or "")
                if hit.get("line"):
                    where += f":{hit['line']}"
                similarity = f", similarity {hit['similarity']}" if "similarity" in hit else ""
                lines.append(f"- [{hit['kind']}] ({where}{similarity}) {hit['text']}")
            return _text_result("\n".join(lines))
        if name == "ask_knowledge":
            from . import knowledge
            result = knowledge.ask(root, arguments["question"], top_n=int(arguments.get("top_n", 6)),
                                   gate=bool(arguments.get("gate", True)))
            if result["status"] != "answered":
                reason = (knowledge.NO_MATERIAL if result["status"] == "no_material"
                          else knowledge.NOT_ABOUT_PROJECT)
                return _text_result(reason)
            lines = [result["answer"].strip()]
            if result["sources"]:
                lines.append("Sources:")
                for source in result["sources"]:
                    where = str(source.get("file") or "")
                    lines.append(f"- {where}:{source['line']}" if source.get("line") else f"- {where}")
            return _text_result("\n".join(lines))
        return _text_result(f"Unknown tool: {name}", is_error=True)
    except Exception as e:  # noqa: BLE001 - report to the model, don't crash the server
        return _text_result(f"BigBrain error: {e}", is_error=True)


def _handle(root: Path, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": params.get("protocolVersion", "2024-11-05"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": __version__},
            },
        }

    if method in ("notifications/initialized", "notifications/cancelled"):
        return None

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": _mcp_tools()}}

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        result = _call_tool(root, name, arguments)
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    if method in ("shutdown",):
        return {"jsonrpc": "2.0", "id": msg_id, "result": None}

    if msg_id is not None:
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    return None


def serve(root: Optional[Path] = None) -> None:
    root = Path(root) if root is not None else Path.cwd()
    core.init_engine(root)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue

        if method_is_exit(msg):
            break

        response = _handle(root, msg)
        if response is not None:
            sys.stdout.write(json.dumps(response) + "\n")
            sys.stdout.flush()


def method_is_exit(msg: Dict[str, Any]) -> bool:
    return msg.get("method") == "exit"


if __name__ == "__main__":
    serve()
