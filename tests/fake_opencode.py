"""Scripted ACP peer for the gateway integration tests."""

import json
import os
from pathlib import Path
import sys
import time


def send(**message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


def update(event, **fields):
    send(method="session/update", params={"sessionId": "test", "update": {"sessionUpdate": event, **fields}})


def ask(request, tool):
    expected.add(request)
    send(id=request, method="session/request_permission", params={
        "sessionId": "test", "toolCall": tool,
        "options": [{"optionId": "once", "kind": "allow_once", "name": "Allow once"}],
    })


assert sys.argv[1:] == ["acp"]
assert "ODST_TOKEN" not in os.environ
assert "ODST_PARENT_PID" not in os.environ
Path("agent.pid").write_text(str(os.getpid()))
for line in sys.stdin:
    message = json.loads(line)
    key, method = message.get("id"), message.get("method")
    if method == "initialize":
        if os.getenv("ODST_TEST_HANG"):
            time.sleep(30)
        send(id=key, result={"protocolVersion": 1})
    elif method == "session/new":
        send(id=key, result={"sessionId": "test"})
    elif method == "session/prompt":
        prompt = message["params"]["prompt"][0]["text"]
        task = prompt.splitlines()[-1]
        turn, expected, cancelling = key, set(), False
        if task == "corrupt":
            print("{]", flush=True)
            time.sleep(30)
        elif task == "truncated":
            update("agent_message_chunk", content={"type": "text", "text": "saved"})
            print('{"id":', end="", flush=True)
            break
        elif task == "exit":
            send(id=key, result={"stopReason": "end_turn"})
            break
        elif task == "buffered":
            update_text = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "saved"}}
            update_msg = {"method": "session/update", "params": {"sessionId": "test", "update": update_text}}
            done = {"id": key, "result": {"stopReason": "end_turn"}}
            print(json.dumps(update_msg) + "\n" + json.dumps(done) + "\n{]", flush=True)
            time.sleep(30)
        elif task == "helper":
            if os.fork() == 0:
                time.sleep(1)
                Path("helper-survived").touch()
                time.sleep(30)
                os._exit(0)
            update("agent_message_chunk", content={"type": "text", "text": "before exit"})
            break
        elif task == "closed-input":
            os.close(0)
            ask(1, {"kind": "read"})
            time.sleep(30)
        elif task == "large-edit":
            prefix = "x" * 4300000 + "\n"
            ask("large", {"kind": "edit", "content": [
                {"type": "diff", "path": "big.txt", "oldText": prefix + "old\n", "newText": prefix + "new\n"},
            ]})
        elif task == "oversize":
            update("tool_call_update", toolCallId="huge", rawOutput="x" * (16 * 2**20))
            time.sleep(30)
        elif task == "echo":
            update("agent_message_chunk", content={"type": "text", "text": prompt})
            send(id=key, result={"stopReason": "end_turn"})
        elif task == "tools":
            update("tool_call", toolCallId="r", name="read", kind="read", status="pending")
            update("tool_call_update", toolCallId="r", status="in_progress",
                   locations=[{"path": str(Path.cwd() / "README.md")}])
            update("tool_call_update", toolCallId="r", status="completed", rawOutput="private")
            update("tool_call", toolCallId="s", name="shell", kind="execute", status="in_progress",
                   rawInput={"command": "make test", "env": "private"})
            update("tool_call_update", toolCallId="s", status="in_progress", rawOutput="private")
            update("tool_call_update", toolCallId="s", status="failed")
            for text in ("**One", " failure**.\n"):
                update("agent_message_chunk", content={"type": "text", "text": text})
            send(id=key, result={"stopReason": "end_turn"})
            break
        elif task == "previews":
            update("tool_call", toolCallId="mcp", kind="other", title="execute",
                   rawInput={"code": "tools.demo.describe()", "env": "secret"})
            ask("first", {"toolCallId": "mcp"})
            ask("second", {"kind": "think", "title": "subagent", "rawInput": {
                "agent": "explore", "description": "Find modules", "prompt": "List src files", "token": "secret",
            }})
            update("tool_call", toolCallId="r", kind="read", title="Inspect", rawInput={"path": "README.md"})
            ask("read", {"toolCallId": "r"})
            ask("search", {"kind": "search", "title": "Grep", "rawInput": {"pattern": "Engine.Live"}})
            ask("shell", {"kind": "execute", "title": "Build", "rawInput": {
                "command": "make", "background": True, "timeout": 5, "env": {"TOKEN": "secret"},
            }})
            ask("record", {"kind": "other", "title": "demo_delete_record", "rawInput": {
                "table": "users", "id": 7, "credentials": {"value": "secret"},
            }})
        elif task == "withdraw":
            ask("withdrawn", {"kind": "read"})
            send(method="$/cancel_request", params={"requestId": "withdrawn"})
        elif task == "stuck":
            time.sleep(30)
        elif task == "handoff":
            update("tool_call_update", toolCallId="log", rawOutput="x" * 2**20)
            ask("first", {"kind": "edit", "title": "Edit", "content": [
                {"type": "diff", "path": "a.txt", "oldText": "old\n", "newText": "new\n"},
            ]})
            ask("second", {"kind": "execute", "title": "Test", "rawInput": {"command": "make test"}})
        else:
            raise AssertionError(task)
    elif method == "session/cancel":
        assert key is None and message["params"]["sessionId"] == "test"
        cancelling = True
        if not expected:
            send(id=turn, result={"stopReason": "cancelled"})
    else:
        expected.remove(key)
        outcome = message["result"]["outcome"]
        if cancelling or task == "withdraw":
            assert outcome == {"outcome": "cancelled"}
        else:
            assert outcome == {"outcome": "selected", "optionId": "once"}
        if not expected:
            send(id=turn, result={"stopReason": "cancelled" if cancelling else "end_turn"})
