# Models and helper programs

The repository has no model files. For a first start, one command gets Silero, SenseVoice and Kokoro (514 MB), checks them and puts them in place:

```powershell
uv run python tools\get_starter_models.py
```

Everything else is up to you. Download the ones you want and put them in the folders below, inside the project folder. Agent Manager finds them by folder and file name when it starts; restart it after adding a model.

You need **at least one speech model plus Silero** for dictation. For a voice you need Kokoro, OmniVoice, Groq, or just the voices built into Windows.

## Overview

| Model | Job | Download size on disk | Needs | Licence |
| --- | --- | --- | --- | --- |
| Silero VAD | Finds where speech starts and ends | 2 MB | Always needed with a local speech model | MIT |
| SenseVoice | Speech to text, fastest | 220 MB | Nothing special | See the model card (FunAudioLLM) |
| Parakeet TDT 0.6B v2 | Speech to text, more accurate, English | 620 MB | Nothing special | CC-BY-4.0 |
| Cohere Transcribe 2 Nano | Speech to text, the best here for English with an accent | 390 MB, plus 310 MB for its program | An NVIDIA card, or graphics inside the processor | Apache-2.0, program: MIT |
| Cohere Transcribe 2 (large) | Speech to text, the best here for Arabic and for Arabic mixed with English | 1.7 GB, and the same program | The same | Apache-2.0, program: MIT |
| TinyASR, by Telegram | Speech to text for Arabic and English, very light | 94 MB | Rust and Visual Studio Build Tools, once, to build its library | Apache-2.0 |
| Whisper large v3 turbo | Speech to text on the graphics card | 1.6 GB, plus about 1.3 GB for its helper program | An NVIDIA card | MIT |
| Whisper Egyptian | Speech to text for Egyptian Arabic mixed with English, on the graphics card | 1.6 GB, and the same helper program | An NVIDIA card | MIT |
| Supertonic 3 | Arabic voice | 139 MB | Nothing special | Model: OpenRAIL-M; code: MIT |
| Tiny Voca, Egyptian | Arabic voice, Egyptian, the quickest | 95 MB, with its program | Visual Studio Build Tools, once, to build a part of it | Model and code: Apache-2.0; espeak-ng: GPL-3.0 |
| Kokoro v1.0 | Voice | 365 MB | Nothing special | Apache-2.0 |
| Phonon 31m | Voice, natural, American and British | 73 MB | Nothing special | Apache-2.0 |
| Pocket TTS | Voice, natural, in four sizes | 550 MB for all four, with their voices and program | Nothing special | Model: CC BY 4.0; program: MIT. The recordings behind the voices Cosette and Jean are for non-commercial use |
| Windows voices | Voice | 0 | Built into Windows | |
| OmniVoice | Voice, most natural | About 8 GB (its own Python with PyTorch, plus 3.2 GB of weights) | An NVIDIA card with 4 GB or more | Apache-2.0 |
| Groq | Online speech to text and voice | 0 | Internet and a Groq key | Groq terms |

Check each licence yourself before you share or sell something that includes a model.

## Folder layout

When everything is installed, the project folder looks like this:

