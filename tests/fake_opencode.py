"""Scripted ACP peer for the gateway integration tests."""

import json
import os
from pathlib import Path
import sys
import time


def send(**message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


def ask(request, tool):
    send(id=request, method="session/request_permission", params={
        "sessionId": "test", "toolCall": tool,
        "options": [{"optionId": "once", "kind": "allow_once", "name": "Allow once"}],
    })


assert sys.argv[1:] == ["acp"]
Path("agent.pid").write_text(str(os.getpid()))
for line in sys.stdin:
    message = json.loads(line)
    key, method = message["id"], message.get("method")
    if method == "initialize":
        send(id=key, result={"protocolVersion": 1})
    elif method == "session/new":
        send(id=key, result={"sessionId": "test"})
    elif method == "session/prompt":
        prompt = message["params"]["prompt"][0]["text"]
        if prompt.endswith("corrupt"):
            print("{]", flush=True)
            time.sleep(30)
        elif prompt.endswith("exit"):
            send(id=key, result={"stopReason": "end_turn"})
            break
        else:
            turn = key
            expected = ["first", "second"]
            send(method="session/update", params={"sessionId": "test", "update": {
                "sessionUpdate": "tool_call_update", "toolCallId": "log", "rawOutput": "x" * 2**20,
            }})
            ask("first", {"kind": "edit", "title": "Edit", "content": [
                {"type": "diff", "path": "a.txt", "oldText": "old", "newText": "new"},
            ]})
            ask("second", {"kind": "execute", "title": "Test", "rawInput": {"command": "make test"}})
    else:
        assert key == expected.pop(0)
        assert message["result"]["outcome"]["optionId"] == "once"
        if not expected:
            send(id=turn, result={"stopReason": "end_turn"})
