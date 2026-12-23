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
blood build server.main -o ./odst
blood build odst_cli.main -o ./odst-cli
./odst-cli --help
```

The client only needs the `odst-cli` binary for its platform and the gateway
connection settings. Run it from this directory or put it on your `PATH`.

Start the server in the background so the client can reuse the token in the
same shell. Replace `"$PWD"` with the absolute path of another checkout if needed.
OpenCode uses the server's provider, credentials and tool permissions. Use a
checkout you trust.

```sh
export ODST_TOKEN="$(openssl rand -hex 32)"
printf '%s\n' "$ODST_TOKEN"  # copy privately for a second terminal
./odst "$PWD" &
gateway=$!

./odst-cli status
./odst-cli send 'What is this project?' --result 'Reply in one sentence.'
./odst-cli send 'Which file should I read first?'
```

The first accepted prompt sets a standing result instruction. The default is
`reply when finished`. Follow-ups use the same session and send only the new
prompt. The model decides when a unit of work is finished.

To follow from a second terminal, run these commands one at a time. Paste the
token at the `read` prompt and press Enter.

```sh
read -rs ODST_TOKEN
export ODST_TOKEN
./odst-cli watch
```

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

Ask it to read a file with `./odst-cli send 'Read README.md'`.
Press Ctrl-C in the client while the request is open. The gateway keeps running.

```sh
./odst-cli pending
./odst-cli answer 4 once   # use the request number and option shown
./odst-cli watch           # replay from the start, then follow
```

Turn and request numbers are event IDs. Text and tool updates use IDs too,
so the numbers can skip. Another terminal can use the same commands with
the same `ODST_TOKEN`.
Only one answer is accepted per request. If other requests were already open,
`answer` shows the ones still pending and returns to the shell. Otherwise it
follows the original turn through completion, failure or cancellation. OpenCode
can keep another request open after a rejection. Check `pending` before leaving.
Withdrawn requests close immediately. Replay marks closed requests.

Previews can show commands and working directories, proposed edits, MCP code
and subagent instructions. The CLI escapes control characters and backslashes.
For example, a newline appears as `\n` and a literal backslash followed by n as
`\\n`. Diffs mark missing final newlines. Previews cover up to eight files and
4 KiB per text field or side of an edit. Review the full operation if details
are missing or truncated. The transcript includes these previews, which may
contain sensitive data.

## Check or stop a turn

```sh
./odst-cli status          # e.g. Running turn 1
./odst-cli watch --after 2 # replay events after event 2 and keep following
./odst-cli cancel 1        # stop only turn 1
```

Ctrl-C detaches the client. `cancel` without a number looks up the active turn
and sends its number, so a delayed request cannot stop a newer turn. ODST closes
pending approvals and waits for OpenCode to finish cancelling. A client following
the cancelled turn exits with code 130. To stop the gateway itself, run
`kill "$gateway"` in the original shell.

The gateway gives OpenCode 15 seconds to start. Ordinary work and approval waits
have no timeout. If OpenCode ignores cancellation for 3 seconds or sends a
message larger than 16 MiB during a turn, ODST stops its process group and starts
a fresh session. The thread retains its transcript and standing result instruction.
The new session receives that instruction with your next prompt. It has no prior
conversation context. ODST never retries the interrupted work automatically.

If the agent exits, startup fails or the protocol breaks, `status` and `watch`
report why the agent is offline. You can still replay events until the gateway
stops. Start a new gateway with a fresh token to continue.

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

The [HTTP contract](packages/server/contract.blood) exposes six routes. Successful
writes return the latest event number. Use that number to follow new events.

| Request | Purpose |
| --- | --- |
| `GET /status` | Read the agent state and active turn number, if any. |
| `POST /turns` | Send `{"prompt":"Read README.md"}` with an optional first-turn `outputPrompt`. |
| `POST /turns/{turn}/cancel` | Stop the turn identified by its start event number. |
| `GET /events/{after}` | Read all events after a cursor, starting at zero. |
| `GET /permissions` | Read open permission requests. |
| `POST /permissions/{request}` | Select an offered option, for example `{"option":"once"}`. |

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
Start each server with a fresh token
and discard old turn numbers, request numbers and cursors. Restarting the
gateway creates a fresh thread.
Other harnesses, persistence and tool-based results are still
[design ideas](docs/brainstorm.md).
