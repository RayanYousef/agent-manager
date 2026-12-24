# Voice Hub local API

For programs and AI agents on the same PC. Nothing here is reachable from another machine.

## Basics

- **Base address:** `http://127.0.0.1:47800`. The port is `speak_port` in the settings file.
- **Key:** send the header `X-Voice-Key: <key>` with every request. The key is `speak_key` in `%LOCALAPPDATA%\voice-hub\settings.json`. The window can copy it: Connections tab, "Copy the secret key".
- **Bodies** are JSON, UTF-8.
- **Errors** are JSON: `{"error": "what went wrong"}`.

| Status | Meaning |
| --- | --- |
| 200 | Done. |
| 400 | The request body is wrong. The message says how to fix it. |
| 401 | The key is missing or wrong. |
| 403 | The request came from a web page (it had an `Origin` header). |
| 404 | Unknown address. |
| 500 | Making the sound failed. See `app.log`. |
| 503 | No voice is installed. |

Read the key in PowerShell:

```powershell
$key = (Get-Content "$env:LOCALAPPDATA\voice-hub\settings.json" | ConvertFrom-Json).speak_key
```

## Recording and playback events

### GET /events

A live stream in the server-sent events format. Keep the connection open. One message arrives per event:

```
event: speech.finished
data: {"event": "speech.finished", "time": 1765262400.1, "shortcut": "assistant", "text": "Start my Hubstaff timer."}
```

A comment line (`: still here`) arrives every 15 seconds to keep the connection alive.

