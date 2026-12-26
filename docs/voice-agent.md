# Build your own voice agent

Agent Manager was built to be the **ears and mouth** of a voice agent in **DeepSeek Harness (DSH)**. DSH's voice-assistant plugin and its **voice manager** agent are the **brain**: they decide what to do and start and drive coding-agent sessions. This page explains how the pieces fit, gives a ready example agent folder, and says what you need to build if you do not use DSH.

## The pieces

```
 you speak ──► Agent Manager ──(GET /events: speech.finished, shortcut "assistant")──► voice-assistant plugin (DSH)
                  ▲                                                                           │
                  │                                                                           ▼
                  │                                                             voice manager agent (its lasting chat)
                  │                                                             reads AGENTS.md + memory + <voice-context>
                  │                                                                           │
                  │                                                       tools: voice_sessions, voice_speak
                  │                                                                           │
                  │                                                         ┌─────────────────┴──────────────────┐
                  │                                                         ▼                                    ▼
                  └───────────────(POST /speak: the reply)─────────  answers itself              starts / messages ordinary
                                                                                                 sessions in your workspaces
                                                                                                 (they work silently)
```

| Part | Job | Where |
| --- | --- | --- |
| **Agent Manager** (this repo) | Hears and speaks. The request shortcut (default Mouse 4) records a request that is not typed. Sends events; says text it receives. | This repository |
| **Agent Manager API** | `GET /events` streams `speech.finished` with the text. `POST /speak` says a reply. `POST /stop` stops the voice. | [api.md](api.md) |
| **Voice-assistant plugin** | A DSH plugin. Listens to Agent Manager, sends each request to the manager's chat with fresh facts in front, speaks the reply, watches handed-out work. | Part of DSH, not of this repo |
| **Voice manager agent** | An agent folder with instructions (`AGENTS.md`), a personality (`identity.md`), a memory (`memory.md`) and settings (`agent.json`). It runs as one lasting chat. | `dsh-voice-agents\<name>\` in your user folder |
| **Shared memory** | A folder of fact pages and notes that every voice agent reads and writes. | `dsh-voice-agents\shared-memory\` |
| **Worker sessions** | Ordinary coding-agent sessions in your workspaces. The manager starts or messages them; they do the real work and stay visible, so you can continue them by hand. | Your harness |

Agent Manager belongs to no harness. It only knows its own local API. Everything below the "brain" line can be replaced.

## How one request flows

1. You press the request shortcut, speak, and press it again.
2. Agent Manager sends `speech.finished` with `shortcut: "assistant"` and your text on `GET /events`.
3. The plugin checks for **instant commands** first, matched as whole sentences by plain code, with no model: "stop talking" (calls `POST /stop`), "say that again", "cancel that", "start over".
4. Anything else goes to the manager's **lasting chat**, with a `<voice-context>` block in front: the 10 most recent sessions, sessions working or waiting for you, the session discussed last, open tasks and your workspaces. Between full lists, only a `<voice-context-update>` with what changed is sent.
5. The manager answers simple questions itself. For real work it calls `voice_sessions` with `start` (a new session in a workspace) or `send` (a message to an existing session), tells you in one sentence where it sent the work, and ends its turn. It never waits for the session.
6. The plugin speaks the final reply with `POST /speak`. While you are recording it holds the speech and says it after.
7. A **task watch** follows every handed-out session in the background. When one finishes, fails or needs you (a permission or a question), the manager gets a message starting with `[Task news` and tells you in a sentence, or replies `SILENT`.
8. The list of handed-out work is kept in `voice-tasks.json`, outside the chat, so "what happened with yesterday's tasks?" works after a restart.

## The manager's tools

| Tool | Actions |
| --- | --- |
| `voice_sessions` | `workspaces`, `list`, `search`, `read`, `start` (workspace, message, title, model, preset), `send`, `status`, `stop`, `delete` (archive), `restore`, `rename`, `model` |
| `voice_speak` | Say one short sentence now, in the middle of a long turn ("I'll ask the website session to fix that."). |

Only the manager's own chat may call them. A call from any other chat is refused.

## The agent folder

A ready, generic example is in [`examples/voice-agent`](../examples/voice-agent). Copy it to `%USERPROFILE%\dsh-voice-agents\` (the plugin's default `agentsDir`) and change it.

```
dsh-voice-agents/
├─ general-agent/            one folder per agent; the first by name is the manager
│  ├─ agent.json             name, role, voice, model, preset, access, extra folders   (you)
│  ├─ identity.md            character and rules, in your words                         (you)
│  ├─ memory.md              lasting facts the agent learned, one line each             (the agent)
│  ├─ AGENTS.md              its full instructions                                      (generated by the plugin)
│  ├─ CLAUDE.md              "@AGENTS.md", so Claude-based agents read the same file   (generated)
│  └─ chat.json              the id of its lasting chat                                 (the plugin)
├─ shared-memory/
│  ├─ AGENTS.md              rules for reading and writing the memory
│  ├─ index.md               the entry point: one line per page (generated)
│  ├─ facts/                 lasting truths, one topic per page, with a frontmatter block
│  └─ notes/                 messages from one agent to another, marked handled when done
└─ voice-tasks.json          work handed to sessions and the session discussed last    (the plugin)
```

`agent.json`:

```json
{
  "name": "general-agent",
  "description": "You handle everything the user asks for.",
  "extraFolders": [],
  "access": "own-folders",
  "voice": "Kokoro: Heart (female, American)",
  "preset": "standard"
}
```

- `access` is `own-folders` (its folder, the shared memory and `extraFolders`) or `whole-pc`. It is written into the instructions; the real limit is the chat's permission mode.
- `voice` is a name from Agent Manager's `GET /voices`. If Agent Manager refuses it, the default voice is used.
- In DSH you edit all of this on the **Voice manager** page (sidebar, under Plugins). The plugin then writes `AGENTS.md` again from `agent.json` and `identity.md`. Do not edit the generated `AGENTS.md` by hand in DSH; the [example AGENTS.md](../examples/voice-agent/general-agent/AGENTS.md) shows what it contains.

### Rules that make a voice manager work well

These are in the example `AGENTS.md`. Keep them if you write your own.

- **Spoken answers:** one to three short sentences, for the ear. No lists, tables, code, links, ids or file paths. The result first.
- **Hand out, do not wait:** real work goes to a session with a message that stands on its own (goal, details, what "done" means). Then end the turn.
- **Ask before anything hard to undo:** deleting, sending to other people, spending money.
- **Look before you ask:** use the context and `search` or `read` first; then ask one short question.
- **Talking about an idea is not permission to build it.**
- **Memory:** a lasting preference goes into `memory.md` in the same turn; a fact for every agent goes into the shared memory.
- **Never put passwords, keys or tokens** in memory files.

## Setting it up with DeepSeek Harness

1. Install and run Agent Manager. Set the request shortcut under Talking (default Mouse 4).
2. In DSH, enable the **voice-assistant** plugin. It finds Agent Manager by itself: it reads `speak_port` and `speak_key` from `%LOCALAPPDATA%\voice-hub\settings.json` and reconnects when Agent Manager restarts.
3. Open **Voice manager** in the sidebar and create the manager, or copy the example folder into `%USERPROFILE%\dsh-voice-agents\` first.
4. Press the request shortcut and say "What sessions are running?".

Plugin settings (all optional): `agentsDir`, `manager` (which agent is the manager), `timeoutSeconds` (300), `recentSessions` (10), `stillWorkingSeconds` (30; time between "Still working on it." sentences), `noteDays` (30; when handled notes are archived).

## Without DeepSeek Harness (for example, T3 Code directly)

The voice-assistant plugin is part of DSH. **If you use T3 Code, Claude Code, Codex or another harness directly, you need to build the "brain" part yourself.** Agent Manager's side does not change. Here is what to replicate, from smallest to fullest:

1. **A listener.** A small script or service that keeps `GET /events` open (with the `X-Voice-Key` header) and acts on `speech.finished` where `shortcut == "assistant"` and `text` is not empty. The Python example in [api.md](api.md) is a full listener. Instead of listening, you can set **Setup → Other programs → Send requests to** (`send_to`) to an address of yours, and Agent Manager will post each request there.
2. **Instant commands.** Match "stop talking", "say that again", "cancel that" and "start over" in plain code before any model, so they work while the agent is busy. "Stop talking" is `POST /stop`.
3. **One lasting agent chat.** Send each request to the same chat of your harness (keep its id in a file such as `chat.json`), with the agent folder as its working folder, so it reads `AGENTS.md` (or `CLAUDE.md`) and `memory.md`. With a CLI agent this can be as simple as `claude -p --resume <id> "<request>"` or `codex exec resume <id> "<request>"`, run from the agent folder.
4. **Speak the reply.** Strip Markdown, code and links from the final answer, then `POST /speak` with `{"text": ..., "interrupt": false, "voice": ...}`. Hold it while a recording is running (`listening.started` until `speech.finished` or `speech.cancelled`).
5. **Session tools (to hand work out).** Give the agent tools, for example as an MCP server, that list, read, start and message the sessions of your harness. In T3 Code, use whatever API, CLI or MCP tools your setup offers to create threads and send messages. Refuse these tools from any chat but the manager's.
6. **Context in front of each request.** Add a short block listing recent and busy sessions, open tasks and workspaces, so the agent can pick the right place without a tool call.
7. **A task list and a watch.** Store each handed-out request with its session id in a file like [`voice-tasks.example.json`](../examples/voice-agent/voice-tasks.example.json). Watch those sessions, and when one finishes, fails or waits for you, send the agent a `[Task news ...]` message so it can tell you.
8. **"Still working" and first words.** Say "On it." when a request arrives and something short every 30 seconds during a long turn, so silence does not feel broken.

Steps 1 to 4 give you a voice chat with one agent. Steps 5 to 8 turn it into a voice manager that runs your other sessions.

## Safety notes

- The API only listens on `127.0.0.1`, needs the key, and refuses requests from web pages. Do not expose it to the network.
- Anything you say with the request shortcut is sent to the agent and its model provider. Use the dictation shortcut for private text.
- A voice agent with `whole-pc` access and a permissive mode can do anything your user account can. Start with `own-folders` and a careful permission mode.
