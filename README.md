# Voice Hub

A small Windows tray app that lets you talk to your PC and lets your PC talk back.

- **Speech to text (dictation).** Press a shortcut, speak, press it again. Your words are typed where your cursor is.
- **Voice requests.** A second shortcut records a request that is *not* typed. It is sent to a program that listens, such as an AI agent.
- **Text to speech.** Any program on the PC can send text to a small local web API, and Voice Hub says it out loud or returns a sound file.

It runs fully offline with local models. Online models from Groq are optional.

> Voice Hub was built to be the "ears and mouth" of a voice agent in **DeepSeek Harness (DSH)**. It works on its own too. See [Build your own voice agent](docs/voice-agent.md).

![The Voice Hub window](design/window-dictation-ready.png)

## Features

- Dictation with live typing at the text cursor. The whole text is also copied to the clipboard when you stop.
- Escape cancels a recording (nothing is typed or sent) or stops the voice while it talks.
- A small sign on the screen while recording, with the words heard so far. You can move it or lock it.
- While recording it can pause media, mute other sound, and raise the microphone to 100%. All of these are switches.
- While the voice talks it can turn other programs down.
- Follows microphone and speaker changes (plug in, unplug, new default device).
- Speech models: SenseVoice, Parakeet, Whisper large v3 turbo (NVIDIA card), or Groq Whisper (online).
- Voices: Kokoro, the voices built into Windows, OmniVoice (NVIDIA card), or Groq (online).
- A local web API on `127.0.0.1` with a key: live events, speak, stop, synthesize to a file. See [docs/api.md](docs/api.md).

## Requirements

