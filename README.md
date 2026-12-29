# Agent Manager

**Talk to your PC and to your AI agents, and let them talk back.** Agent Manager is a small Windows tray app. It types what you say, reads text out loud, and gives AI agents such as Claude Code or Codex one place to reach you: a voice, a small reply window, and a window for their questions, lists and plans.

Speech runs on your own PC with free models. No account is needed, and no graphics card.

![A question of an agent, with buttons](docs/pictures/reply.png)

## What it does

| You want to | What happens |
| --- | --- |
| **Dictate** | Press a button, speak, press it again. Your words are typed where your cursor is, in any program. |
| **Ask your agent something** | A second button records a request. It is not typed: it goes to the program that listens, such as an AI agent. |
| **Hear the answer** | Any program on the PC sends a text, and it is read out loud, shown in a small window, or both. |
| **Decide for your agents** | An agent sends several questions, a list, a report or a plan. You answer with yes, no, an option or your own words, leave notes on any part of a text, and approve a plan. Every request shows which workspace and session asks. Nothing counts as yes until you send it. |

![The review window with three questions of an agent](docs/pictures/review.png)

Also there, and off until you switch them on: [starting a request with a word](docs/always-listening.md) instead of a button, and [sending the last moments of a conversation](docs/last-two-minutes.md) to your agent.

## How it works

```mermaid
flowchart TB
    you(["You"])
    app["<b>Agent Manager</b><br/>on your PC"]
    any["Any program<br/>(mail, editor, browser)"]
    agent["Your AI agent<br/>(Claude Code, Codex, ...)"]

    you -- "speak" --> app
    app -- "types your words" --> any
    app -- "your request, as text" --> agent
    agent -- "an answer to read out" --> app
    agent -- "questions, lists, plans" --> app
    app -- "voice, windows, buttons" --> you
```

1. A local speech model turns your voice into text. Another one turns text into a voice.
2. Programs connect over a small web address that only your own PC can reach (`http://127.0.0.1:47800`), with a key.
3. Agent Manager contains **no AI agent**. It is the ears, the mouth and the desk. The thinking is done by the agent you connect. Dictation and reading out loud work without one.

## What you need

