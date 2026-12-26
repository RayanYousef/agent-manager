# Sharing Agent Manager with other people

Notes from 10 December 2026. Nothing here is built yet. This is the plan to follow if the owner decides to give the app to others.

Today the app only works on the owner's PC: the models were put in place by hand, the shortcuts are fixed, and it needs Python and a few tools that are already installed there.

## What to build

### 1. A "Models" page in the app

The app ships with no models inside, so it stays small. The page lists every model with its size, what it is good for, and a Download or Remove button with a progress bar.

| Model | Job | Size | Needs |
|---|---|---|---|
| SenseVoice | speech to text | 220 MB | nothing special |
| Parakeet | speech to text | 620 MB | nothing special |
| Whisper large v3 turbo | speech to text | 1.6 GB, plus 1 GB for its helper program | an NVIDIA graphics card |
| Silero voice detector | finds where speech starts and ends | 2 MB | always needed, download it with the first speech model |
| Kokoro | voice | 365 MB | nothing special |
| Windows voice | voice | 0 | nothing, it is built into Windows |
| OmniVoice | voice | about 8 GB | an NVIDIA card with 4 GB of memory or more |

The page checks the PC first and marks what it cannot run, the same way the Speaking page warns about the graphics card today.

Where the files come from today:

- SenseVoice, Parakeet, Silero and Kokoro: the public download pages of the sherpa-onnx project on GitHub.
- The Whisper helper program: the public download page of whisper.cpp on GitHub (the CUDA 12.4 build for Windows).
- The Whisper model file: it was moved from Superwhisper on the owner's PC. For other people it needs a public source; the whisper.cpp project publishes the same file format.
- OmniVoice: installed with its own Python environment under `engines/omnivoice`. This is the hardest one to turn into a one-click download.

### 2. A first-run setup

On the first start, a short guide:

1. Pick the microphone.
2. Pick one speech model and one voice, and download them.
3. Pick the shortcuts.
4. Done. The app goes to the tray.

### 3. An installer

One setup file that installs the app. The other person must not need to install Python or anything else. The installer does not include the models.

## What is tied to the owner's PC and must change

- **The shortcuts.** Mouse 5 (dictation) and Mouse 4 (request sent out) are fixed in `app.py`. Many people have no side buttons. The shortcut must become a setting: a key, a key combination or a mouse button.
- **Hiding the voice from other apps** needs VB-CABLE, a separate driver from another maker. Do not bundle it. Offer a link, and keep that switch off until the driver is found.
- **Sound file formats** (mp3, ogg, webm, m4a, flac) need the tool ffmpeg, which is installed on the owner's PC. The installer must include it, or the app must offer only wav without it.
- **Start with Windows** is a shortcut placed by hand in the Startup folder. It must become a switch in the app.
- **Python and uv.** The app runs from a Python environment made with uv. The installer must carry its own copy.
- **The model folders.** Models live inside the app folder (`models/`, `engines/`). An installed app should keep them in the user's data folder, so an update of the app does not delete them.
- **English by default.** The speech models start set to English. The language can be changed per model in the settings of the model.

## To check before sharing

- **Licences.** Each model and each helper program has its own licence. Most are open, but none has been checked for sharing with other people. Check every one, and show its name and licence on the Models page.
- **The secret key.** Each PC already makes its own key on first start, so nothing secret is shared. Make sure the installer does not copy the owner's `settings.json`.
- **Nothing personal in the package.** No logs, no `last-recording.wav`, no settings from the owner's PC.
- **Windows warnings.** An unsigned installer shows a warning on other people's PCs. Decide whether to sign it.

## Suggested order

1. The Models page. It is useful to the owner too: Whisper or OmniVoice can be removed with one click to free space.
2. The shortcut setting.
3. The switch for starting with Windows.
4. The installer and the first-run setup, last.
