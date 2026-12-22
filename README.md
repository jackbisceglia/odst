# ODST

Lightweight multi-harness orchestration, written in [Blood](https://blood-lang.org/).

The first experiment is a handoff. Ask OpenCode to do something, close the
terminal while it waits for permission, then answer from another client.
The engine owns one thread and one OpenCode session in a single checkout.

## Packages

| Package | Responsibility |
| --- | --- |
| [core](packages/core/domains/harness/contract.blood) | Runs the agent, tracks turns, records events and resolves permissions. |
| [server](packages/server/contract.blood) | Exposes the engine over HTTP, authenticates requests and maps errors to responses. |
| [cli](packages/cli/pyproject.toml) | Provides the `odst-cli` command using only Python's standard library at runtime. |

Blood builds core and server. The CLI is an independent Python package and
uses the same HTTP API available to any other client.

## Run it locally

Use [Blood 0.0.19](https://github.com/anomalyco/blood/releases/tag/v0.0.19),
Clang and Python 3.9 or newer. The engine also needs a configured
[OpenCode CLI](https://opencode.ai/docs/cli/acp/) on your path. The tests run
without OpenCode or model credentials.

```sh
blood pkg fetch
blood check
blood lint packages/core packages/server
blood test --release
blood build server.main -o ./odst
python3 -m unittest discover -s packages/cli
python3 -m unittest discover -s tests
```

The last command runs the built gateway and CLI against a local scripted agent.

The release commands work around a [Linux development linker issue](https://github.com/anomalyco/blood/issues/59).
This build was tested on Linux with Clang 18 and OpenCode 2.6.6.

To install the CLI, run `python3 -m pip install ./packages/cli` in a virtual
environment. You can also substitute `python3 packages/cli/odst_cli.py` for
`odst-cli` in the examples without installing anything.

Start the server in the background so the client can reuse the token in the
same shell. Replace `"$PWD"` with the absolute path of another checkout if needed.
OpenCode uses the server's provider, credentials and tool permissions. Use a
checkout you trust.

```sh
export ODST_TOKEN="$(openssl rand -hex 32)"
./odst "$PWD" &
gateway=$!

odst-cli send 'What is this project?' --result 'Reply in one sentence.'
odst-cli send 'Which file should I read first?'
```

The first accepted prompt sets a standing result instruction. The default is
`reply when finished`. Follow-ups use the same session and send only the new
prompt. The model decides when a unit of work is finished.

## Try the handoff

To make OpenCode ask about reads, add the following rule to the checkout's
[OpenCode v2 permissions](https://opencode.ai/docs/permissions/) before starting
the gateway. Place it last in the `permissions` array.

```json
{ "action": "read", "resource": "*", "effect": "ask" }
```

Ask it to read a file with `odst-cli send 'Read README.md'`.
Press Ctrl-C in the client while the request is open. The gateway keeps running.

```sh
odst-cli pending
odst-cli answer 2 once   # use the request number and option shown
odst-cli watch           # replay from the start, then follow
```

Another terminal can use the same commands with the same `ODST_TOKEN`.
Only one answer is accepted per request. If more requests are open, `answer`
prints them and returns to the shell. Otherwise it follows the turn.
Use `watch --after 2` for events after event 2. Replay marks closed requests.
Ctrl-C detaches the client. Run `kill "$gateway"` in the original shell to
stop the server.

When OpenCode provides them, the client shows the command and working directory
or a preview of the proposed edits. Previews cover up to eight files and 4 KiB
per side of each edit. Check the full operation before approving a truncated
preview. Commands and previews are part of the in-memory transcript.

## Inside core

The [engine contract](packages/core/domains/harness/contract.blood) works
without HTTP. A Blood host provides `odst.Engine.Live(cwd)` and calls
`odst.Engine.poll()` regularly to move messages between the thread and agent.
Leaving that scope stops the agent. Run `blood test --release packages/core`
to test core on its own.

- [Result](packages/core/domains/result/contract.blood) defines the text instruction.
- [Thread](packages/core/domains/thread/contract.blood) holds the conversation state and defines its errors.
  - [Event](packages/core/domains/thread/event/contract.blood) lists the changes a client can replay.
  - [Permission](packages/core/domains/thread/permission/contract.blood) describes a request and its choices.

## Limits of the experiment

The gateway listens on `127.0.0.1:7319` by default. Each request needs
`Authorization: Bearer <ODST_TOKEN>`. Set `ODST_PORT` to change
the port. For a second device, the client accepts an HTTPS origin in `ODST_URL`
behind a private proxy such as [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve).
Restrict access to yourself. Anyone with access and the token can prompt the
agent and approve its tools.

Events live in memory until shutdown. Start each server with a fresh token and
discard old request numbers and cursors. Restarting creates a fresh thread.
Other harnesses, persistence and tool-based results are still
[design ideas](docs/brainstorm.md).