| | |
| --- | --- |
| **Windows 10 or 11** | It does not run on macOS or Linux. |
| **A microphone** | For hearing you. The voice and the windows work without one. |
| **[uv](https://docs.astral.sh/uv/) and [Git](https://git-scm.com/)** | `winget install astral-sh.uv` and `winget install Git.Git`. uv also gets the right Python (3.11 or newer) if you have none. |
| **About 1.5 GB of disk** | For the program and the three small starter models. All models together take more than 10 GB. |
| **A graphics card** | **Not needed.** An NVIDIA card with 4 GB or more allows some better models, such as Whisper. |

## Let your AI agent install it

Paste this into Claude Code, Codex or another coding agent that can run commands on your PC:

```text
Install "Agent Manager" on this Windows PC and check that it works.
It is a tray app for dictation, for a voice that reads text out loud, and for questions of AI agents.
Repository: https://github.com/RayanYousef/agent-manager

RULES
- Ask me before you install a program, before each download over 100 MB (say what it is and how big),
  and before you change anything outside the project folder.
- Never show or save the key "speak_key" from settings.json. Use it only inside your commands.
- When something fails, tell me in plain words what happened, what it means and what you suggest. After the first
  start, look in %LOCALAPPDATA%\voice-hub\app.log first. Do not run the app as administrator, and do not switch
  off virus protection. When an installer asks for administrator rights, I decide.

STEPS
1. Look whether it is here already: does http://127.0.0.1:47800 answer, or does the folder
   %LOCALAPPDATA%\voice-hub exist? Then stop and ask me what to do. Go on only when I have quit the other copy,
   and keep its settings.
2. Check: Windows 10 or 11, "git --version", "uv --version", 2 GB of free disk. Offer to install what is missing
   with winget. A new program is often found only in a new shell.
3. Ask me for a folder. Clone the repository there and read its README.md. "uv sync" downloads about 150 MB into
   the project folder: ask me, then run it.
4. Run "uv run python tools/get_starter_models.py --list". Tell me what it wants to download and ask me.
   After my yes, run it without --list. It takes some minutes and goes on where it stopped.
5. Test hearing without my microphone:
   uv run python tests/check_transcriber.py models/speech-to-text/sensevoice-onnx/test_wavs/en.wav
   It must print an English sentence. One wrong word is normal.
6. Before the first start, tell me what the app changes on my PC (README, "What it changes on your PC"). Ask whether
   my mouse has two side buttons and whether they may stop going Back and Forward. If not, I pick keys in the
   window right after the start, under Talking.
7. Start it with ".venv/Scripts/python.exe tools/restart.py", so that it keeps running after your session ends.
8. Check it as in the README, "Check that it works", in PowerShell: the status, then a sound file made from a
   sentence. Delete that file again. Ask me before you play a sound.
9. Let me try it: I open a text editor, press the dictation button, speak and press it again.
10. Ask me whether you should be able to reach me through it. If yes, add the block from the README, "Connect your AI
    agent", to your instructions file: ask me whether to the one for all projects or for one, and put the real folder
    in place of <folder>.
At the end, tell me in a few sentences what works, what does not, and how I quit the app. Say too that my own spoken
requests reach an agent only with a separate listener (README, "Talking to an agent").
```

The agent asks before large downloads and explains errors. Read what it wants to do before you agree, as always.

## Install it yourself

Open PowerShell in the folder where you want it:

```powershell
git clone https://github.com/RayanYousef/agent-manager.git
cd agent-manager
uv sync                                            # the program's parts, about 150 MB, into .venv
uv run python tools\get_starter_models.py          # three models, 514 MB: hearing and one voice
.\start-voice-hub.cmd                              # start it, with the window
```

`uv sync` takes the exact versions in `uv.lock`. Keep them: `sherpa-onnx` 2 cannot pronounce text for the voice Kokoro.

The repository has no models in it, because they are large. The starter models are SenseVoice (hearing, quick, English and four Asian languages), Silero (finds where speech begins) and Kokoro (the voice). Better and other ones, also for Arabic, are in [docs/models.md](docs/models.md), with their size, source and licence.

![The main window](docs/pictures/home.png)

### Check that it works

Hearing, without a microphone:

```powershell
uv run python tests/check_transcriber.py models/speech-to-text/sensevoice-onnx/test_wavs/en.wav
```

It prints an English sentence; one wrong word is normal. Then the running app. This makes a sound file and plays nothing:

```powershell
$key = (Get-Content "$env:LOCALAPPDATA\voice-hub\settings.json" | ConvertFrom-Json).speak_key
Invoke-RestMethod http://127.0.0.1:47800/status -Headers @{ 'X-Voice-Key' = $key }
Invoke-RestMethod http://127.0.0.1:47800/synthesize -Method Post -Headers @{ 'X-Voice-Key' = $key } `
  -ContentType 'application/json' -Body (@{ text = 'Hello from Agent Manager.'; save_to = "$env:TEMP\hello.wav" } | ConvertTo-Json)
```

Use `/speak` instead of `/synthesize`, with only `text`, and you hear it.

### Start it with Windows, and quit it

- It sits in the tray, next to the clock, as a blue microphone. Double-click it to open the window. Closing the window keeps it running. **To quit, right-click the icon and choose Quit.** Ended in any other way, it starts again by itself, at most three times in ten minutes (Setup, Finding problems).
- **With Windows:** press `Win+R`, type `shell:startup`, and put a shortcut to `start-voice-hub.cmd --tray` in that folder.
- **To see errors:** `uv run python app.py` in a console, or `%LOCALAPPDATA%\voice-hub\app.log`.

## What it changes on your PC

While it runs. Each of these is a switch in the window.

- **The two side buttons of the mouse** (Mouse 5 for dictation, Mouse 4 for a request) no longer go Back and Forward. Pick a key or another button under **Talking** when you have none or need them.
- **The microphone's volume** in Windows is set to 100% and held there.
- **While you record**, music and videos pause and other sound is muted. **While the voice talks**, other programs get quieter.
- **The clipboard** gets the whole text after a dictation. A request never touches it.
- **It starts again by itself** when it ended without **Quit**, for example after a crash.

It does not need administrator rights. Settings and logs are in `%LOCALAPPDATA%\voice-hub`. To remove it, choose Quit and delete that folder and the project folder. If you made them: also the shortcut in the Startup folder, the block in your agent's instructions, and the Groq key (`voice-hub/groq`) in the Windows Credential Manager.

## How to use it

| Action | Result |
| --- | --- |
| **Dictation button** (Mouse 5), speak, press it again | The text is typed at the cursor. |
| **Request button** (Mouse 4), speak, press it again | The text goes to the program that listens. |
| **Escape** while recording | Cancels. Nothing is typed, copied or sent. |
| **Escape** while the voice talks | Stops the voice. |
| Click the **round sign** at the edge of the screen | Opens what waits for you: requests, questions, and what you missed while you were away. A right-click hides it. |

One session has one card: its questions and its requests stand together, and a newer version takes the place of the older one. Every card has three quiet ways out. None of them is an answer:

- **Later** closes it, and it comes up again at the time you choose.
- **Set aside** puts it at the bottom of the list for 30 days.
- **Dismiss** hides it for good. Nobody gets a message, so it costs nothing. An agent that looks sees only that you dismissed it: neither yes nor no.

| Page of the window | What is there |
| --- | --- |
| Home | Status, the daily settings, what you said |
| Talking | The buttons, always listening, talk memory, other sound while you record, microphone, words to expect |
| Replies | Spoken or shown, how large the reply window is, the character or the voice wave |
| Models | Speech to text and text to speech, each model with its own settings, and what takes over when one fails |
| Setup | The key for Groq, other programs, finding problems |

## Connect your AI agent

Every program on the PC can connect. It sends the key from `%LOCALAPPDATA%\voice-hub\settings.json` (`speak_key`) in the header `X-Voice-Key`. The whole format is in **[docs/api.md](docs/api.md)**.

### Claude Code, Codex and other coding agents

Put this into the agent's instructions file (`CLAUDE.md` or `AGENTS.md`), with your own folder in it. From then on it can speak to you and ask you:

```markdown
## Reaching me through Agent Manager

It runs on this PC at http://127.0.0.1:47800. The key is `speak_key` in %LOCALAPPDATA%\voice-hub\settings.json:
send it in the header X-Voice-Key and never print it. If nothing answers there, just write in the chat.
Send JSON as UTF-8. The full format is in <folder>\docs\api.md.

- **Tell me something short,** such as that a long task is done:
  POST /speak {"text": "The tests pass.", "task": "<project>"}. One or two sentences, no code, no lists.
- **Ask me several things, or show me a plan:** POST /reviews with
  {"from": {"name": "<you>", "place": "<project>"}, "title": "...", "items": [{"id": "a", "kind": "yes-no", "text": "..."}]}
  or, for a plan, "document": "<Markdown>", "plan": true. Then GET /reviews/<id>?wait=50, again while it says "waiting".
  To correct it, PUT the whole request to /reviews/<id>. When it is no longer needed: DELETE /reviews/<id>.
- What I leave open is never a yes. "set-aside" means that I may still answer. "removed" means that I dismissed it:
  neither a yes nor a no, so do not ask again.
```

### Talking to an agent

To *give* an agent orders with your voice, something has to pass your request on to it: a small program that listens to `GET /events` and starts the agent with the text. That program is **not** part of this repository.

- **DeepSeek Harness:** its voice-assistant plugin does this and more. It finds Agent Manager by itself.
- **Any other agent:** [docs/voice-agent.md](docs/voice-agent.md) explains how to build it, from a few lines to a full voice manager, with [example files](examples/voice-agent).

## Privacy

- **Nothing leaves your PC** with the local models. Agent Manager sends no statistics.
- **With a Groq model**, if you choose one and enter a key, your recordings or texts go to Groq. The key is in the Windows Credential Manager, never in a file.
- **What you say to an agent** goes to that agent and its model provider.
- **What started a request** is a list on your PC, only filled while you use *Always listening* or the request button. It holds the texts you sent and two seconds of your own word, for 14 days, and the text of a request that was held back for 3 days. You can delete it, and switch the sounds off.
- **Your last recording** is kept as one file on your PC, to find problems. Turn it off under Setup, Finding problems.
- The web address answers only programs on your own PC that have the key, and refuses web pages.

## Limits

- Windows only, and no installer yet. The plan is in [docs/sharing-plan.md](docs/sharing-plan.md).
- It was built for one person and tested on few PCs. Expect rough edges, and please [report them](https://github.com/RayanYousef/agent-manager/issues).
- The window is in English. Which languages it hears depends on the model. SenseVoice and Parakeet do not know Arabic; Cohere Transcribe, TinyASR and Whisper do.
- It cannot type into programs that run as administrator.
- Speech models make mistakes, above all with names, noise and accents. A better model or *Words to expect* helps.
- An answer in the review window does nothing by itself: what happens next is up to the agent that asked.

## When something does not work

| Problem | What to do |
| --- | --- |
| Nothing happens when I start it | Look for the blue microphone among the hidden tray icons. Then run `uv run python app.py` in a console to see the error. Make sure that `uv sync` ran. |
| "Agent Manager is already running" | The same: it is in the tray. |
| No speech model in the list | Run `uv run python tools\get_starter_models.py`, then restart the app. For others, compare the folders with [docs/models.md](docs/models.md). |
| No voice | The same command gets Kokoro. The voices built into Windows work too. |
| It hears nothing | Talking, Microphone: is the right one chosen? Windows Settings, Privacy, Microphone: may desktop apps use it? |
| Whisper or OmniVoice does not start | They need an NVIDIA card. Look at the Models page and in `whisper.log` or `omnivoice.log`. |
| A program gets `401` | The header `X-Voice-Key` is missing or wrong. |
| A web page gets `403` | On purpose: web pages may not use it. |
| Names are spelled wrong | Add them under Talking, *Words to expect*. SenseVoice and the Cohere models cannot take words. |

## The old name

Agent Manager was called **Voice Hub**. That name still stands in technical places, because programs depend on them: the start file `start-voice-hub.cmd`, the folder `%LOCALAPPDATA%\voice-hub`, the header `X-Voice-Key`, the log, and the code. It is the same app.

## For developers

- [AGENTS.md](AGENTS.md): how the code is built, for people and coding agents that change it.
- Tests: `uv run python tests/run.py`. It gives every file a process of its own. They need no microphone and make no sound.
- [design/design-spec.md](design/design-spec.md): colours, sizes and behaviour of the windows.

## Licence

The code is under the [MIT licence](LICENSE). The models and helper programs you download have their own licences, listed in [docs/models.md](docs/models.md). Check them before you share or sell something built with them.