| Event | Sent when | Extra fields |
| --- | --- | --- |
| `listening.started` | A recording begins. | `shortcut` |
| `speech.sentence` | One sentence is finished, during the recording. | `shortcut`, `text` |
| `speech.finished` | The recording stopped and its transcript is ready, or a message was typed in the assistant window. | `shortcut`, `text` (the whole recording, or empty if nothing was said), `input` (`spoken` or `typed`: typed text is spelled as meant) |
| `speech.cancelled` | The owner pressed Escape or the recording was too short. This ends the recording. | `shortcut` |
| `speaking.started` | The first audio for a request starts playing. | `speech_id`, `voice` |
| `speaking.finished` | Playback for that request ends. | `speech_id`, `voice`, `status` |
| `assistant.action` | The owner pressed a button in the assistant window. | `action` and more, see [the assistant window](#the-assistant-window) |

`shortcut` says which button was used:

- `dictate`: Mouse 5. The text was also typed at the owner's cursor. Usually ignore these.
- `assistant`: Mouse 4. The text was not typed. It is a request meant for a program.

A listener for requests should act on `speech.finished` with `shortcut` equal to `assistant` and a non-empty `text`.

The `speech_id` matches the ID returned by `POST /speak`. Each request that starts playing emits one start and one finish, even if its text has several sentences. The Speaking tab's voice test also emits both events. A request that is dropped from the queue or fails before playback emits neither.

Playback ends with one of these statuses.

- `completed` means the audio device finished playing the request.
- `interrupted` means playback was cut off by `POST /stop`, an interrupting speech request, or the start of a recording.
- `failed` means synthesis or audio output failed after the request started playing. See the app log for details.

```python
import json, urllib.request

request = urllib.request.Request("http://127.0.0.1:47800/events", headers={"X-Voice-Key": KEY})
with urllib.request.urlopen(request) as stream:
    for line in stream:
        line = line.decode("utf-8").strip()
        if line.startswith("data:"):
            event = json.loads(line[5:])
            if event["event"] == "speech.finished" and event["shortcut"] == "assistant" and event["text"]:
                handle(event["text"])
```

### Being called instead of listening

Set `send_to` in the settings (Connections tab) to a web address. Voice Hub then sends each finished Mouse 4 request there:

```
POST <send_to>
Content-Type: application/json
X-Voice-Key: <the same key>

{"event": "speech.finished", "time": 1765262400.1, "shortcut": "assistant", "text": "Start my Hubstaff timer.", "input": "spoken"}
```

- Check `X-Voice-Key` to be sure the call comes from Voice Hub.
- Answer with any 2xx status within 10 seconds. Do slow work after answering.
- If the call fails, the owner sees "Your request was not delivered" in the window. It is not retried.
- Dictation (Mouse 5) is never sent to this address.

## Speaking

### POST /speak

Says a text through the speakers. Returns at once; the speech plays in the background.

```json
{"text": "The timer is running.", "interrupt": false, "voice": "Kokoro: Heart (American, female)", "speed": 1.1}
```

- Set `interrupt` to `true` to cut off current speech, clear the queue and speak this request first. The default is `false`.
- Supply a `voice` name from `GET /voices` to choose a voice for this request. An unknown name returns HTTP 400.
- When the owner has switched on "Read Arabic text with an Arabic voice", Arabic text is read by that voice, whatever `voice` says. The same goes for `POST /synthesize`.
- Supply a positive `speed` multiplier for this request. A value of 1.0 is normal speed, just like in `POST /synthesize`.
- Optional, for the assistant window: `task` (the name of the task this is about), `mood` (the face while it is spoken, one of the moods below) and `message_id` (the same id as in the `messages` of the board, so the reply is not shown twice).
- Each omitted option uses the corresponding setting in the window.
- The response is `{"ok": true, "sentences": 1, "speech_id": "<id>"}`. It confirms the request was accepted. Use the matching events to track playback.

Starting a recording stops current speech and clears the queue. A new call to `/speak` during a recording can start playback immediately, and the audio may be muted by the recording settings. Hold replies on the caller's side until `speech.finished` or `speech.cancelled`.

```powershell
Invoke-RestMethod http://127.0.0.1:47800/speak -Method Post -Headers @{ 'X-Voice-Key' = $key } `
  -ContentType 'application/json' -Body '{"text": "The timer is running."}'
```

### POST /stop

Stops speaking and clears the queue. The body may be `{}`. Answer: `{"ok": true}`.

### POST /synthesize

Turns a text into a sound file without playing it.

```json
{"text": "Welcome to the show.", "format": "mp3", "voice": "Kokoro: Heart (American, female)", "speed": 1.0}
```

| Field | Required | Meaning |
| --- | --- | --- |
| `text` | yes | The text to speak. |
| `format` | no | `wav` (default), `mp3`, `ogg`, `webm`, `m4a` or `flac`. All but `wav` need `ffmpeg` on the PATH. |
| `voice` | no | A name from `GET /voices`. Default: the voice chosen in the window. |
| `speed` | no | 1.0 is normal. Default: the speed chosen in the window. |
| `save_to` | no | A file path. The file is written there and the answer is JSON. |

- Without `save_to`, the answer body is the sound file itself. The header `X-Voice-Seconds` gives its length.
- With `save_to`, the answer is `{"ok": true, "path": "...", "seconds": 2.7, "bytes": 43437}`.
- The request waits until the sound is ready. Allow about half the speech length with Kokoro, far less with Windows voices, and about the full speech length with OmniVoice.

```powershell
Invoke-WebRequest http://127.0.0.1:47800/synthesize -Method Post -Headers @{ 'X-Voice-Key' = $key } `
  -ContentType 'application/json' -Body '{"text": "Welcome to the show.", "format": "mp3"}' -OutFile welcome.mp3
```

### GET /voices

```json
{"selected": "Kokoro: Fable (British, male)", "voices": ["Kokoro: Heart (American, female)", "Windows: David (en-US)", "OmniVoice: Female, American"]}
```

A voice name is `<source>: <voice>`. The sources:

| Source | Speed | Notes |
| --- | --- | --- |
| `Kokoro` | About 2 times faster than the speech plays. | 28 English voices. Runs on the processor. The everyday choice. |
| `Supertonic (Arabic)` | About 3 to 4 times faster than the speech plays. | 5 male and 5 female voices for Arabic, also with English words in it. Runs on the processor. |
| `Windows` | Almost instant. | The voices built into Windows. They sound the most like a machine. |
| `OmniVoice` | About as fast as the speech plays. | The most natural. Needs almost all of a 4 GB graphics card and about 30 seconds to start. Asking for one of its voices starts it; asking for another source stops it. |

### GET /status

```json
{"speaking": false, "available": true, "voice": "Kokoro: Fable (British, male)", "event_listeners": 0}
```

- `speaking`: a speech request has started playing and is still in progress.
- `available`: at least one voice is installed.
- `event_listeners`: how many programs are connected to `/events`.

## The assistant window

A program that manages work for the owner can show it in Voice Hub: its tasks, its open questions and the messages of both sides. Voice Hub knows nothing about the tasks; it shows what it gets. Without such a program the window is a plain chat.

### POST /assistant/board

Send it after every change, and again each time you connect to `GET /events`. It always holds everything and replaces what was there. Answer: `{"ok": true}`. A wrong board is refused with 400, the message names the field, and nothing changes.

```json
{
  "version": 1,
  "name": "Voice manager",
  "mood": "calm",
  "tasks": [{
    "id": "t1", "name": "Browser windows", "state": "working",
    "place": "deepseek-plugins", "session": "Sidebar fixes",
    "said": "the owner's words", "how": "spoken", "understood": "what they were taken to mean",
    "additions": [{"text": "make it blue", "at": 0, "delivered": false}],
    "report": {"status": "done", "summary": "...", "next": "...", "at": 0},
    "startedAt": 0, "changedAt": 0, "finishedAt": 0
  }],
  "questions": [{
    "id": "q1", "kind": "delete", "taskId": "t1", "task": "Browser windows",
    "title": "Delete a session", "text": "Delete \"Old sidebar test\" for good? This cannot be undone.",
    "heard": "...", "understood": "...", "details": ["Old sidebar test"],
    "choices": [{"id": "delete", "label": "Delete it", "style": "danger"}, {"id": "keep", "label": "Keep it", "style": "plain"}],
    "at": 0
  }],
  "messages": [{"id": "m1", "who": "you", "text": "...", "at": 0, "how": "typed", "taskId": "t1", "task": "Browser windows"}]
}
```

| Field | Rules |
| --- | --- |
| Needed | `version` (1); a task's `id`, `name`, `state`; a question's `id`, `title`; a choice's `id`, `label`; a message's `id`, `who`, `text`, `at`. Everything else may be missing. Unknown fields are ignored. |
| Times | Milliseconds since 1970. |
| `state` | `working`, `needs-you`, `problem`, `done`, `stopped` |
| `mood` | `calm`, `thinking`, `happy`, `needs-you`, `problem`, `tired`. While the owner records a request the window shows "Listening", and while a reply is spoken "Talking" (or the `mood` of that reply). |
| `kind` | `question`, `delete`, `permission` |
| `style` | `primary`, `plain`, `danger` |
| `who`, `how` | `you` or `manager`; `spoken` or `typed` |
| `questions` | Only open ones, the newest last. A new one opens the small view. Leave it out of the next board when it is answered. |
| Limits | 500 tasks, 50 questions, 8 choices, the newest 100 messages, 20,000 letters per text, 8 MB in all. |

### POST /assistant/words

`{"words": [{"word": "AcmeLabs", "from": "you"}]}`: names and terms the speech model should expect, the whole list, the most important first. `from` is `you`, `manager` or `workspace`. Voice Hub gives the speech model as many as it takes, from the top (about 30 names), behind the words the owner typed in the settings of that model. A word the owner added or removed in the window is told again with your next list until the list agrees with it.

### The event assistant.action

| `action` | More fields | Meaning |
| --- | --- | --- |
| `answer` | `question`, `choice` | A button of a question was pressed. The question stays until your next board leaves it out; after 10 seconds without a change the owner can press again. |
| `open` | `task` | Open the session of this task. |
| `add_word`, `remove_word` | `word` | The owner changed the words to expect. |

- **Two choice ids never send an event**, because Voice Hub does them itself: `edit` puts the question's `understood` text (or `heard`) in the text box, and `again` asks the owner to press the request button and say it again. The result arrives as an ordinary `speech.finished`.
- Closing the window answers nothing.
- An older Voice Hub answers 404 to the two addresses.

## A complete voice assistant loop

1. The owner clicks Mouse 4, says "start my Hubstaff timer", and clicks Mouse 4 again.
2. The program receives `speech.finished` with `shortcut` `assistant`, from `/events` or at its `send_to` address.
3. The program does the work.
4. The program posts the answer to `/speak`. Keep it short and written for the ear: no lists, no code, no links.

## What the API cannot do

- Start or stop a recording. Only the owner's mouse buttons do that.
- Change settings. Edit them in the window, or edit `settings.json` while the app is closed.
- Return what was said earlier. Events are live only; a program that connects later does not get past events. (Words the owner changed are the exception, see above.)

## GET /settings/shortcuts

The talk shortcuts as the owner set them under Dictation → Talking, in words. Needs `X-Voice-Key`.

```json
{"dictate": "Mouse 5", "assistant": "Ctrl+Alt+Space", "assistant_enabled": true}
```

`dictate` types at the cursor; `assistant` records a request that is sent out (`shortcut: "assistant"` in the events). `assistant_enabled` is false when the owner turned the request shortcut off.
