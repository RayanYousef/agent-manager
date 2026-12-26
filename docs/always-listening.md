# Always listening: start a request with a word

With *Always listening* on, you say a word of your choice instead of pressing the request button: **"Phantom, what time is it?"** It is **off** until you switch it on.

## In short

- You choose the word, in English or Arabic letters. The default is "Phantom".
- When you stop talking for 1.5 seconds, the request is sent. The buttons go on working as before.
- Until the word is said, everything stays on your PC, in memory, and is thrown away at once.
- You can **teach it your voice** in about two minutes. Then it knows the *sound* of the word, reacts in about 0.1 seconds, hears the word while Agent Manager itself is speaking, and ignores other people.
- It is a convenience and no lock: a voice much like yours can pass.

## What you need

| Way | Needs | Get it with |
| --- | --- | --- |
| **Not taught** (the word is read as text) | Cohere Transcribe 2 Nano, which runs on an NVIDIA card or on the graphics inside the processor | `uv run python tools\get_cohere.py nano` |
| **Taught** (the word is known by its sound) | 61 MB, processor only | `uv run python tools\get_name_sound.py` |

## How to use it

1. Open Agent Manager, **Talking**, card **Always listening**, and switch on **Listen for my word**. The same switch is on Home and in the tray menu.
2. Say the word and your request in one go, or say only the word, wait for "Yes?", and speak. What you say over the "Yes?" is recorded too.
3. A short "Yes?" and the red sign *Listening* tell you that it began. Under *When it hears my word* you can choose a tone or only the sign instead.
4. **To switch it off:** use any of the three switches, or say "Phantom, stop listening" with your own word.
5. **To change the word:** type it under *My word* and press Save. The voices on your PC say it a few times, without a sound, and you are told how often it was understood.

A good word has two or three syllables and is not said every day.

## Teach it your voice

1. Press **Teach it my voice**. It shows what to say: your word 11 times, 4 sentences with it and 5 without it.
2. It learns for about a minute and says how many of your sentences it found.
3. Press **Test my word** and say it ten times. Nothing is sent. It shows what was heard, how sure it was, and what to change.
4. **It hears me: Easily, Normal, Strictly** changes how sure it must be. **Only my voice** is on from the start.

Your recordings are in `%LOCALAPPDATA%\voice-hub\my-voice` and never leave your PC. **Delete my recordings** deletes them and what was learned.

## How it works

Taught:

```
the microphone's last seconds, in memory only
  -> 96 numbers for the sound, every 0.08 s    a small ready-made model (1 MB)
  -> is this YOUR word, as you say it?         small networks that learned from your takes
  -> is it YOUR voice?                         a voice print from the same takes
  -> only then: a normal request, and only now is anything turned into text
```

Not taught:

```
the microphone's last 14 seconds, in memory only
  -> is somebody speaking?            Silero, on the processor
  -> what are the words?              Cohere Nano
  -> is the word among them?          plain rules that compare how words sound
  -> only then: a normal request, from the first word of your sentence
```

The word counts **anywhere** in the sentence, also at the end. So talk *about* it starts a request too.

**While Agent Manager speaks** (taught only): it knows what the PC plays, learns how that sounds at your microphone, takes it away, and looks for the word in what is left. The first reply after a start is weaker, because it has to learn the room first.

## How well it does

Measured on one laptop (Ryzen 5 5600H), mostly with computer voices, so take these as a hint and not as a promise.

| | Not taught | Taught |
| --- | --- | --- |
| Reaction after the word | 0.4 s or more | about 0.1 s |
| Heard | 67 of 71 | 57 of 60, half of them with echo and noise |
| Started by mistake | once in 47 minutes of non-stop talk by strangers | once in 36 minutes |
| Memory | about 780 MB | about 165 MB |
| Processor, all the time | 1.5 to 4% of one core | 2.6% of one core |

## Limits

- **Other people talking at the same time** is the hardest case: many calls are missed.
- **Loud speakers next to the microphone** make it harder to hear you while it speaks. Headphones have no such problem.
- **Calls:** it pauses while another program uses the microphone. A switch lets it listen during calls too.
- **Not tested:** other rooms and microphones, songs, long meetings, and battery use. Switch it off on battery if you want to be sure.

## Privacy

- Before the word: at most 14 seconds of sound, in memory only. No text and no sound goes to a file, the log or the internet. This also holds when you use an online model for your requests.
- After the word it is a normal request: the text goes to the program that listens, and its model provider. When it hears the word by mistake, that sentence is sent too.

## Sources

- [openWakeWord](https://github.com/dscripka/openWakeWord), [sherpa-onnx keyword spotting](https://k2-fsa.github.io/sherpa/onnx/kws/index.html) and [LiveKit WakeWord](https://github.com/livekit/livekit-wakeword) were compared before this was built.
- The voice print is a [WeSpeaker](https://github.com/wenet-e2e/wespeaker) model, as published by [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models).
- Test speech: [FLEURS](https://huggingface.co/datasets/google/fleurs), Egyptian Arabic and English.
