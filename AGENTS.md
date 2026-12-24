# Voice Hub: agent guide

Read this file first. It is enough to use, control or integrate with Voice Hub. Read the code only when you change it.

## What it is

Voice Hub is a Windows tray app that turns the owner's voice into text and text into voice, for any program on this PC. Everything runs locally, with no internet.

- **Hearing:** a mouse button starts and stops a recording. The speech becomes text.
- **Speaking:** any program sends text, and Voice Hub says it out loud or returns a sound file.
- **It belongs to no harness.** Programs connect over a small local web API. See [docs/api.md](./docs/api.md).
- **It runs only on the owner's PC for now.** The plan for giving it to other people (a Models page with downloads, a first-run setup, an installer) is in [docs/sharing-plan.md](./docs/sharing-plan.md). Nothing in it is built yet.

## How the owner uses it

| Action | Result |
| --- | --- |
| Click **Mouse 5** (Forward), speak, click again | Dictation: the text is typed at the text cursor. The clipboard gets the whole text once, when the recording stops. With live typing off, the text is pasted (Ctrl+V) at that moment. |
| Press **Escape** while recording | Cancels: the recording stops and nothing is typed, copied or sent. Other apps do not see that Escape. |
| Press **Escape** while the voice is talking | Stops the voice and drops what was still waiting to be said. Other apps do not see that Escape. A switch under Voice → Replies turns this off. The tray menu has "Stop the voice" too. |
| Stop within 0.7 seconds of starting | Treated as a mistake and cancelled, the same as Escape. Adjust this under Dictation → Talking → Advanced. |
| Click **Mouse 4** (Back), speak, click again | A request: the text is not typed. It is sent to listening programs. The clipboard is never touched, so a screenshot copied there stays for the program. |
| Tray icon, double-click | Opens the window. Closing the window keeps the app running. |

While recording, Voice Hub shows a red "Dictating" sign, pauses media, mutes other sound, and raises the microphone to 100%. Each of these is a switch in the window.

Windows tells Voice Hub when a microphone or speaker is plugged in, pulled out, turned on or off, or made the default (`listen_devices` in mic_volume.py; nothing checks on a timer). Voice Hub also looks once before each recording (`_follow_devices` in app.py). On a change it reloads the device list and moves to the default microphone. The window has six pages in the menu on the left; four of them have tabs on top (`TABS` and `VIEWS` in app.py): Home; Dictation (Talking, Words, Sign on screen); Voice (Voice, Replies); Models (Speech to text, Fallback order, Groq); Sound and mic (Other sound, Microphone); Connections. A new setting goes on the tab of the thing it changes, a rarely needed one into the `Folded` card "Advanced". Do not add a menu entry for one topic: add a tab or a card. Use `card` and `switch` from `_cards`, and `SliderRow` and `ChoiceRow` from ui_widgets.py, so controls line up. `--tab=` also takes the names of tabs and of the older pages (`PLACES_IN_WINDOW`). The mouse wheel changes a slider or a list only after a click on it (`WheelGuard` in ui_widgets.py); before that it scrolls the page.

The sign on the screen has a place (`sign_place`: six fixed places or "Where I dropped it" with `sign_x`, `sign_y`) and a lock (`sign_locked`: it cannot be dragged and clicks pass through it). It never takes the keyboard focus, or the dictated text would land in the wrong place.

The voice loudness (`voice_loudness`, 100 to 1000%) lifts the quiet parts of the voice up to that much and holds the strong parts under the ceiling, so it gets louder without crackling (`louder` in speaker.py). The voice plays through the Windows default speaker, FxSound included; the owner wants it that way.

A Groq voice is asked for sentences joined into pieces of up to 200 letters, the first piece short (`join_sentences`), and Groq's silence around each answer is cut to a short pause (`trim` in groq.py); one request per sentence left about 1.2 s of silence between sentences. After a reply the speaker stays open for `LINGER_SECONDS`, so a reply that follows plays on without closing and reopening it, and the other programs stay turned down for that long.

The Home page's status card shows each online service as a pill (`service_status.py`): green up, amber on hold (Groq's limit is used up; the tooltip says when it should be back), red down, blue checking. Every real Groq request reports to it (`groq.report`); clicking a pill or Check now asks once with a tiny request, and does so 3 s after start. A voice found on hold puts the speaker's Groq hold on too, and a voice found working lifts it.

