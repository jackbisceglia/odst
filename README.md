# ODST

Lightweight multi-harness orchestration, written in [Blood](https://blood-lang.org/).

The first experiment is a handoff. Ask OpenCode to do something, close the
terminal while it waits for permission, then answer from another client.
The engine owns one thread and runs one OpenCode session at a time in a single checkout.

## Packages

| Package | Responsibility |
| --- | --- |
| [core](packages/core/domains/harness/contract.blood) | Runs the agent, tracks turns, records events and resolves permissions. |
| [server](packages/server/contract.blood) | Exposes the engine over HTTP, authenticates requests and maps errors to responses. |
| [cli](packages/cli/contract.blood) | Sends prompts, follows events and handles approvals in the terminal. |

All three packages are written in Blood. The CLI uses core's public event and
status types and communicates with the gateway over HTTP.

## Run it locally

Use [Blood 0.0.19](https://github.com/anomalyco/blood/releases/tag/v0.0.19),
Clang and a configured [OpenCode CLI](https://opencode.ai/docs/cli/acp/) on
the gateway machine. Build both executables from the repository root.

```sh
blood pkg fetch
blood build server.main -o ./odst-server
blood build odst_cli.main -o ./odst
```

Link the commands once in a directory on your `PATH`. `odst start` looks for
`odst-server` beside the actual CLI binary. The links survive rebuilds.

```sh
mkdir -p "$HOME/.local/bin"
ln -s "$PWD/odst" "$HOME/.local/bin/odst"
ln -s "$PWD/odst-server" "$HOME/.local/bin/odst-server"
```

**Pane 1** — in a project you trust, start the gateway and watch the thread.

```sh
odst start
```

**Pane 2** — from anywhere on the same machine, submit a prompt.

```sh
odst ask 'What is this project?'
```

`ask` returns the turn ID immediately. When the turn finishes, ask a
follow-up. Use `odst send 'Which file should I read first?'` to stream the
reply in the second pane too. Run `odst watch` to attach another viewer.

Ctrl-C in `odst start` stops the local gateway and OpenCode. Ctrl-C in a
separate viewer or sender only detaches that client.

The first prompt can set a standing result instruction with
`--result 'Reply in one sentence.'`. The default is `reply when finished`.
Follow-ups use the same session and send only the new prompt.

### Local connections

`odst start` generates a token and shares it with other clients for the same
user and port. The launcher holds a lock on a private file under
`$XDG_RUNTIME_DIR/odst` (falling back to `~/.odst`). It removes the file on
shutdown. Clients ignore unlocked files. Set `ODST_PORT` in both panes to
select a different port.

An explicit `ODST_TOKEN` takes precedence. If you set one before `odst start`,
the launcher shares that token in the same private file. Clients with
`ODST_URL` set always require an explicit token. Unset both variables for
automatic local setup.

Local discovery trusts your OS account. OpenCode starts without `ODST_TOKEN`,
but any unrestricted process running as you can use the same discovery file
to answer an approval. Run the gateway in projects you trust.

To run the HTTP server independently, set a fresh `ODST_TOKEN` and run
`odst-server "$PWD"`. Give authorized clients the same token. A remote client
only needs the `odst` binary for its platform and the connection settings.

### Terminal output

`watch` separates your prompts from OpenCode's replies. Both `send` and `watch`
show tool activity in the terminal. A running call appears on a temporary line.
Completed calls leave a `✓`, failed calls a `×`. A call that ends without a
reported result keeps its `…`. Commands, paths and search patterns can contain
sensitive information. Tool events omit raw output.

Redirecting `send` or `answer` keeps the reply in plain text on stdout and sends
tool summaries to stderr. Redirecting `watch` includes tools in the transcript.
Set `NO_COLOR=1` to disable terminal styling and the temporary progress line.

## Try the handoff

To make OpenCode ask about reads, add the following rule to the checkout's
[OpenCode v2 permissions](https://opencode.ai/docs/permissions/) before starting
the gateway. Place it last in the `permissions` array.

```json
{ "action": "read", "resource": "*", "effect": "ask" }
```

With `odst start` running, ask it to read a file with `odst ask 'Read README.md'`.
You can close the second pane and answer from another terminal.

```sh
odst pending
odst answer a1b2c3d4e5f60718-4 once   # use the full request ID and option shown
odst watch           # replay from the start, then follow
```

Every gateway starts a thread with a fresh random ID. Turn and request IDs
include that thread ID, so a command saved in shell history cannot target
another project after a restart. Use the whole ID, including the prefix.
The prefix is public and independent of the bearer token.

Only one answer is accepted per request. If other requests were already open,
`answer` shows the ones still pending and returns to the shell. Otherwise it
follows the original turn through completion, failure or cancellation. OpenCode
can keep another request open after a rejection. Check `pending` before leaving.
Withdrawn requests close immediately. Replay marks closed requests.

Previews show available paths, search patterns, commands, working directories,
background and timeout settings, proposed edits, MCP code and subagent instructions.
They also show common target fields such as `table` and `id`. For other inputs,
including environment variables, ODST lists the omitted keys and leaves their
values out of the event history. The CLI escapes control characters and backslashes.
For example, a newline appears as `\n` and a literal backslash followed by n as
`\\n`. Diffs mark missing final newlines. Previews cover up to eight files,
12 extra arguments, 12 omitted key names and 4 KiB per text field or side
of an edit. Review the full operation if details are missing or truncated.
The transcript includes the displayed values, which may contain sensitive data.

## Check or stop a turn

```sh
odst status          # e.g. Running turn a1b2c3d4e5f60718-1
odst watch --after 2 # replay events after event 2 and keep following
odst cancel a1b2c3d4e5f60718-1  # stop only this turn
```

`odst cancel` without an ID looks up the active turn
and sends its ID, so a delayed request cannot stop a newer turn. ODST closes
pending approvals and waits for OpenCode to finish cancelling. A client following
the cancelled turn exits with code 130.

The gateway gives OpenCode 15 seconds to start. Ordinary work and approval waits
have no timeout. If OpenCode ignores cancellation for 3 seconds or sends a
message larger than 16 MiB during a turn, ODST stops its process group and starts
a fresh session. The thread retains its transcript and standing result instruction.
The new session receives that instruction with your next prompt. It has no prior
conversation context. ODST never retries the interrupted work automatically.

If the agent exits, startup fails or the protocol breaks, `status` and `watch`
report why the agent is offline. `odst start` shows the last events and stops
the local gateway. An independent `odst-server` keeps the transcript available
until you stop it.

## Development checks

Run these after building both executables. The last command uses Python 3.9+
for the integration test runner and scripted ACP agent. The tests run without
OpenCode or model credentials.

```sh
blood check
blood lint packages/core packages/server packages/cli
blood test --release
python3 -m unittest discover -s tests
```

The release commands work around a [Linux development linker issue](https://github.com/anomalyco/blood/issues/59).
This build was tested on Linux with Clang 18 and OpenCode 2.6.6.

## Inside core

The [engine contract](packages/core/domains/harness/contract.blood) works
without HTTP. A Blood host provides `odst.Engine.Live(cwd)` and calls
`odst.Engine.poll()` regularly to move messages between the thread and agent.
Leaving that scope stops the agent. Run `blood test --release packages/core`
to test core on its own.

The [HTTP contract](packages/server/contract.blood) exposes six routes.
Rebuild the server and CLI together when upgrading from numeric action IDs.
Starting a turn returns `{"id":"a1b2c3d4e5f60718-1","cursor":1}`. Other writes
return a numeric event cursor. Use that cursor to follow new events.

| Request | Purpose |
| --- | --- |
| `GET /status` | Read the agent state and active turn (`id` and `cursor`), if any. |
| `POST /turns` | Send `{"prompt":"Read README.md"}` with an optional first-turn `outputPrompt`. |
| `POST /turns/{turn}/cancel` | Stop the turn identified by its full ID. |
| `GET /events/{after}` | Read all events after a cursor, starting at zero. |
| `GET /permissions` | Read open permission events. Each ID is in `change.PermissionRequested.request`. |
| `POST /permissions/{request}` | Use the full request ID and an offered option, for example `{"option":"once"}`. |

The core contracts describe the state behind these routes.

- [Result](packages/core/domains/result/contract.blood) defines the text instruction.
- [Thread](packages/core/domains/thread/contract.blood) holds the conversation state and defines its errors.
  - [Event](packages/core/domains/thread/event/contract.blood) lists the changes a client can replay.
  - [Tool call](packages/core/domains/thread/tool/contract.blood) records the tool ID, name, short detail and status.
  - [Permission](packages/core/domains/thread/permission/contract.blood) describes a request and its choices.

## Limits of the experiment

The gateway listens on `127.0.0.1:7319` by default. Each request needs
`Authorization: Bearer <ODST_TOKEN>`. Use a random token containing only visible
ASCII characters without spaces. Set `ODST_PORT` to a port from 1 through 65535.
For a second device, expose the gateway at the root of a private HTTPS origin
using a proxy such as [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve).
Set `ODST_URL` on the client to that origin without a path, query or credentials.
It takes precedence over `ODST_PORT`. Plain HTTP is limited to loopback.
HTTPS uses the system trust store by default. Set `SSL_CERT_FILE` to use a
PEM bundle for a private CA. Blood 0.0.19's HTTPS client requires an IPv4
address and uses [experimental TLS](https://github.com/anomalyco/blood/tree/v0.0.19/pkg/http).
Restrict access to yourself. Anyone with access and the token can prompt the
agent and approve its tools.

Events live in memory until shutdown. Keep experimental threads short because a
full replay returns the entire transcript. The CLI accepts replies up to 64 MiB.
Start each server with a fresh token. Restarting the gateway creates a fresh
thread. Begin replay at cursor zero after a restart.
Other harnesses, persistence and tool-based results are still
[design ideas](docs/brainstorm.md).
