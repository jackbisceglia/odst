#!/usr/bin/env python3
"""One terminal view of the thread running on an ODST gateway."""

import argparse
import http.client
import json
import os
import sys
import time
from urllib.parse import urlsplit


def readable(text):
    return "".join(c for c in text if c.isprintable() or c in "\n\t")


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


def show(event):
    number, change = event["number"], event["change"]
    if change == "TurnFinished":
        print()
    elif "TurnStarted" in change:
        print(f'> {readable(change["TurnStarted"]["prompt"])}')
    elif "Text" in change:
        print(readable(change["Text"]["text"]), end="", flush=True)
    elif "PermissionRequested" in change:
        p = change["PermissionRequested"]["permission"]
        print(f'\n#{number} {readable(p["action"])}  {readable(p["title"])}')
        for choice in p["options"]:
            print(f'  answer {number} {readable(choice["id"])}  ({readable(choice["name"])})')
    elif "PermissionAnswered" in change:
        a = change["PermissionAnswered"]
        print(f'\n#{a["request"]} answered {readable(a["option"])}')
    elif "TurnFailed" in change:
        print(f'\nTurn failed. {readable(change["TurnFailed"]["reason"])}', file=sys.stderr)


def follow(cursor, continuous=False):
    while True:
        for event in request(f"/events/{cursor}"):
            cursor = event["number"]
            show(event)
            if not continuous:
                if event["change"] == "TurnFinished":
                    return
                if "TurnFailed" in event["change"]:
                    sys.exit(1)
        time.sleep(0.2)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    send = commands.add_parser("send", help="send a prompt and follow that turn")
    send.add_argument("prompt")
    send.add_argument("--result", help="standing output instruction for a new thread")
    watch = commands.add_parser("watch", help="replay the thread and follow new events")
    watch.add_argument("--after", type=int, default=0)
    commands.add_parser("pending", help="show only open permission requests")
    answer = commands.add_parser("answer", help="choose an option and follow the turn")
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
        for event in request("/permissions"):
            show(event)
    elif args.command == "answer":
        follow(request(f"/permissions/{args.request}", {"option": args.option}))


def main():
    try:
        run()
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, http.client.HTTPException) as error:
        sys.exit(f"Cannot reach ODST. {error}")


if __name__ == "__main__":
    main()