```
agent-manager/
├─ models/
│  ├─ speech-to-text/
│  │  ├─ silero/silero_vad.onnx
│  │  ├─ sensevoice-onnx/model.int8.onnx, tokens.txt
│  │  ├─ parakeet-tdt-v2/encoder.int8.onnx, decoder.int8.onnx, joiner.int8.onnx, tokens.txt
│  │  ├─ cohere-transcribe-2-nano/, cohere-transcribe-2/        (made by tools/get_cohere.py)
│  │  ├─ tinyasr/ar.tzf, en-ru-uk.tzf, tinylid.bin, silero_vad.onnx        (made by tools/get_tinyasr.py)
│  │  ├─ whisper-large-v3-turbo/ggml-large-v3-turbo.bin
│  │  └─ whisper-turbo-egyptian/ggml-large-v3-turbo-egyptian.bin
│  └─ text-to-speech/
│     ├─ supertonic-3/duration_predictor.int8.onnx, text_encoder.int8.onnx, vector_estimator.int8.onnx, vocoder.int8.onnx, tts.json, unicode_indexer.bin, voice.bin
│     ├─ tiny-voca-egyptian/        (made by tools/get_tiny_voca.py)
│     ├─ phonon-31m-en/        (made by tools/get_voices.py)
│     ├─ pocket-tts/english/, english-18m/, english-7m/, english-2m/, voices/        (made by tools/get_voices.py)
│     └─ kokoro-multi-lang-v1_0/model.onnx, voices.bin, tokens.txt, lexicon-*.txt, espeak-ng-data/, dict/, ...
└─ engines/
   ├─ tiny-voca/        (made by tools/get_tiny_voca.py)
   ├─ pocket-tts/pocket-tts.exe        (made by tools/get_voices.py)
   ├─ transcribe-cpp/        (made by tools/get_cohere.py, runs the Cohere models)
   ├─ tinyasr/tinyasr.dll        (made by tools/get_tinyasr.py)
   ├─ sherpa-onnx-gpu/        (made by tools/get_graphics_library.py, only for the graphics card)
   ├─ whisper-cpp/Release/whisper-server.exe (+ its DLL files)
   └─ omnivoice/
      ├─ worker.py      (in the repository)
      ├─ .venv/         (you create it)
      └─ hf/            (the model weights, you download them)
```

The folder names matter. The names inside the downloaded archives are different, so rename them as shown.

## Silero VAD (always needed)

```powershell
mkdir models\speech-to-text\silero -Force
curl.exe -L -o models\speech-to-text\silero\silero_vad.onnx https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx
```

## SenseVoice

Source: the sherpa-onnx `asr-models` release on GitHub.

```powershell
curl.exe -L -o sv.tar.bz2 https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2
tar -xf sv.tar.bz2 -C models\speech-to-text
ren models\speech-to-text\sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17 sensevoice-onnx
del sv.tar.bz2
```

