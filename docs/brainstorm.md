# ODST

Lightweight multi-harness orchestration, written in [Blood](https://blood-lang.org/).

ODST is an experiment in building a small, long-running server in Blood.
How little does a client need to know to be useful?

Imagine starting a fix from the terminal, closing the laptop, and answering one
question from your phone. Later, you open a desktop client straight to the diff
and the test results. All three clients are looking at the same thread.

## One machine, many clients

Start with one person and one always-on machine. Borrow [Meh's gateway model](https://meh.tools/docs/gateway/)
and run the worker on that same machine. It holds the checkouts, agent credentials
and thread history, and keeps the agent processes alive when clients disconnect.

```text
Terminal ─┐                    ┌─ OpenCode
Phone    ─┼─ ODST gateway ─────┼─ Claude Code
Desktop  ─┘     (Blood)        └─ Codex
```

Aim for one ODST executable with local storage. Clients talk to the gateway
through a small API. Bind it to loopback and use [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)
for private HTTPS, with access restricted to the intended user.

Start with [OpenCode's Agent Client Protocol (ACP) support](https://opencode.ai/docs/cli/acp/).
The gateway can launch `opencode acp` and exchange structured messages over
standard input and output. Try the [Claude Code](https://github.com/agentclientprotocol/claude-agent-acp)
and [Codex](https://github.com/agentclientprotocol/codex-acp) adapters next.
Keep harness-specific behavior behind that boundary so clients can stay small.

## The domain

| Term | Meaning |
| --- | --- |
| Project | A collection of related threads. |
| Thread | A piece of work and its history. It keeps its identity across devices, turns and changes of harness. |
| Turn | One instruction and the agent activity that follows until it finishes or stops. A thread can take many turns. |
| Session | The context a harness keeps to continue a conversation. A thread can outlive a session. |
| Result | A standing instruction for what to deliver whenever the agent finishes a unit of work. |
| Output | What the agent actually delivers. Start with plain text. |
| Event | Something the gateway observed, such as a turn starting, a permission request arriving or an answer being accepted. |

## Set the result once

The task tells the agent what to do. The result tells it how to answer.
At thread creation, use the user's output prompt if they supplied one.
The contract below is pseudocode.

```text
Result {
  instruction: string
  tool?: string
}

result = {
  instruction: user.outputPrompt ?? 'reply when finished'
}
```

Include this in the initial agent context.

> Whenever you finish a unit of work, follow this instruction.
>
> {result.instruction}

The agent judges when it has finished a unit of work. A clarification or a
progress update can end a turn without completing the request. No need to
repeat the instruction on every message. If a fresh session takes over, carry
the instruction across with the thread context.

For example, set the result to “Summarize the outcome in one sentence.” Ask
why a build failed. The agent can ask which build, then give a one-sentence
diagnosis. Ask it to fix the build in the same thread and the same instruction
applies again when the fix is verified.

Text needs no special tool call. Later, a result could name a delivery tool.

```text
{
  instruction: "When finished, send a short summary with a link to the diff.",
  tool: "notify_email"
}
```

## Proposed code layout

Someone reviewing the design should be able to read just the contracts.
An agent working on an implementation should be able to tell from the
contract which behavior must stay the same.

```text
packages/
  core/
    domains/
      harness/
        contract.blood
        impl.blood
        opencode.blood
      result/
        contract.blood
        impl.blood
      thread/
        contract.blood
        impl.blood
        event/
          contract.blood
          impl.blood
        permission/
          contract.blood
          impl.blood
    lib/
      json_stream.blood
  server/
    contract.blood
    impl.blood
    main.blood
  cli/
    contract.blood
    impl.blood
    gateway.blood
    transport.blood
    events.blood
    permission.blood
    terminal.blood
    main.blood
```

- **Core** owns orchestration, harness processes and the domain rules. Each
  `contract.blood` describes the types, operations and failures a reader needs
  to know. Its sibling `impl.blood` implements those rules. Reusable code goes in `lib/`.
- **Server** translates between HTTP and the core engine. It handles bearer
  authentication, request parsing, response serialization and status codes.
- **Clients** each have a package and use the public HTTP API. The Blood CLI
  reuses core's event and status types. A client that only answers pending
  questions can skip the rest of the transcript.

## First experiment

1. Start a real OpenCode thread in a local checkout from a tiny client. Give
   it a custom text result and stream the response.
2. Close the client mid-turn. Connect a second client, catch up on the same
   thread and answer a pending permission request.
3. Reconnect the first client. Both should see the same answer and output.
   A stale second answer must never reach the agent.
4. Send a follow-up and check that the original result instruction still applies.

Try numbering events within a thread so a returning client can ask for
everything since its last event. Give each permission request its own ID so
the gateway can reject a late answer even if another request is open.
Recovering an interrupted agent after a server restart is a separate experiment.

## Ideas to try later

### What needs me?

Combine [T3 Code's thread navigation](https://t3.codes/docs/thread-sidebar)
and [per-turn diffs](https://t3.codes/docs/diffs) with
[Capy's distinction between activity and attention](https://docs.capy.ai/threads).
A thread can be waiting on CI and still need a decision. A client could show
only decisions, only previews, or everything that changed since the last visit.

### Captains and a mega captain

Try giving an ordinary thread the ability to coordinate other threads. A
[captain](https://docs.capy.ai/captains) could maintain a project plan, delegate
work and collect outputs. A mega captain could follow several projects and
surface decisions that cut across them. Pausing it should leave the projects
running. Give agents access to the same operations as human clients, scoped
to what they have permission to do.

When an agent spots an unrelated problem, it could leave a suggestion with
evidence and get back to its task. A captain could group duplicates into a
short backlog for the user to review.

### Let agents sleep

Borrow [Meh's approach to waiting](https://meh.tools/docs/agent-tools/).
An agent declares what it needs and ends its turn. The gateway can ignore an
event, save it for the next turn or wake the agent. If the API contract changes,
the web and mobile threads could both hear about it, even if different captains
manage them.

### Outputs and notifications

Tools like `commit`, `push` and `render_html` could leave a commit, a remote
revision or a preview attached to the thread. A preview becoming available
could update the desktop, wake a reviewer and trigger a Slack alert.

Keep notification preferences independent of the requested result. A user
could choose email, Slack, WhatsApp or a webhook for particular events. The
gateway owns destinations and credentials. If delivery fails, retry the alert
without rerunning the agent or repeating the push.

### Parallel work

Explore [Conductor's workspace model](https://www.conductor.build/docs/concepts/parallel-agents).
A reviewer may need the implementer's checkout. Independent fixes may need
separate worktrees. Try comparing two harnesses on the same task by putting
their diffs, previews and test results side by side.
