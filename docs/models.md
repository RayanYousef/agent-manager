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
│  │  └─ whisper-large-v3-turbo/ggml-large-v3-turbo.bin
│  └─ text-to-speech/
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

## Removing a model

Delete its folder and restart Voice Hub. It disappears from the lists.