Only `model.int8.onnx` and `tokens.txt` are used. `test_wavs\en.wav` is handy to [test hearing](../README.md#check-that-it-works) without a microphone.

## Parakeet TDT 0.6B v2

Source: the sherpa-onnx `asr-models` release on GitHub (NVIDIA's model, exported by sherpa-onnx).

```powershell
curl.exe -L -o pk.tar.bz2 https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2
tar -xf pk.tar.bz2 -C models\speech-to-text
ren models\speech-to-text\sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8 parakeet-tdt-v2
del pk.tar.bz2
```

## Whisper large v3 turbo (NVIDIA card)

Whisper runs in a separate helper program, `whisper-server.exe` from [whisper.cpp](https://github.com/ggml-org/whisper.cpp), on the graphics card. You need two things.

1. **The helper program.** From the whisper.cpp releases page, download the Windows CUDA build (for example `whisper-cublas-12.4.0-bin-x64.zip`). Unzip it so that this file exists:
   `engines\whisper-cpp\Release\whisper-server.exe`
   Keep all the DLL files next to it.
2. **The model file.**

```powershell
mkdir models\speech-to-text\whisper-large-v3-turbo -Force
curl.exe -L -o models\speech-to-text\whisper-large-v3-turbo\ggml-large-v3-turbo.bin https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo.bin
```

Whisper takes about 2 seconds per sentence and shows no live guess while you speak. It takes 1.8 GB of the graphics card. On a 4 GB card it does not fit beside OmniVoice (1.4 GB) once Windows and other programs have their part.

## Cohere Transcribe 2, Nano and large

```powershell
uv run python tools\get_cohere.py         # both models and their program; "nano" or "large" for one of them
```

It needs no account and no accepting of terms, checks every file against its makers' SHA-256, and goes on where an interrupted download stopped. NVIDIA's own files come from the Whisper program or from OmniVoice. Without them the models run on the graphics inside the processor.

The program is [transcribe.cpp](https://github.com/handy-computer/transcribe.cpp) 0.6.0. It runs in a helper process ([cohere.py](../cohere.py)), one per loaded model, and logs to `cohere.log`.

| Measured on 25 December 2026, GTX 1650 | SenseVoice | Nano | Large |
| --- | --- | --- | --- |
| Wrong words, English with an Egyptian accent (100 clips, 2 speakers) | 11.7% | 7.2% | 6.6% |
| Wrong words, the owner's own recordings (254 words) | 7.9% | 0.8% | 0.8% |
| Wrong words, Egyptian Arabic / mixed with English | cannot | 40% / 27% | 33% / 16% |
| 10 seconds of speech, graphics card / built-in graphics | processor: 0.15 s | 0.2 s / 0.45 s | 0.6 s / 1.4 s |
| Memory of the graphics card | none | 0.45 GB | 1.75 GB |

- **On the processor alone they are far too slow** (Nano: more than 45 seconds for a sentence), so that place is not offered.
- **They take no words to expect.** The library has a way to pass words on, and these models do not support it.
- **They write "uh" and "um".** Agent Manager takes these out (`without_fillers`); a switch in the settings of the model turns that off. The library's own "clean" style is not used: on accented English it made 10.6% wrong words instead of 7.2%.
- **Always listening** knows your word by its sound once you taught it ([name_sound.py](../name_sound.py), `engines/name-sound`, 61 MB with the voice print that tells you from others, from tools/get_name_sound.py): 2.6% of one core, about 165 MB of normal memory, nothing of a graphics card. Before that it uses Nano too, in a second helper process on the built-in graphics (about 780 MB of normal memory, nothing of the card), whatever model you chose. See [always-listening.md](./always-listening.md).
- On pure silence Nano can invent a sentence. Agent Manager only gives it sound in which it found speech. Room noise, key taps, knocks, breath and a tone gave no words.

## TinyASR

```powershell
uv run python tools\get_tinyasr.py
```

[TinyASR](https://github.com/dkaraush/tinyasr) by Telegram, with the makers' own [model files](https://huggingface.co/TelegramMessenger/TinyASR). They release no library for Windows, so the tool builds it from their unchanged source code, which takes about a minute and needs [Rust](https://rustup.rs) and the free Visual Studio Build Tools with "Desktop development with C++". Every file is checked against its SHA-256. The model runs in a helper process ([tinyasr.py](../tinyasr.py)) on the processor and logs to `tinyasr.log`.

Arabic and English are two separate models ("packs"), so the list has three entries:

| In the list | What it does | Memory | 10 seconds of speech |
| --- | --- | --- | --- |
| TinyASR | Arabic and English. For each sentence it finds out which of the two it is | 165 MB | 0.7 s |
| TinyASR Arabic | Arabic only. An English sentence is mostly lost | 90 MB | under 0.5 s |
| TinyASR English | English only. An Arabic sentence is mostly lost | 75 MB | under 0.5 s |

**A sentence with both languages** goes to one pack, nearly always the Arabic one. It writes the English words in Arabic letters: "الـ build فشل" becomes "البيلد فشل". Now and then such a sentence goes to the English pack, and its Arabic part becomes nonsense (1 of 48). Cohere large writes about two thirds of these words in English letters.

| Measured on 29 December 2026, Ryzen 5 5600H | Cohere large | TinyASR |
| --- | --- | --- |
| Wrong words, the owner's own English recordings (4, 254 words) | 0.8% | 7.5% |
| Wrong words, English with an Egyptian accent (100 clips, 2 speakers) | 6.6% | 15.7% |
| Wrong words, English read aloud (FLEURS, 50 clips) | 4% | 9% |
| Wrong words, Egyptian Arabic from television (29 clips) | 33% | 35% |
| Wrong words, Arabic read aloud (FLEURS, 50 clips) | 6% | 8% |
| Wrong words, mixed sentences (30 clips) | 16% | 39% |
| The same, when an English word in Arabic letters counts as right | 8% | 13% |
| The owner's word in saved calls (17) | 16 | 17 |
| Memory | 0.5 GB and 1.75 GB of the graphics card, or 2.3 GB | 165 MB |
| Loading | 6 to 7 s | 1 s |

The right texts came with the public test recordings. Those of the owner's own four recordings were written by an AI agent that had seen the answers of the Cohere models before, so that row is only a hint. Of the Egyptian words many "mistakes" are other spellings.

- **How it finds the language.** The makers' small language finder listens first (0.1 s). When it is sure, only that pack reads the sentence, which was so for 145 of 168 recordings. Else both read it; the wrong pack mostly writes nothing. The limits stand in `choose` with the numbers they come from.
- **Words to expect** work, 32 at most. A word helps only the pack that writes its letters, so write a name twice when you say it in both languages, such as "Hermes, هيرميس".
- **Threads.** 2 is the default: 4 were hardly quicker (0.6 s instead of 0.7 s) and took a third more work of the processor. Nothing runs while nobody speaks.
- **The check for false starts** of always listening, which looks for your word in the text, works with the Cohere models only. With TinyASR a request is never held back, so a false start is sent more easily.

## Whisper Egyptian (NVIDIA card)

[mohammedaly22/whisper-large-v3-turbo-egyptian-code-switching](https://huggingface.co/mohammedaly22/whisper-large-v3-turbo-egyptian-code-switching): Whisper large v3 turbo, trained further on Egyptian Arabic mixed with English. It needs the helper program and the model file of the normal Whisper above. The download is plain numbers (safetensors); a small tool writes them in the format of the helper.

```powershell
mkdir models\speech-to-text\whisper-turbo-egyptian -Force
curl.exe -L -o egyptian.safetensors https://huggingface.co/mohammedaly22/whisper-large-v3-turbo-egyptian-code-switching/resolve/main/model.safetensors
uv run python tools\convert_whisper.py models\speech-to-text\whisper-large-v3-turbo\ggml-large-v3-turbo.bin egyptian.safetensors models\speech-to-text\whisper-turbo-egyptian\ggml-large-v3-turbo-egyptian.bin
del egyptian.safetensors
```

**Compared with the normal Whisper set to Arabic** (23 December 2026, GTX 1650, both at their defaults). 59 clips that are not in this model's training data: 30 mixed sentences ([synthetic voices](https://huggingface.co/datasets/abdo1819/arabic-english-code-switching-synthetic-asr)) and 29 from Egyptian TV drama ([Casablanca](https://huggingface.co/datasets/UBC-NLP/Casablanca)). Lower is better.

| | Normal Whisper | Whisper Egyptian |
| --- | --- | --- |
| Wrong words, all clips | 46.9% | 39.3% |
| Wrong words, mixed Arabic and English | 32.2% | 20.4% |
| Wrong words, Egyptian only (TV drama) | 57.4% | 52.7% |
| English words written in English letters | 30 of 91 | 61 of 91 |
| Time for a sentence, middle value | 2.2 s | 2.2 s |

- Every other spelling of a dialect word counts as wrong here, so the real quality is better than the percentages look. Expect mistakes all the same, above all with fast or unclear speech.
- On English alone, set to Arabic, it can put Arabic words into the sentence. Use the normal Whisper or Parakeet for that.
- On 60 clips of [ArzEn](https://huggingface.co/datasets/marioraafat10/arzen-clean) (real interviews) the gap was larger, 70% against 40%, but that speech is very likely in the training data of this model, so it does not count.
- Also tried: [oddadmix/whisper-large-v3-turbo-arabic-dialectal-v2](https://huggingface.co/oddadmix/whisper-large-v3-turbo-arabic-dialectal-v2). As good on Egyptian only (52.0%), worse on mixed speech than the normal Whisper (39.1%, and 1 of 91 English words). Not kept.
- For Arabic with the **normal** Whisper: set the language to Arabic and keep Search width at 1; 5 made mixed speech worse on ArzEn. Turning Quick mode off lowered its errors from 67% to 55% on 24 of those clips, at about 6.5 s a sentence.

## Supertonic 3 (Arabic voice)

Source: the sherpa-onnx `tts-models` release on GitHub ([Supertone's model](https://huggingface.co/Supertone/supertonic-3), made smaller by sherpa-onnx).

```powershell
curl.exe -L -o supertonic.tar.bz2 https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2
tar -xf supertonic.tar.bz2 -C models\text-to-speech
ren models\text-to-speech\sherpa-onnx-supertonic-3-tts-int8-2026-05-11 supertonic-3
del supertonic.tar.bz2
```

It reads Arabic without vowel marks, and English words inside Arabic. Agent Manager writes numbers and times as Egyptian words first, because the model cannot read digits in Arabic. It takes about 2 seconds for 8 seconds of speech and 265 MB of memory while loaded. Its licence forbids some harmful uses, such as passing the voice off as a real person.

Checked by letting Whisper Egyptian write down 8 sentences: 4% wrong letters for Voice 1, and 13 of 14 English words understood. How natural it sounds was not judged. [Nabra 82M](https://huggingface.co/oddadmix/Nabra-82M-v0.1) was tried too (24% wrong letters, one female voice) and not kept.

## Tiny Voca (Egyptian voice)

```powershell
uv run python tools\get_tiny_voca.py
```

Source: [oddadmix/tiny-voca-neural-egyptian-code-switching](https://huggingface.co/oddadmix/tiny-voca-neural-egyptian-code-switching), a fixed version. The tool checks every file, builds the maker's own version of espeak-ng (an ordinary espeak-ng has no Egyptian voice), makes a word list once, and puts everything in place. No account is needed.

It speaks Egyptian Arabic, also with English words in it, and reads digits, dates and times by itself. "Voice 1 (female)" is the maker's `arzcs_female`, "Voice 2 (male)" is `arzcs_male`. It runs in a helper process ([tinyvoca.py](../tinyvoca.py)), which logs to `tiny-voca.log`. PyTorch is not needed: the ONNX file gives the same sound as the maker's checkpoint (the difference is about 95 dB below the voice).

- **When it cannot speak**, Supertonic reads the text, and `app.log` says why. If its program stopped or hung, Supertonic reads for the next five minutes.
- **It is loaded ahead** when it is the voice for Arabic text. It loads by itself, so the English voice does not wait for it.
- **Pauses:** the female voice pauses 1.33 times as long as the recordings it learned from. Agent Manager takes that much out of the middle of each pause.

Measured on 25 December 2026 (Ryzen 5 5600H, processor only, two threads, while other programs used most of the processor), against Supertonic with the same texts:

| | Tiny Voca | Supertonic |
| --- | --- | --- |
| First sound of a sentence of 7 to 11 seconds | 0.2 s | 4 to 7 s |
| A text of six sentences: first sound, everything | 0.1 s, 0.6 s | 1.5 s, 18 s |
| Times faster than it plays | about 40 | 1 to 3 |
| Loads in | 3 to 5 s | 2 to 3 s |
| Memory in use (reserved) | 330 MB (700 MB) | 210 to 270 MB (350 MB) |

It also speaks faster: the same texts take 7 seconds instead of 10. Checked by letting Cohere large write down 7 texts of both voices: names, numbers, dates and times were right with both. A company name was the only word that was written down wrongly with the new voice; the sounds it gets are right.

## Kokoro v1.0

Source: the sherpa-onnx `tts-models` release on GitHub.

```powershell
mkdir models\text-to-speech -Force
curl.exe -L -o kokoro.tar.bz2 https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-multi-lang-v1_0.tar.bz2
tar -xf kokoro.tar.bz2 -C models\text-to-speech
del kokoro.tar.bz2
```

The folder name must stay `kokoro-multi-lang-v1_0`.

## Phonon and Pocket TTS (natural and light)

```powershell
uv run python tools\get_voices.py            # both; or name one: phonon, pocket
```

The tool downloads fixed versions from the makers, checks every file, and puts them in place. No account is needed and both work offline. Restart Agent Manager afterwards.

- **Phonon** ([gradium/phonon-31m-en](https://huggingface.co/gradium/phonon-31m-en)) runs inside Agent Manager with its makers' package `ptts`. 42 voices: 15 American, 15 British, 12 characters. It follows the speed setting, from about 86% to 143%.
- **Pocket TTS** ([kyutai/pocket-tts-without-voice-cloning](https://huggingface.co/kyutai/pocket-tts-without-voice-cloning)) runs in its makers' small program, which Agent Manager starts and stops. The same 21 voices in four sizes, each a source of its own. It has no speed setting. Where the records of a voice say nothing about the accent, its name shows only the gender.

Measured on 25 December 2026 (Ryzen 5 5600H, processor only, two threads, other programs open). First sound: from asking until something can be played, with the model loaded. Wrong words: Parakeet wrote down every voice; most of these are other spellings, such as "3.45pm".

| | Loads in | First sound, middle value | Times faster than it plays | Memory | Wrong words |
| --- | --- | --- | --- | --- | --- |
| Phonon | 0.8 s | 0.18 s | 3.6 | 150 MB | 2.3% |
| Pocket TTS | 1.5 s | 0.30 s | 3.1 | 270 MB | 3.6% |
| Pocket-18M | 0.9 s | 0.12 s | 5.8 | 110 MB | 3.4% |
| Pocket-7M | 0.7 s | 0.20 s | 6.6 | 85 MB | 2.1% |
| Pocket-2M | 0.6 s | 0.09 s | 13.6 | 70 MB | 4.6%, and numbers can be hard to understand |

A sentence plays while it is still being made. When the PC is too busy to keep up, the first piece waits longer, so the voice does not stop in the middle.

**Not installed, and why:**
- Copying a voice with Pocket TTS, and all other Phonon models ([4.5m](https://huggingface.co/gradium/phonon-4.5m-en-9voices), [6.8m](https://huggingface.co/gradium/phonon-6.8m-en), [13.3m](https://huggingface.co/gradium/phonon-13.3m-en), [40m](https://huggingface.co/gradium/phonon-40m-en), multilingual, Arabic and more): their makers ask you to accept terms with your own Hugging Face account first, and those Phonon models are for non-commercial use.
- Older versions of Pocket TTS, variants of the same sizes, the large previews (1.3 GB), and Dutch, French, German, Italian, Portuguese and Spanish. There is no Arabic one.

**For a change of versions:** voices and models of Pocket TTS must be of the same time. The voices that its program asks for by itself belong to older models, so Agent Manager names the version (`POCKET_REVISION` in voice_models.py).

## Processor or graphics card

Window → **Models** → **Text to speech**, or the settings of a speech model under **Speech to text**: **Runs on**. Programs can do the same, see [api.md](./api.md#settings-and-models). A loaded model moves at once, or when it has finished.

| Model | Default | Can also run on | Measured on a GTX 1650 |
| --- | --- | --- | --- |
| Kokoro | processor | graphics card, 1.1 GB | "Yes, I heard you.": 0.2 s instead of 0.8 s |
| Supertonic | processor | graphics card, 0.6 GB | The same: 0.4 s instead of 0.8 s |
| SenseVoice | processor | graphics card, 0.15 GB | Not faster: 0.2 s instead of 0.15 s |
| Parakeet | processor | graphics card, up to 0.6 GB | Not faster: 0.5 s instead of 0.4 s |
| Cohere Nano | graphics card | built-in graphics, 1 GB of memory | 10 seconds of speech: 0.45 s instead of 0.2 s |
| Cohere large | graphics card | built-in graphics, 2.3 GB of memory | 10 seconds of speech: 1.4 s instead of 0.6 s |
| Whisper, Whisper Egyptian | graphics card | processor, 1.5 GB of memory | 5 to 10 s a sentence instead of 2 s |
| OmniVoice | graphics card | nothing | |
| Phonon, Pocket TTS, TinyASR | processor | nothing | |

Built-in graphics is the small graphics chip inside the processor. It uses normal memory and takes nothing from the card.

When the card has no room, or fails, a model that can runs in its other place, and the pages say so. While nobody talks, it is tried on the card again every 5 minutes. Tested with a full card, before loading and while a model was working: nothing crashed.

**The files.** Kokoro, Supertonic, SenseVoice and Parakeet need a build of the speech library for the card:

```powershell
uv run python tools\get_graphics_library.py    # downloads 454 MB, keeps about 450 MB; needs OmniVoice installed for NVIDIA's files
```

It copies the installed sherpa-onnx to `engines\sherpa-onnx-gpu` and puts Microsoft's own build of the same ONNX Runtime version under it. Kokoro and Supertonic then make sentences of the same length as before, and SenseVoice and Parakeet the same text, on the processor and on the card. **To go back** to the plain library, delete or rename that folder and restart. Do not use the ready-made `+cuda` package of sherpa-onnx 1.13.8: it is built from other source code, cuts sentences at commas, and Kokoro sounds different and slower with it.

## OmniVoice (NVIDIA card, 4 GB or more)

[OmniVoice](https://github.com/k2-fsa/OmniVoice) needs PyTorch with CUDA, which is too heavy for the main app. It runs with its own Python in `engines\omnivoice\.venv`. Agent Manager starts `engines\omnivoice\worker.py` with that Python only while an OmniVoice voice is selected.

```powershell
cd engines\omnivoice
uv venv --python 3.12
uv pip install --python .venv torch torchaudio --index-url https://download.pytorch.org/whl/cu128
uv pip install --python .venv omnivoice soundfile numpy

# Download the weights into engines\omnivoice\hf (the worker works offline and reads them from there)
$env:HF_HOME = "$PWD\hf"
.venv\Scripts\hf.exe download k2-fsa/OmniVoice
Remove-Item Env:HF_HOME
cd ..\..
```

The known working set is Python 3.12, `torch` 2.8.0 with CUDA 12.8, `transformers` 5.x and `omnivoice` 0.2.1. Pick the PyTorch CUDA build that matches your graphics driver.

On first use of each voice, the worker records a short reference sentence in `engines\omnivoice\voices\` and copies that voice for later sentences, so the voice stays the same. Delete a file there to make a voice again.

**Memory** (measured on 25 December 2026, GTX 1650 with 4 GB, a game open). Loaded the plain way, OmniVoice held 3.1 GB of the card and 3.8 GB while working, with 3.3 GB free. Windows then swapped it in and out, and a sentence did not end within two minutes. The worker now keeps the part that makes the sound on the processor and stores the weights in half size, while every layer still calculates in full size.

| | Plain | Now |
| --- | --- | --- |
| Graphics memory while working | 3.8 GB | 1.4 GB |
| Studying the voice for the first time | 25.7 s | 2.5 s |
| "Yes, I heard you." | not done after 20 s | 5.5 s |
| A sentence of 5 seconds | | 9 to 16 s |

With the same random seed, the sound had the same length and loudness as with full-size weights, and Parakeet wrote down the same words. It also takes about 2.3 GB of normal memory.

## How long a model stays loaded

Window → **Models** → **Settings** of a model → **Stay ready**. For each local model: Automatic, Unload after use, 5 minutes, 15 minutes, 1 hour, or Always loaded, and a button to load or unload it now. Programs can do the same, see [api.md](./api.md#settings-and-models).

| Model | Runs on | Memory | Graphics card |
| --- | --- | --- | --- |
| Kokoro | processor | 550 MB | |
| Phonon | processor | 150 MB | |
| Pocket TTS, 18M, 7M, 2M | processor | 270, 110, 85, 70 MB | |
| Supertonic | processor | 260 MB | |
| Tiny Voca, Egyptian | processor | 300 MB | |
| OmniVoice | graphics card | 2.3 GB | 1.4 GB |
| SenseVoice | processor | 320 MB | |
| Parakeet | processor | 760 MB | |
| Cohere Nano | graphics card | 500 MB | 0.45 GB |
| Cohere large | graphics card | 500 MB | 1.75 GB |
| TinyASR; Arabic; English | processor | 165, 90, 75 MB | |
| Whisper, Whisper Egyptian | graphics card | 420 MB | 1.8 GB each |

This is the default place of each, see [Processor or graphics card](#processor-or-graphics-card). OmniVoice, which can run nowhere else, is not loaded when it does not fit on the graphics card, and the page says so. When it is kept, it is tried again every minute. The speech model you chose goes first.

## Settings of each speech model

Window → **Models** → **Speech to text**, then the **Settings** button of a model. **All models** leads back to the list. You can open the settings of a model without choosing it. Each model keeps its own, also when it steps in as a fallback. **Reset to defaults** resets only the model shown.

| Setting | Whisper, Whisper Egyptian | Groq (both) | Parakeet | SenseVoice | Default |
| --- | --- | --- | --- | --- | --- |
| Language you speak | yes, with Arabic and Automatic | yes, with Arabic and Automatic | English only | English, Chinese, Cantonese, Japanese, Korean, Automatic | English; Arabic for Whisper Egyptian |
| Words to expect (names and terms) | yes | yes | yes, English letters | no | empty |
| Search width (1 to 8) | yes | no | yes | no | 1 |
| Punctuation and digits | always | always | always | yes | on |
| How sure it must be that you are speaking (0.2 to 0.9) | yes | yes | yes | yes | 0.5 |
| Pause that ends a sentence (0.2 to 2 s) | yes | yes | yes | yes | 1 s |
| *Advanced:* Quick mode for short sentences | yes | no | no | no | on |
| *Advanced:* Try again when unsure | yes | no | no | no | on |
| *Advanced:* Guessing freedom (0 to 1) | yes | yes | no | no | 0 |
| *Advanced:* Allow symbols | yes | no | no | no | off |
| *Advanced:* Pull of the expected words (0.5 to 5) | no | no | yes | no | 2 |
| *Advanced:* Catch faint words (off to 4) | no | no | yes | no | off |
| *Advanced:* Processor threads (1 to 8) | no | no | yes | yes | 4 |

- **Cohere Nano and large** have the language (English, Arabic, Automatic and ten more; English for Nano, Automatic for large), a switch that leaves out "uh" and "um" (on), and the two about finding your speech. A change counts from the next sentence.
- **TinyASR** has the Arabic you speak (Egyptian by default, and eleven more), words to expect, the two about finding your speech, and the processor threads (2). Only the threads load it again.
- **Whisper and Groq** take a change from the next sentence. **Parakeet and SenseVoice** are loaded again for most settings, which takes 3 to 5 seconds and waits for a recording to end.
- The defaults are how Agent Manager worked before there were settings, except the pause: it was 0.45 s until 25 December 2026. With 1 second every model tested made fewer mistakes, because sentences are not cut in the middle. Stopping a recording never waits for the pause.
- If a model cannot work with your settings, Agent Manager uses its defaults for that sentence and says so on the page.
- They are saved in `settings.json` under `speech_options`; only changed values are written.

Measured on a GTX 1650, for a sentence of 5 seconds with Whisper: 2.1 s at the defaults, 2.2 s with search width 5, no difference with expected words, about 4 s with Automatic language, and about 6.5 s with Quick mode off.

## Removing a model

Delete its folder and restart Agent Manager. It disappears from the lists.