- **Windows 10 or 11.** The app uses Windows sound, speech and media APIs. It does not run on macOS or Linux.
- **Python 3.11 or newer.** It is developed on Python 3.14.
- **[uv](https://docs.astral.sh/uv/)**, the Python package manager. Install it with `winget install astral-sh.uv` or from its website.
- **A microphone.**
- **Disk space** for the models you pick: from about 600 MB (SenseVoice + Kokoro) to more than 10 GB (everything).
- Optional: an **NVIDIA graphics card** (4 GB or more) for Whisper and OmniVoice.
- Optional: **[ffmpeg](https://ffmpeg.org/)** on the `PATH`, for sound files other than WAV from `POST /synthesize`.
- Optional: a **[Groq](https://console.groq.com/)** API key for the online models.

## Install

```powershell
git clone https://github.com/RayanYousef/voice-hub.git
cd voice-hub
uv sync
```

`uv sync` creates `.venv` with the exact versions in `uv.lock`. Keep `sherpa-onnx` at 1.13.8: version 2 cannot pronounce text for Kokoro.

Then download the models. The repository has **no models** in it, because they are large. The short version, for the two light models that need no graphics card:

```powershell
# Speech to text: SenseVoice + the Silero voice detector
mkdir models\speech-to-text\silero, models\text-to-speech -Force
curl.exe -L -o models\speech-to-text\silero\silero_vad.onnx https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx
curl.exe -L -o sv.tar.bz2 https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2
tar -xf sv.tar.bz2 -C models\speech-to-text
ren models\speech-to-text\sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17 sensevoice-onnx
del sv.tar.bz2

# Voice: Kokoro
curl.exe -L -o kokoro.tar.bz2 https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-multi-lang-v1_0.tar.bz2
tar -xf kokoro.tar.bz2 -C models\text-to-speech
del kokoro.tar.bz2
```

Every model, its size, its source and its folder are in **[docs/models.md](docs/models.md)**, including Parakeet, Whisper and OmniVoice.

## Run

```powershell
.\start-voice-hub.cmd               # start with the window
.\start-voice-hub.cmd --tray        # start hidden in the tray
.\start-voice-hub.cmd --tab=Voice   # open on one page or tab
```

The launcher uses `.venv\Scripts\pythonw.exe`, so no console window stays open. To see errors in a console while you test, run `uv run python app.py`.

- The app sits in the tray, next to the clock, as a blue microphone. Double-click it to open the window. Closing the window keeps it running. To quit, right-click the tray icon and choose Quit.
- Only one copy runs at a time.
- **Start with Windows:** press `Win+R`, type `shell:startup`, and put a shortcut to `start-voice-hub.cmd --tray` in that folder.

## How to use it

| Action | Result |
| --- | --- |
| Press the **dictation shortcut** (default Mouse 5), speak, press it again | The text is typed at the cursor and copied to the clipboard. |
| Press the **request shortcut** (default Mouse 4), speak, press it again | The text is not typed. It is sent to listening programs. |
| **Escape** while recording | Cancels. Nothing is typed, copied or sent. |
| **Escape** while the voice talks | Stops the voice. |
| Stop within 0.7 seconds of starting | Treated as a mistake and cancelled. |

The shortcuts can be changed under Dictation → Talking (a key, a key combination or a mouse button). While Voice Hub runs, the shortcut buttons no longer reach other programs; for example, Mouse 4 and Mouse 5 stop working as Back and Forward.

## The assistant window

When a program such as a voice manager answers, a small window shows the reply, the task it is about, and its question with buttons. It never takes the keyboard focus. It closes by itself after you had time to read, but never before the voice has finished; to keep every reply until you close it, turn off **Close by itself** under Voice → Replies. Open the full view with its **Open** button or from the tray: your tasks, all messages, and a box to type in. Messages are still there after a restart. Without such a program it is a plain chat.

It can show a character whose colour tells how things are: calm, listening, thinking, talking, happy, needs you, problem, tired. You can [add your own](assets/characters/README.md); none comes with this project.

## Configuration

All settings are made in the window. The menu on the left has six pages; most have tabs on top:

| Page | Tab | What is there |
| --- | --- | --- |
| Home | | The status card with the Start button, and the list of what you said. |
| Dictation | Talking | The talk buttons, live typing, the start beep, Escape. Under Advanced: catching the first and last words, accidental clicks, keeping the last recording. |
| | Words | Names and terms the speech model should expect: see all, add, remove. |
| | Sign on screen | The small sign on the screen: show it or not, show the heard words, where it sits, a lock. |
| Voice | Voice | The voice source and the voice, a Test button, speed, loudness, an Arabic voice for Arabic text. |
| | Replies | Speak replies or show them as text, where, whether it closes by itself and after how long, the character of the assistant window, Escape to stop the voice. |
| Models | Speech to text | The list of speech models. Click one to use it. **Settings** opens its own settings: language, words to expect, search width and more. See [docs/models.md](docs/models.md#settings-of-each-speech-model). |
| | Fallback order | What takes over when a model or voice cannot be used. |
| | Groq | The Groq key, and how recordings are sent. |
| Sound and mic | Other sound | Other sound while you record (pause, mute) and while the voice talks (turn other programs down). |
| | Microphone | Which microphone, its volume, put it back when another program changes it, raise it to 100% while recording. |
| Connections | | Where requests are sent (`send_to`), and the local address and key. |

Settings and logs are stored per user, **outside** the project, in `%LOCALAPPDATA%\voice-hub\`:

| File | Holds |
| --- | --- |
| `settings.json` | Every setting, including `speak_port` (default 47800) and `speak_key`. The key is made at random on first start. |
| `app.log` | The app's log. Look here first when something fails. |
| `whisper.log`, `omnivoice.log` | Output of the Whisper and OmniVoice helper programs. |
| `crash.log` | Written when Windows kills the app. |

**Groq (online models).** Paste your key from console.groq.com under Models → Groq. Then pick "Groq Whisper" under Models → Speech to text, or "Groq" as the source on the Voice page. The key is stored in the Windows Credential Manager (as `voice-hub/groq`), never in a file. Recordings and text are sent to Groq while it is selected. The Groq voice needs its terms accepted once at console.groq.com.

**Calls.** Voice Hub does not touch what call apps hear: they use your real microphone, and you mute yourself in the call app while you dictate. (It used to route calls through the VB-CABLE virtual microphone; that is gone. If a call app is still set to **CABLE Output**, set it back to your microphone.)

## For programs and AI agents

- [AGENTS.md](AGENTS.md): the guide for coding agents that change or control Voice Hub.
- [docs/api.md](docs/api.md): the local web API (`/events`, `/speak`, `/stop`, `/synthesize`, `/voices`, `/status`).
- [docs/voice-agent.md](docs/voice-agent.md): how to build a voice agent on top of Voice Hub, as done with DeepSeek Harness.

Quick test of the voice from PowerShell:

```powershell
$key = (Get-Content "$env:LOCALAPPDATA\voice-hub\settings.json" | ConvertFrom-Json).speak_key
Invoke-RestMethod http://127.0.0.1:47800/speak -Method Post -Headers @{ 'X-Voice-Key' = $key } `
  -ContentType 'application/json' -Body '{"text": "Hello from Voice Hub."}'
```

## Tests

```powershell
uv run python -m unittest discover -s tests             # recording and the speaking API, no microphone needed
uv run python tests/check_transcriber.py <file.wav>     # hearing, with a 16 kHz mono 16-bit WAV
```

## Troubleshooting

| Problem | What to do |
| --- | --- |
| Nothing happens when I double-click `start-voice-hub.cmd` | Run `uv run python app.py` in a console to see the error. Check `%LOCALAPPDATA%\voice-hub\app.log`. Make sure `uv sync` ran, so `.venv\Scripts\pythonw.exe` exists. |
| "Voice Hub is already running" | Look for the blue microphone in the tray (it may be in the hidden icons). |
| A speech model is missing from the list | Its files are not in the right folder. Compare with the folder layout in [docs/models.md](docs/models.md). The Silero file is needed for every local speech model. |
| No voice in the Voice list | Install Kokoro, or use a Windows voice (Windows Settings → Time & language → Speech → Add voices). |
| Text is not typed into one program | Typing cannot reach windows that run as administrator. Run that program normally, or turn off live typing and paste from the clipboard. |
| Whisper or OmniVoice will not start | They need an NVIDIA card. On a 4 GB card they cannot run at the same time. See `whisper.log` or `omnivoice.log`. |
| OmniVoice is slow the first time | It needs about 30 seconds to start and makes a short reference recording for each new voice. |
| Mouse 4 / Mouse 5 do not go Back / Forward any more | That is expected while Voice Hub runs. Change the shortcuts in the window. |
| A program gets `401` from the API | The `X-Voice-Key` header is missing or wrong. Read `speak_key` from `settings.json`. |
| A web page gets `403` | On purpose: the API refuses requests from web pages (with an `Origin` header). |
| Wrong words in another language | Hearing is set to English until you change it. For Arabic, pick **Whisper Egyptian** under Models if it is installed. For other languages, choose yours in the settings of Whisper or a Groq model. Parakeet knows only English; SenseVoice also knows Chinese, Cantonese, Japanese and Korean. |
| Names are spelled wrong | Add them to **Words to expect** in the settings of the model (Whisper, Parakeet and Groq). |

## Limits

- Windows only.
- No installer yet. You need Python, uv and the models. The plan for an easier setup is in [docs/sharing-plan.md](docs/sharing-plan.md).

## Licence

The Voice Hub code is under the [MIT licence](LICENSE). The models and helper programs you download have their own licences (listed in [docs/models.md](docs/models.md)). Check them before you share or sell anything built with them.
