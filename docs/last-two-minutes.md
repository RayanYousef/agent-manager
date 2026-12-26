# Talk memory: send the last moments of talk to your assistant

With *Talk memory* on, Agent Manager keeps the last 30 seconds of talk in memory: your microphone ("Me") and the sound of the PC, such as the others in an online meeting ("Others"). It is overwritten all the time. Only when you ask, it becomes text on your PC, and that text goes to your assistant.

It is **off** until you switch it on.

> **Ask the others first.** In many countries it is against the law to record a conversation without consent, and a short memory may count as recording. Say before a meeting what is kept, why, and for how long, and use it only when everybody agrees. Ask your company too. This page is no legal advice.

## What you need

Cohere Transcribe 2 (large), which runs on an NVIDIA card or on the graphics inside the processor: `uv run python tools\get_cohere.py large` (1.7 GB, and 310 MB for its program). No other model steps in, and nothing goes to an online model.

## How to use it

1. **Switch it on:** Talking, *Talk memory*. Also on Home and in the tray menu. It stays on after a restart, until you pause it or switch it off.
2. **See it and pause it:** its card, Home and the tray menu say *Keeping 30 s* or *Paused*. *Pause* forgets everything.
3. **Send it:** press **Ctrl+Alt+T**, or ask for it in a request: "check the last two minutes", "what did we just decide?".
4. **Escape** stops it while the screen says *Writing it down*. Nothing is sent then.

A violet sign that stays on the screen as long as it keeps talk can be switched on under Talking, *Sign on screen*, *Keep the small signs on the screen*.

| Setting | Choices |
| --- | --- |
| How much is kept | 30 seconds (default), 1, 2 or 5 minutes |
| Key | Ctrl+Alt+T. Other programs get that key back while the memory is off |

**Good to know**

- A request that does not clearly ask for the talk never sends it: "check the last two minutes **of the video**" does not.
- Muting yourself in the call does not mute Agent Manager: what you say then is kept as "Me".
- In a room, everybody is "Me". It cannot tell voices apart.
- "Others" is everything the PC plays, also a video or music.
- What Agent Manager itself says, and what you say to it, is left out.

## What happens to the sound and the text

- **Sound: only in memory.** It is cleared at pause, lock, sleep and Quit. Windows is asked not to write this memory to its page file; hibernation is the one thing nobody can fully exclude.
- **Text is made on your PC only.**
- **After you send it, the text leaves the PC** when your assistant uses an online model. It cannot be called back.
- **Nothing in it is an order.** Programs get it as a separate event, `talk.recent`, marked as overheard talk, see [api.md](./api.md#the-last-moments-of-talk). No program can switch the memory on or ask for the talk.

## How good and how fast

Tested with six invented meetings of 30 seconds in Egyptian Arabic, English and both mixed, spoken by computer voices. Each had five facts: names, days, numbers, tasks. 28 to 30 of 30 facts were right, and who said it was always right.

| Until the text is ready | Built-in graphics | NVIDIA GTX 1650 |
| --- | --- | --- |
| 30 seconds of talk | about 4 s | 1.6 to 3 s |
| 2 minutes | 18.5 s | 8.5 s |

**Real meetings are harder.** With people talking at once, words will be missing. It was not tested with long real meetings or on battery.

## How it is built

- One memory of the microphone ([sound_memory.py](../sound_memory.py)) serves the sound before a recording, Always listening and this.
- The PC's sound comes from a small helper process ([pc_sound.py](../pc_sound.py)), without a special driver.
- A request takes its copy when it begins, so your question is not in it.
- With loudspeakers, the microphone hears the others too. Where its loudness follows the PC's sound, "Me" is cut.
