#!/usr/bin/env python3
"""One terminal view of the thread running on an ODST gateway."""

import argparse
import difflib
import http.client
import io
import json
import os
import sys
import time
from urllib.parse import urlsplit


def readable(text):
    return "".join(c for c in text if c.isprintable() or c in "\n\t")


def label(text):
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text.replace("\\", "\\\\"))


def gateway_url():
    origin = os.getenv("ODST_URL")
    if origin is None:
        port = os.getenv("ODST_PORT", "7319")
        if not (port.isascii() and port.isdecimal() and len(port) <= 5 and 0 < int(port) <= 65535):
            sys.exit("ODST_PORT must be between 1 and 65535.")
        origin = f"http://127.0.0.1:{port}"
    try:
        url = urlsplit(origin)
        if (not url.hostname or url.username is not None or url.port == 0 or url.netloc.endswith(":")
                or url.path not in ("", "/") or any(c in origin for c in "?#\\")
                or any(c.isspace() or not c.isprintable() for c in origin)):
            raise ValueError
        url.hostname.encode("idna")
    except ValueError:
        sys.exit("ODST_URL must be a gateway origin such as https://host.example without a path or credentials.")
    if url.scheme == "https" or (url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")):
        return url
    sys.exit("Use a loopback HTTP URL or an HTTPS gateway for ODST_URL.")


def request(path, data=None):
    url = gateway_url()
    if url.scheme == "https":
        connection = http.client.HTTPSConnection
    else:
        connection = http.client.HTTPConnection
    token = os.getenv("ODST_TOKEN")
    if not token:
        sys.exit("Set ODST_TOKEN to the gateway's bearer token.")
    if any(not "!" <= c <= "~" for c in token):
        sys.exit("ODST_TOKEN must use visible ASCII characters without spaces.")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    body = json.dumps(data) if data is not None else None
    deadline = time.monotonic() + 15
    while True:
        conn = connection(url.hostname, url.port, timeout=10)
        try:
            conn.request("POST" if body else "GET", path, body, headers)
            response = conn.getresponse()
            body_bytes = response.read()
        finally:
            conn.close()
        if response.status in (200, 202):
            try:
                return json.loads(body_bytes.decode())
            except ValueError:
                sys.exit("Invalid JSON from ODST. Check that ODST_URL points to the gateway.")
        retry = response.getheader("Retry-After", "")
        if path == "/turns" and response.status == 503 and retry.isdecimal() and len(retry) <= 2:
            delay = max(0.2, int(retry))
            if time.monotonic() + delay <= deadline:
                time.sleep(delay)
                continue
        sys.exit(f"HTTP {response.status} {readable(body_bytes.decode(errors='replace')).strip()}")


def show_edit(edit):
    before = io.StringIO(edit["before"]).readlines()
    after = io.StringIO(edit["after"]).readlines()
    if before == after:
        print(f'  {label(edit["path"])} (no textual change in preview)')
        return
    changes = difflib.SequenceMatcher(None, before, after)
    for kind, start, end, new_start, new_end in changes.get_opcodes():
        if kind == "equal":
            continue
        print(f'  {label(edit["path"])}:{edit["line"] + start}')
        for sign, side, lines in (("-", "before", before[start:end]), ("+", "after", after[new_start:new_end])):
            for line in lines:
                text = label(line.removesuffix("\n"))
                print(f"  {sign} {text}")
                if not line.endswith("\n") and not edit.get(side + "Clipped"):
                    print(r"    \ No newline at end of file")


def show_permission(number, permission, active):
    action, title = permission["action"], permission["title"]
    command = permission.get("command")
    edits = permission.get("edits", [])
    paths = {edit["path"] for edit in edits}
    heading = f"\n#{number} {label(action)}"
    if not active or (title != command and title not in paths):
        heading += f"  {label(title)}"
    print(heading if active else heading + " (closed)")
    if not active:
        return
    if command:
        print(f'  In {label(permission["cwd"])}')
        print(f"  $ {label(command)}")
    for key in ("agent", "description", "prompt", "code"):
        if permission.get(key):
            print(f"  {key.capitalize()}  {label(permission[key])}")
    for edit in edits:
        show_edit(edit)
    shown = {title, permission.get("cwd")} | paths
    for path in permission.get("paths", []):
        if path not in shown:
            print(f"  {label(path)}")
    if action == "edit" and not edits:
        print("  No diff provided.")
    elif action == "execute" and not command and not permission.get("code"):
        print("  No command provided.")
    elif not (command or edits or permission.get("paths") or permission.get("code") or permission.get("prompt")):
        print("  No operation details provided.")
    if permission.get("truncated"):
        print("  Preview truncated. Review the full operation before approving.")
    for choice in permission["options"]:
        name = label(choice["name"])
        kind = label(choice.get("kind", "")).replace("_", " ")
        if kind and not set(kind.split()).issubset(name.lower().split()):
            name = kind.capitalize() if name.lower() in kind.split() else f"{name}, {kind}"
        print(f'  answer {number} {label(choice["id"])}  ({name})')
    sys.stdout.flush()


def show(event, active=True):
    number, change = event["number"], event["change"]
    if change == "TurnFinished":
        print()
    elif "TurnStarted" in change:
        print(f'> {readable(change["TurnStarted"]["prompt"])}')
    elif "Text" in change:
        print(readable(change["Text"]["text"]), end="", flush=True)
    elif "PermissionRequested" in change:
        show_permission(number, change["PermissionRequested"]["permission"], active)
    elif "PermissionAnswered" in change:
        a = change["PermissionAnswered"]
        print(f'\n#{a["request"]} answered {label(a["option"])}')
    elif "PermissionWithdrawn" in change:
        print(f'\n#{change["PermissionWithdrawn"]["request"]} withdrawn')
    elif "TurnCancelRequested" in change:
        print(f'\nCancelling turn {change["TurnCancelRequested"]["turn"]}.')
    elif change == "TurnCancelled":
        print("\nTurn cancelled.")
    elif "TurnFailed" in change:
        print(f'\nTurn failed. {readable(change["TurnFailed"]["reason"])}', file=sys.stderr)
    elif "AgentRestarted" in change:
        print("\nOpenCode restarted with a fresh session.")


def status():
    state = request("/status")
    if "Offline" in state:
        sys.exit(f'Agent offline. {label(state["Offline"]["reason"])}')
    return state


def follow(cursor, continuous=False, cancelling=False):
    check_at = 0
    while True:
        offline = None
        if continuous and time.monotonic() >= check_at:
            state = request("/status")
            if "Offline" in state:
                offline = state["Offline"]["reason"]
            check_at = time.monotonic() + 1
        pending = None
        for event in request(f"/events/{cursor}"):
            cursor = event["number"]
            if "PermissionRequested" in event["change"] and pending is None:
                pending = {item["number"] for item in request("/permissions")}
            show(event, active=pending is None or cursor in pending)
            if not continuous:
                if event["change"] == "TurnFinished":
                    if cancelling:
                        sys.exit("The turn finished before cancellation took effect.")
                    return
                if event["change"] == "TurnCancelled":
                    if cancelling:
                        return
                    sys.exit(130)
                if "TurnFailed" in event["change"]:
                    sys.exit(1)
        sys.stdout.flush()
        if offline is not None:
            sys.exit(f"Agent offline. {label(offline)}")
        time.sleep(0.2)


def show_pending(before=None):
    shown = False
    for event in request("/permissions"):
        if before is None or event["number"] < before:
            show(event)
            shown = True
    return shown


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    send = commands.add_parser("send", help="send a prompt and follow that turn")
    send.add_argument("prompt")
    send.add_argument("--result", help="standing output instruction for a new thread")
    watch = commands.add_parser("watch", help="replay the thread and follow new events")
    watch.add_argument("--after", type=int, default=0)
    commands.add_parser("status", help="show the agent state and active turn number")
    cancel = commands.add_parser("cancel", help="stop the active turn and wait for the outcome")
    cancel.add_argument("turn", type=int, nargs="?", help="only cancel this turn number")
    commands.add_parser("pending", help="show only open permission requests")
    answer = commands.add_parser("answer", help="choose an option, then show pending requests or follow the turn")
    answer.add_argument("request", type=int)
    answer.add_argument("option")
    args = parser.parse_args()

    if args.command == "send":
        turn = {"prompt": args.prompt}
        if args.result is not None:
            turn["outputPrompt"] = args.result
        follow(request("/turns", turn))
    elif args.command == "watch":
        follow(args.after, continuous=True)
    elif args.command == "status":
        state = status()
        if isinstance(state, str):
            print(state)
        else:
            name, info = next(iter(state.items()))
            print(f'{name} turn {info["turn"]}')
    elif args.command == "cancel":
        turn = args.turn
        if turn is None:
            state = status()
            if "Running" not in state:
                sys.exit("No running turn to cancel.")
            turn = state["Running"]["turn"]
        follow(request(f"/turns/{turn}/cancel", {}), cancelling=True)
    elif args.command == "pending":
        if not show_pending():
            status()
    elif args.command == "answer":
        cursor = request(f"/permissions/{args.request}", {"option": args.option})
        if not show_pending(before=cursor):
            follow(cursor)


def main():
    try:
        run()
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, http.client.HTTPException) as error:
        sys.exit(f"Cannot reach ODST. {error}")


if __name__ == "__main__":
    main()
