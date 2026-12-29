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
4. **How strict it is** is one slider with 12 steps, see below. **Only my voice** is on from the start.

Your recordings are in `%LOCALAPPDATA%\voice-hub\my-voice` and never leave your PC. **Delete my recordings** deletes them and what was learned.

## When it started by mistake

Open **What started a request**, right below the card. It lists each time something sounded like your word: the time, how sure it was, whether it was your voice, which program used the microphone, and what became of it.

1. **Not for Phantom** (with your own word) marks a request you did not mean. One click, and *Undo* takes it back. These marks show which rule would help.
2. **Hear it** plays the word itself, two seconds at most.
3. The buttons above the list show only what was sent, not sent, or ignored. The list on the right opens an earlier day.

### How strict it is

The slider moves three limits together, and works at once:

| | Further to the left | Further to the right |
| --- | --- | --- |
| The sound of the word | half sure is enough | it must be surer |
| The voice | a little like yours | more like yours |
| Your word in the written text | hardly ever needed | needed more often. Without it you are asked before anything is sent, see below |

Below it you see what this position would have done with **your own** calls: how many false starts it stops, how many real calls it misses, and what one step to each side would change. A request that was sent counts as real, and one that you cancelled as a false start, unless you marked it. It is counted when you move the slider or the list changes.

Some numbers are a range, such as "16 to 20 of 27". A request starts at the first moment that is sure enough, and mostly becomes surer after that. Until 28 December 2026 the list kept only that first moment, so for older cases nobody can say whether a stricter step would still have started. New cases have both, so the range closes with use.

### When a request is held back

If your word is not in the written text, the request may have been ordinary talk. Then Agent Manager says at once: "I didn't send that. Say, send it, or click the sign." You can answer in four ways:

- Say **"send it"** (or "ابعتها") within 25 seconds, without your word. Only these words count. Anything else you say is read on this PC and forgotten.
- Say **"Phantom, send it"**, or say it with the talk button, within 2 minutes and before another request.
- Click the amber sign on the screen.
- Press **Send it** in the list, up to 3 days later, also after a restart.

If you do nothing, nothing is sent. With a muted voice you only get the sign.

**In the middle of a talk with the assistant nothing is held back for a missing word.** That is the case when you heard it, or sent it a request, in the last 2 minutes and no other program uses the microphone. In 26 to 28 December 2026, 7 real calls had no word in the text, and 5 of them came within 80 seconds of the assistant's voice. Of 10 false starts without the word, 9 came after 230 seconds or more. So this rule lets 1 of these 10 through again. That is a small sample.

The voice comes first on the way to the right, because it costs few calls: with 104 cases of one owner, a small sample, step 6 stopped about 4 more false starts than step 4, the old *Strictly*, and missed 1 or 2 more real calls. What the steps further to the right cost is not known yet. Of 13 practice recordings that started at step 4, all started at step 11 and 12 at step 12. That is the best case: a quiet room, and the word was learned from them.

From 1.5 sure on, a word that was not sure enough is in the list too, so you can mark a call that was missed. The check of the written text works with the Cohere speech models only: others may write the word down less reliably. It comes after the recording, so the "Yes?" still sounds. Talk *about* the assistant still starts a request, because the word is in it.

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

- **What started a request** stays in `%LOCALAPPDATA%\voice-hub\wakes` on your PC. Each day is deleted after 14 days with its texts and sounds; of marked ones only the numbers stay. The whole text of a request that was held back is kept there for 3 days, or until you send it or mark it as *Not for Phantom*, so that a restart does not lose it. Of others that were not sent only a few words are written there. The sound of the word is kept only in your own voice, never of a voice that was ignored, and *Keep the sound of the word* switches it off and deletes it. **Delete the list** deletes everything.
- Before the word: at most 14 seconds of sound, in memory only. Of these, only the two seconds of the word itself are kept, in the list above. Nothing else goes to a file, the log or the internet. This also holds when you use an online model for your requests.
- After the word it is a normal request: the text goes to the program that listens, and its model provider. When it hears the word by mistake, that sentence is sent too.

## Sources

- [openWakeWord](https://github.com/dscripka/openWakeWord), [sherpa-onnx keyword spotting](https://k2-fsa.github.io/sherpa/onnx/kws/index.html) and [LiveKit WakeWord](https://github.com/livekit/livekit-wakeword) were compared before this was built.
- The voice print is a [WeSpeaker](https://github.com/wenet-e2e/wespeaker) model, as published by [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models).
- Test speech: [FLEURS](https://huggingface.co/datasets/google/fleurs), Egyptian Arabic and English.