Settings per speech model (Models → Speech to text, the Settings button of a model): each model lists its options once, in its `SPEECH_MODELS` entry in transcriber.py, made from the `Option` objects in [speech_options.py](./speech_options.py). [model_settings.py](./model_settings.py) draws whatever is declared, so a new model or option appears by itself. Only changed values are saved, in `speech_options` as `{model key: {option key: value}}`; every read goes through `Option.clean`, so a bad saved value becomes the nearest safe one or the default. Whisper and Groq get their options with each request (`whisper_fields`, `groq_arguments`), so a change counts from the next sentence. SenseVoice and Parakeet read theirs while loading (`load_arguments`); the app loads them again 1.2 s after the last change, never during a recording. A fallback model uses its own settings. When a model fails with changed settings it is tried once more with its defaults, and the page says so (`settings_refused`). The two options for finding speech belong to Silero and come from the chosen model, not from a fallback. Never pass an unchecked value to sherpa-onnx: it ends the whole program on some bad ones.

**The assistant window** ([assistant_window.py](./assistant_window.py)) replaced the reply box and the mini chat. The *small view* comes by itself when a reply is shown or a program asks a question; it can never take the keyboard focus (`WindowDoesNotAcceptFocus`), closes by itself when its time is over and the voice has finished, and stays while a question is open. The *full view* (tray, or a click on the small one) has the tasks, all messages, the character and a text box. `Assistant` holds both and decides the mood: listening (the owner records a request) and talking win, then the program's own mood; without a program it is calm. Its time (`caption_seconds`) counts from the moment a reply is shown, but `Assistant._look` holds it while `App._voice_coming` says there is a voice (being made, in the queue or speaking) and at least `AFTER_VOICE_SECONDS` after it. Voice off and text only are no voice to wait for, and a voice without any sign of life for `VOICE_SILENT_SECONDS` counts as finished, so nothing hangs open. `caption_auto_close` off (the switch "Close by itself") keeps a reply until the owner closes it. Rules worth keeping: the global Escape closes a reply but never a question, and is not taken from other programs while only a question is open; the keyboard focus never moves to an answer button by itself; the buttons of a question are always in sight; text from programs is shown as plain text.

