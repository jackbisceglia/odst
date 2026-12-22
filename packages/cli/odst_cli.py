#!/usr/bin/env python3
"""One terminal view of the thread running on an ODST gateway."""

import argparse
import difflib
import http.client
import json
import os
import sys
import time
from urllib.parse import urlsplit


def readable(text):
    return "".join(c for c in text if c.isprintable() or c in "\n\t")


def label(text):
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)


def request(path, data=None):
    port = os.getenv("ODST_PORT", "7319")
    url = urlsplit(os.getenv("ODST_URL", f"http://127.0.0.1:{port}"))
    if url.scheme == "https":
        connection = http.client.HTTPSConnection
    elif url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1"):
        connection = http.client.HTTPConnection
    else:
        sys.exit("Use a loopback HTTP URL or an HTTPS gateway.")
    token = os.getenv("ODST_TOKEN")
    if not token:
        sys.exit("Set ODST_TOKEN to the gateway's bearer token.")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    body = json.dumps(data) if data is not None else None
    deadline = time.monotonic() + 15
    while True:
        conn = connection(url.hostname, url.port, timeout=10)
        try:
            conn.request("POST" if body else "GET", path, body, headers)
            response = conn.getresponse()
            text = response.read().decode()
        finally:
            conn.close()
        if response.status in (200, 202):
            return json.loads(text)
        retry = response.getheader("Retry-After", "")
        if response.status == 503 and retry.isdecimal():
            delay = max(0.2, int(retry))
            if time.monotonic() + delay <= deadline:
                time.sleep(delay)
                continue
        sys.exit(f"HTTP {response.status} {readable(text).strip()}")


def show_edit(edit):
    before = edit["before"].splitlines(keepends=True)
    after = edit["after"].splitlines(keepends=True)
    if before == after:
        print(f'  {label(edit["path"])} (no textual change in preview)')
        return
    changes = difflib.SequenceMatcher(None, before, after)
    for kind, start, end, new_start, new_end in changes.get_opcodes():
        if kind == "equal":
            continue
        print(f'  {label(edit["path"])}:{edit["line"] + start}')
        for sign, lines in (("-", before[start:end]), ("+", after[new_start:new_end])):
            for line in lines:
                text = label(line.removesuffix("\n"))
                print(f"  {sign} {text}")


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
    for edit in edits:
        show_edit(edit)
    shown = {title, permission.get("cwd")} | paths
    for path in permission.get("paths", []):
        if path not in shown:
            print(f"  {label(path)}")
    if action == "edit" and not edits:
        print("  No diff provided.")
    if action == "execute" and not command:
        print("  No command provided.")
    if permission.get("truncated"):
        print("  Preview truncated. Review the full operation before approving.")
    for choice in permission["options"]:
        name = label(choice["name"])
        kind = label(choice.get("kind", "")).replace("_", " ")
        if kind and not set(kind.split()).issubset(name.lower().split()):
            name = kind.capitalize() if name.lower() in kind.split() else f"{name}, {kind}"
        print(f'  answer {number} {label(choice["id"])}  ({name})')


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
    elif "TurnFailed" in change:
        print(f'\nTurn failed. {readable(change["TurnFailed"]["reason"])}', file=sys.stderr)


def follow(cursor, continuous=False):
    while True:
        pending = None
        for event in request(f"/events/{cursor}"):
            cursor = event["number"]
            if "PermissionRequested" in event["change"] and pending is None:
                pending = {item["number"] for item in request("/permissions")}
            show(event, active=pending is None or cursor in pending)
            if not continuous:
                if event["change"] == "TurnFinished":
                    return
                if "TurnFailed" in event["change"]:
                    sys.exit(1)
        time.sleep(0.2)


def show_pending():
    pending = request("/permissions")
    for event in pending:
        show(event)
    return bool(pending)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    send = commands.add_parser("send", help="send a prompt and follow that turn")
    send.add_argument("prompt")
    send.add_argument("--result", help="standing output instruction for a new thread")
    watch = commands.add_parser("watch", help="replay the thread and follow new events")
    watch.add_argument("--after", type=int, default=0)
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
    elif args.command == "pending":
        show_pending()
    elif args.command == "answer":
        cursor = request(f"/permissions/{args.request}", {"option": args.option})
        if not show_pending():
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
