#!/usr/bin/env python3
"""Smoke-test an MCP server over stdio (newline-delimited JSON-RPC).

Usage:
    python3 tests/mcp_smoke.py [--call 'tool={"arg": "value"}' ...]
        [--expect 'tool=substring' ...] [--full] -- <command...>

Example:
    python3 tests/mcp_smoke.py \
        --call 'get_dataset={"dataset_id": "seaf.company.ds.people"}' \
        --expect 'get_dataset=__id__' \
        -- docker run -i --rm -e API_BASE_URL=https://seaf-portal.example.com seaf-mcp:latest

Prints the tool list, then each call result (truncated to 2000 chars unless --full).
Exits nonzero on protocol and tool errors, server-truncated output, or missing expectations.
Every expectation for a tool must match each call of that tool, before display truncation.
"""

import argparse
import asyncio
import json
import sys


async def read_msg(reader, buffer: bytearray) -> dict | None:
    """Read one newline-delimited JSON message without asyncio's 64KB line limit."""
    while True:
        idx = buffer.find(b"\n")
        if idx >= 0:
            line = bytes(buffer[:idx])
            del buffer[:idx + 1]
            return json.loads(line)
        chunk = await reader.read(65536)
        if not chunk:
            return None
        buffer.extend(chunk)


async def request(writer, reader, buffer: bytearray, mid: int, method: str, params: dict) -> dict:
    writer.write(json.dumps({"jsonrpc": "2.0", "id": mid, "method": method, "params": params}).encode() + b"\n")
    await writer.drain()
    while True:
        msg = await read_msg(reader, buffer)
        if msg is None:
            raise RuntimeError(f"server closed connection waiting for reply to {method}")
        if msg.get("id") == mid:
            return msg
        # skip notifications and log messages


def result_text(name: str, result: dict) -> tuple[str, str | None]:
    """Read MCP errors and SEAF's legacy application errors in successful envelopes."""
    texts = [item["text"] for item in result.get("content", []) if item.get("type") == "text"]
    text = "\n".join(texts)
    structured = result.get("structuredContent")
    if not texts and structured is not None:
        text = json.dumps(structured, ensure_ascii=False)

    def json_problem(value):
        # A batch of business questions or a multi-section get_entity can
        # contain failed rows. Do not search nested data for a field "error".
        rows = value if isinstance(value, list) else [value]
        if name == "inspect_sections" and isinstance(value, dict) and isinstance(value.get("sections"), list):
            rows = [value, *value["sections"]]
        if any(isinstance(row, dict) and "error" in row for row in rows):
            return "TOOL ERROR"
        if name == "list_problems" and isinstance(value, dict) and value.get("items_truncated") is True:
            return "SERVER-TRUNCATED OUTPUT"
        if name == "find_relation_paths" and isinstance(value, dict) and value.get("truncated") is True:
            return "SERVER-TRUNCATED OUTPUT"
        if (name == "get_relations" and isinstance(value, dict)
                and str(value.get("note", "")).startswith("Some groups truncated to ")):
            return "SERVER-TRUNCATED OUTPUT"
        if name == "answer_business_question" and any(isinstance(row, dict) and "omitted" in row for row in rows):
            return "SERVER-TRUNCATED OUTPUT"
        return None

    problem = "TOOL ERROR" if result.get("isError") else json_problem(structured)
    if problem:
        return text, problem
    for value in [*texts, text]:
        head = value.lstrip().split("\n", 1)[0]
        if head in {"Tool execution failed", "API request failed"}:
            return text, "TOOL ERROR"
        try:
            problem = json_problem(json.loads(value))
            if problem:
                return text, problem
        except ValueError:
            if "\n\n[truncated: showing " in value and value.endswith("]"):
                return text, "SERVER-TRUNCATED OUTPUT"
            # Guide and raw REST responses need not be JSON.
    return text, None


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--call", action="append", default=[],
                        help="tool call as name={json args}; repeatable")
    parser.add_argument("--expect", action="append", default=[],
                        help="require a substring in every call of the named tool: name=substring; repeatable")
    parser.add_argument("--full", action="store_true", help="print full call results")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="server command after --")
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("server command required after --")

    calls = []
    for spec in args.call:
        name, _, raw = spec.partition("=")
        try:
            call_args = json.loads(raw) if raw else {}
        except ValueError as exc:
            parser.error(f"invalid JSON in --call for {name!r}: {exc}")
        if not name or not isinstance(call_args, dict):
            parser.error("--call requires a tool name and a JSON object (or no arguments)")
        calls.append((name, call_args))

    called_tools = {name for name, _ in calls}
    expectations: dict[str, list[str]] = {}
    for spec in args.expect:
        name, separator, substring = spec.partition("=")
        if not separator or not name or not substring:
            parser.error("--expect requires name=nonempty substring")
        if name not in called_tools:
            parser.error(f"--expect for {name!r} has no matching --call")
        expectations.setdefault(name, []).append(substring)

    proc = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    reader, writer = proc.stdout, proc.stdin
    buffer = bytearray()
    try:
        mid = 0

        async def rpc(method, params):
            nonlocal mid
            mid += 1
            return await request(writer, reader, buffer, mid, method, params)

        init = await rpc("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "mcp-smoke", "version": "0.1"},
        })
        initialized = init.get("result")
        if "error" in init or not isinstance(initialized, dict) or not isinstance(initialized.get("serverInfo"), dict):
            print(f"initialize -> PROTOCOL ERROR: {init}", file=sys.stderr)
            return 1
        server_info = initialized["serverInfo"]
        print(f"initialized: {server_info.get('name')} {server_info.get('version')}")
        writer.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        await writer.drain()

        listing = await rpc("tools/list", {})
        listed = listing.get("result")
        if "error" in listing or not isinstance(listed, dict) or not isinstance(listed.get("tools"), list):
            print(f"tools/list -> PROTOCOL ERROR: {listing}", file=sys.stderr)
            return 1
        tools = listed["tools"]
        print(f"tools ({len(tools)}): {', '.join(t['name'] for t in tools)}")

        failed = False
        for name, call_args in calls:
            reply = await rpc("tools/call", {"name": name, "arguments": call_args})
            if "error" in reply or not isinstance(reply.get("result"), dict):
                print(f"\n### CALL {name} -> PROTOCOL ERROR: {reply.get('error', reply)}")
                failed = True
                continue
            text, problem = result_text(name, reply["result"])
            limit = len(text) if args.full else 2000
            status = f" -> {problem}" if problem else ""
            print(f"\n### CALL {name}{status} ({len(text)} chars)\n{text[:limit]}")
            if problem:
                failed = True
                continue
            for substring in expectations.get(name, []):
                if substring not in text:
                    print(f"EXPECT {name} -> missing {substring!r}", file=sys.stderr)
                    failed = True
        return 1 if failed else 0
    finally:
        try:
            writer.close()
        except Exception:
            pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)
    sys.exit(asyncio.run(main()))