What it shows is in an `AssistantStore` ([assistant_board.py](./assistant_board.py)), which checks everything a program sends and keeps it in `assistant.json`. The program owns the board and the words, Voice Hub only shows them. The format is in [docs/api.md](./docs/api.md#the-assistant-window); do not change it alone, the voice-assistant plugin of DSH is built on it.

**Words to expect** (Dictation → Words, `assistant_words`): the list a program sent plus what the owner added. `Transcriber._chosen` puts them behind the owner's own words of the model, cut to `MOST_LETTERS` and `MOST_PIECES`.

**Characters** (Voice → Replies, [characters.py](./characters.py), [robot_view.py](./robot_view.py)): each folder in `assets/characters/` is one, described in [its README](./assets/characters/README.md). Missing or damaged files give no picture and a line in the log, never an error. It draws only while visible, 10 to 20 pictures a second, and stands still with `assistant_effects` off or Windows animations off. Measured on 23 December 2026 at 125% scaling: 0.3 to 1.7% of the processor while visible, nothing while hidden. Keep it below 5%. The folder `winged-robot` and pictures of it must never be uploaded: they are in `.gitignore`.

Fallback order (Models → Fallback order, `voice_chain` and `speech_chain`, edited with [chain_editor.py](./chain_editor.py)): the voice a reply asks for is tried first, then `voice_chain` from the top (default Groq Austin, then Kokoro Michael, both male); dictation tries the chosen model, then `speech_chain` (empty: the first local model). Entries this PC cannot use are skipped, and only usable ones are offered. `groq_fallback` off tries only the first. After Groq refuses for its limit it is skipped for at least 30 minutes (or as long as Groq says), after other failures for 2 minutes; a reply keeps the voice it started with. The Home status card says which voice and speech model are in use now.

Arabic text to speech: the source `Supertonic (Arabic)` has ten voices and reads English words inside Arabic. With `arabic_auto` on (Voice page, off by default) a text that is at least a third Arabic letters is read by `arabic_voice`, whatever voice is chosen or asked for, unless that voice reads Arabic itself (`_reader` in speaker.py). In sherpa-onnx, set `GenerationConfig.extra` as a whole dict: `extra["lang"] = ...` changes only a copy and the text is then read as English.

Speech that is playing moves to the new default speaker and goes on (`swap_output` in speaker.py). With no microphone at all it shows a message instead of recording silence. It never records from the virtual cable.

After a normal stop, Voice Hub keeps the microphone open for 500 ms by default. Set the delay under Dictation → Talking → Advanced. The same setting applies to dictation and voice requests.

## How a program uses it

All addresses are on `http://127.0.0.1:47800` and need the header `X-Voice-Key`. The key is `speak_key` in the settings file below. Full details and examples: [docs/api.md](./docs/api.md).

| Goal | Call |
| --- | --- |
| Hear what the owner says and track playback | `GET /events` (server-sent events) |
| Be called with a finished Mouse 4 request | Set `send_to` in the settings (the Connections tab) |
| Say a text out loud, with an optional voice and speed | `POST /speak` |
| Stop speaking | `POST /stop` |
| Get a text as a sound file | `POST /synthesize` |
| List voices, check state | `GET /voices`, `GET /status` |

## Start, stop, check

Run from the project folder.

```powershell
.\start-voice-hub.cmd            # start with the window
.\start-voice-hub.cmd --tray     # start hidden in the tray
.\start-voice-hub.cmd --tab=Voice   # start on one tab
uv run python tests/check_transcriber.py <file.wav>   # test hearing with a 16 kHz mono 16-bit WAV
uv run python -m unittest discover -s tests           # check recording and the speaking API
```

- It also starts with Windows, from a shortcut in the Startup folder.
- Only one copy can run. A second start shows a message and exits.
- To stop it: tray icon, Quit. From a script, end the `pythonw.exe` process whose command line contains `app.py`.
- After changing code, restart the app. There is no hot reload.
- To try a change beside the owner's running app: set `LOCALAPPDATA` to an empty folder whose `voice-hub\settings.json` has another `speak_port`, other shortcuts, `voice_muted` true and `keep_mic_level` false, set `VOICE_HUB_INSTANCE=-test`, and use the normal launcher. Windows of a copy started from a background service are never visible; start it in the owner's session.

## Files outside the project

All in `%LOCALAPPDATA%\voice-hub\`:

| File | Holds |
| --- | --- |
| `settings.json` | Every setting, including `speak_port` and `speak_key`. Read at start; the window writes it. |
| `assistant.json` | The assistant window: the last board, the messages and the words. `assistant.bak` is the copy before it. |
| `app.log` | The app's log. Look here first when something fails. |
| `crash.log` | Written when Windows kills the app: the line each thread was running. Lines with code `0x8001010e` and no crash after them are harmless noise. |
| `omnivoice.log` | Output of the OmniVoice helper process. |
| `volume-state.json` | Exists only while other programs are turned down for the voice. Used to put their volumes back after a crash. |
| `sound-state.json` | Exists only while sound is muted for a recording. Used to restore sound after a crash. |

`app.log` also records every microphone volume change made by another program, as a `WARNING` line with the time, the old and new level, and the programs that had the microphone open.

## Layout

| File | Job |
| --- | --- |
| [app.py](./app.py) | The window, the tray icon, the mouse buttons, and the wiring of all parts. |
| [dictation.py](./dictation.py) | Records the microphone and types the text. |
| [transcriber.py](./transcriber.py) | Speech to text: Silero voice detection plus the speech model the owner picked on the Dictation tab (SenseVoice, Parakeet, Whisper or Whisper Egyptian, listed in `SPEECH_MODELS`). Whisper runs in a helper program, `engines/whisper-cpp/Release/whisper-server.exe`, on the graphics card; it takes about 2 seconds per sentence, has no live guess, logs to `whisper.log`, and cannot share the 4 GB card with OmniVoice. A sentence ends at a pause; 2 minutes is only a safety cut. |
| [assistant_window.py](./assistant_window.py), [assistant_board.py](./assistant_board.py) | The assistant window, and what it knows. |
| [robot_view.py](./robot_view.py), [characters.py](./characters.py) | Drawing the character, and loading it. |
| [words_page.py](./words_page.py) | The list on the Words tab. |
| [speech_options.py](./speech_options.py) | What can be set per speech model: the `Option` type, safe values, and the option lists. |
| [model_settings.py](./model_settings.py) | The list of speech models (`ModelList`) and the settings of one model (`ModelSettings`), drawn from those lists. |
| [speaker.py](./speaker.py) | Text to speech. Local sources: Kokoro, Supertonic (Arabic), Windows, OmniVoice; Groq is online. |
| [arabic_numbers.py](./arabic_numbers.py) | Numbers and times in an Arabic text as Egyptian words, because the Arabic voice cannot read digits. |
| [tools/convert_whisper.py](./tools/convert_whisper.py) | Makes a whisper.cpp model file from a retrained Whisper turbo. Used once per model, not by the app. |
| [speak_server.py](./speak_server.py) | The local web API. |
| [events.py](./events.py) | Outgoing events: the live stream and delivery to an address. |
| [quiet.py](./quiet.py) | Pauses media and mutes sound, and restores them. |
| [mic_bridge.py](./mic_bridge.py) | Picks the real microphone (the one chosen under Sound and mic → Microphone, else the Windows default) and keeps its last moments in memory for the sound before a recording. Sends nothing to any other device. |
| [groq.py](./groq.py) | Groq online models: speech to text (`whisper-large-v3-turbo`) and voice (`canopylabs/orpheus-v1-english`, 200 letters per request). The key lives in Windows Credential Manager as `voice-hub/groq`, never in settings.json. Chosen on the Models page; `groq_fallback` uses a local model when Groq fails. Picking Groq unloads the local model (Kokoro is dropped from memory, OmniVoice and Whisper helpers are stopped). |
| [duck.py](./duck.py) | Turns other programs down while the voice talks, and back up after. Settings `lower_others` and `others_volume` (Sound and mic → Other sound). Old levels are kept in `volume-state.json` until restored. |
| [mic_volume.py](./mic_volume.py) | Microphone volume: read, set, and watch for changes. |
| [audio_thread.py](./audio_thread.py) | The one thread for all Windows sound calls. |
| [ui_widgets.py](./ui_widgets.py) | The look of the window: colours, style sheet, and the custom controls (switch, cards, status dot, sound meter). Built with Qt (PySide6), following [design/design-spec.md](./design/design-spec.md). |
| [overlay.py](./overlay.py) | The sign on top of the screen (red while recording, amber while processing) with the strip of heard words. A click-through Qt window. |
| [icons.py](./icons.py), [clipboard.py](./clipboard.py), [settings.py](./settings.py) | The icon, clipboard copy, settings storage. |
| `design/` | The design mockups and the design spec the window follows. The spec wins where a picture differs. |
| `models/speech-to-text/`, `models/text-to-speech/` | The model files. Large, not for version history. |
| `engines/omnivoice/` | OmniVoice with its own Python environment (about 8 GB). [worker.py](./engines/omnivoice/worker.py) is its helper process. |

## Rules

**Every behaviour the owner can feel has a setting.** A new feature gets a key in `settings.py` (`DEFAULTS`) and a control on the matching tab in `app.py`, so the owner can turn it off or tune it without touching code.

- **Every Windows sound call goes through `audio_thread.call`.** Touching pycaw or COM sound objects from another thread crashes the whole app.
- **Never use `ctypes.cast` on a Windows sound object; use `.QueryInterface(...)`.** A cast releases the object twice and crashes the app at random (this was a real bug, fixed 2026-12-09).
- **Never block the window thread.** Slow work runs in a thread and reports back through `self._post(...)` in [app.py](./app.py).
- **Sound must always come back.** Keep the write-before-mute order in [quiet.py](./quiet.py).
- **Keep `sherpa-onnx` and `sherpa-onnx-core` at 1.13.8.** Version 2 cannot pronounce text for the Kokoro model.
- **The API stays local.** It binds to 127.0.0.1, needs the key, and refuses requests that carry an `Origin` header.
- Test with the real launcher (`pythonw`, no console) before saying a change works. Some bugs only appear without a console.

## Known limits

- Hearing is set to English until the owner picks another language in the settings of a model. Whisper Egyptian starts on Arabic. Whisper and Groq know Arabic too; SenseVoice and Parakeet do not.
- The talk shortcuts are settings (`dictate_button`, `request_button`; Dictation → Talking, see [shortcuts.py](./shortcuts.py)). Defaults: Mouse 5 dictates, Mouse 4 sends a request. A shortcut button or key no longer reaches other programs while the app runs. Whatever the buttons are, `speech.finished` keeps `shortcut: "dictate"` or `"assistant"`. `GET /settings/shortcuts` returns them in words.
- Typing does not reach windows that run as administrator.
- OmniVoice needs almost all of a 4 GB graphics card and about 30 seconds to start.
- Voice Hub never changes what call apps hear. The VB-CABLE bridge, `hide_voice` and `warn_direct_mic` were removed: the owner mutes the call app instead. A virtual cable that is still installed is never recorded from.
- Models and engines are not in version history. See [docs/models.md](./docs/models.md).
