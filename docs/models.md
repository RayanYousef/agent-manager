# Models and helper programs

The repository has no model files. Download the ones you want and put them in the folders below, inside the project folder. Voice Hub finds them by folder and file name when it starts; restart it after adding a model.

You need **at least one speech model plus Silero** for dictation. For a voice you need Kokoro, OmniVoice, Groq, or just the voices built into Windows.

## Overview

| Model | Job | Download size on disk | Needs | Licence |
| --- | --- | --- | --- | --- |
| Silero VAD | Finds where speech starts and ends | 2 MB | Always needed with a local speech model | MIT |
| SenseVoice | Speech to text, fastest | 220 MB | Nothing special | See the model card (FunAudioLLM) |
| Parakeet TDT 0.6B v2 | Speech to text, more accurate, English | 620 MB | Nothing special | CC-BY-4.0 |
| Whisper large v3 turbo | Speech to text on the graphics card | 1.6 GB, plus about 1.3 GB for its helper program | An NVIDIA card | MIT |
| Whisper Egyptian | Speech to text for Egyptian Arabic mixed with English, on the graphics card | 1.6 GB, and the same helper program | An NVIDIA card | MIT |
| Supertonic 3 | Arabic voice | 139 MB | Nothing special | Model: OpenRAIL-M; code: MIT |
| Kokoro v1.0 | Voice | 365 MB | Nothing special | Apache-2.0 |
| Windows voices | Voice | 0 | Built into Windows | |
| OmniVoice | Voice, most natural | About 8 GB (its own Python with PyTorch, plus 3.2 GB of weights) | An NVIDIA card with 4 GB or more | Apache-2.0 |
| Groq | Online speech to text and voice | 0 | Internet and a Groq key | Groq terms |

Check each licence yourself before you share or sell something that includes a model.

## Folder layout

When everything is installed, the project folder looks like this:

```
voice-hub/
├─ models/
│  ├─ speech-to-text/
│  │  ├─ silero/silero_vad.onnx
│  │  ├─ sensevoice-onnx/model.int8.onnx, tokens.txt
│  │  ├─ parakeet-tdt-v2/encoder.int8.onnx, decoder.int8.onnx, joiner.int8.onnx, tokens.txt
│  │  ├─ whisper-large-v3-turbo/ggml-large-v3-turbo.bin
│  │  └─ whisper-turbo-egyptian/ggml-large-v3-turbo-egyptian.bin
│  └─ text-to-speech/
│     ├─ supertonic-3/duration_predictor.int8.onnx, text_encoder.int8.onnx, vector_estimator.int8.onnx, vocoder.int8.onnx, tts.json, unicode_indexer.bin, voice.bin
│     └─ kokoro-multi-lang-v1_0/model.onnx, voices.bin, tokens.txt, lexicon-*.txt, espeak-ng-data/, dict/, ...
└─ engines/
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
curl.exe -L -o sv.tar.bz2 https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2
tar -xf sv.tar.bz2 -C models\speech-to-text
ren models\speech-to-text\sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17 sensevoice-onnx
del sv.tar.bz2
```

Only `model.int8.onnx` and `tokens.txt` are used. You may delete the other files in that folder to save space.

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

Whisper takes about 2 seconds per sentence and shows no live guess while you speak. On a 4 GB card it cannot run at the same time as OmniVoice.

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

It reads Arabic without vowel marks, and English words inside Arabic. Voice Hub writes numbers and times as Egyptian words first, because the model cannot read digits in Arabic. It takes about 2 seconds for 8 seconds of speech and 265 MB of memory while loaded. Its licence forbids some harmful uses, such as passing the voice off as a real person.

Checked by letting Whisper Egyptian write down 8 sentences: 4% wrong letters for Voice 1, and 13 of 14 English words understood. How natural it sounds was not judged. [Nabra 82M](https://huggingface.co/oddadmix/Nabra-82M-v0.1) was tried too (24% wrong letters, one female voice) and not kept.

## Kokoro v1.0

Source: the sherpa-onnx `tts-models` release on GitHub.

```powershell
mkdir models\text-to-speech -Force
curl.exe -L -o kokoro.tar.bz2 https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-multi-lang-v1_0.tar.bz2
tar -xf kokoro.tar.bz2 -C models\text-to-speech
del kokoro.tar.bz2
```

The folder name must stay `kokoro-multi-lang-v1_0`.

## OmniVoice (NVIDIA card, 4 GB or more)

[OmniVoice](https://github.com/k2-fsa/OmniVoice) needs PyTorch with CUDA, which is too heavy for the main app. It runs with its own Python in `engines\omnivoice\.venv`. Voice Hub starts `engines\omnivoice\worker.py` with that Python only while an OmniVoice voice is selected.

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

## Settings of each speech model

Window → **Models** → **Speech to text**, then the **Settings** button of a model. **All models** leads back to the list. You can open the settings of a model without choosing it. Each model keeps its own, also when it steps in as a fallback. **Reset to defaults** resets only the model shown.

| Setting | Whisper, Whisper Egyptian | Groq (both) | Parakeet | SenseVoice | Default |
| --- | --- | --- | --- | --- | --- |
| Language you speak | yes, with Arabic and Automatic | yes, with Arabic and Automatic | English only | English, Chinese, Cantonese, Japanese, Korean, Automatic | English; Arabic for Whisper Egyptian |
| Words to expect (names and terms) | yes | yes | yes, English letters | no | empty |
| Search width (1 to 8) | yes | no | yes | no | 1 |
| Punctuation and digits | always | always | always | yes | on |
| How sure it must be that you are speaking (0.2 to 0.9) | yes | yes | yes | yes | 0.5 |
| Pause that ends a sentence (0.2 to 2 s) | yes | yes | yes | yes | 0.45 s |
| *Advanced:* Quick mode for short sentences | yes | no | no | no | on |
| *Advanced:* Try again when unsure | yes | no | no | no | on |
| *Advanced:* Guessing freedom (0 to 1) | yes | yes | no | no | 0 |
| *Advanced:* Allow symbols | yes | no | no | no | off |
| *Advanced:* Pull of the expected words (0.5 to 5) | no | no | yes | no | 2 |
| *Advanced:* Catch faint words (off to 4) | no | no | yes | no | off |
| *Advanced:* Processor threads (1 to 8) | no | no | yes | yes | 4 |

- **Whisper and Groq** take a change from the next sentence. **Parakeet and SenseVoice** are loaded again for most settings, which takes 3 to 5 seconds and waits for a recording to end.
- The defaults are how Voice Hub worked before there were settings.
- If a model cannot work with your settings, Voice Hub uses its defaults for that sentence and says so on the page.
- They are saved in `settings.json` under `speech_options`; only changed values are written.

Measured on a GTX 1650, for a sentence of 5 seconds with Whisper: 2.1 s at the defaults, 2.2 s with search width 5, no difference with expected words, about 4 s with Automatic language, and about 6.5 s with Quick mode off.

## Removing a model

Delete its folder and restart Voice Hub. It disappears from the lists.
