# Agent Manager (Voice Hub): agent guide

Read this file first. It is enough to use, control or integrate with Voice Hub. Read the code only when you change it.

## What it is

**The name people see is Agent Manager**, chosen by the owner on 26 December 2026. It stands once, in [names.py](./names.py) (`APP_NAME`): use that in every window title, setting, sign and message. The repository is `agent-manager` since the same day. The other technical names stay Voice Hub: settings folder, start file, API, `X-Voice-Key`, process, and the name in this guide and in the code.

Voice Hub is a Windows tray app that turns the owner's voice into text and text into voice, for any program on this PC. Everything runs locally, with no internet.

- **Hearing:** a mouse button starts and stops a recording. The speech becomes text.
- **Speaking:** any program sends text, and Voice Hub says it out loud or returns a sound file.
- **It belongs to no harness.** Programs connect over a small local web API. See [docs/api.md](./docs/api.md).
- **"The owner" is the person whose PC it runs on.** To install it for somebody, follow the steps of the [README](./README.md) and its prompt for AI agents. An installer and downloads inside the window are only planned: [docs/sharing-plan.md](./docs/sharing-plan.md).
- **This repository is public.** Never commit recordings, logs, settings, real messages, names of people or paths of a PC. Notes that are only for the owner go into `docs/private/`, which Git ignores.

## How the owner uses it

| Action | Result |
| --- | --- |
| Click **Mouse 5** (Forward), speak, click again | Dictation: the text is typed at the text cursor. The clipboard gets the whole text once, when the recording stops. With live typing off, the text is pasted (Ctrl+V) at that moment. |
| Press **Escape** while recording | Cancels: the recording stops and nothing is typed, copied or sent. Other apps do not see that Escape. |
| Press **Escape** while the voice is talking | Stops the voice and drops what was still waiting to be said. Other apps do not see that Escape. A switch under Talking turns this off. The tray menu has "Stop the voice" too. |
| Stop within 0.7 seconds of starting | Treated as a mistake and cancelled, the same as Escape. Adjust this under Talking → Starting and stopping. |
| Click **Mouse 4** (Back), speak, click again | A request: the text is not typed. It is sent to listening programs. The clipboard is never touched, so a screenshot copied there stays for the program. |
| Say **"Phantom, ..."** (only with *Always listening* on; off by default) | The same as Mouse 4: a request, sent after 1.5 seconds of silence. |
| Press **Ctrl+Alt+T**, or ask for it: **"check the last two minutes"** (only with *Talk memory* on; off by default) | The last moments of talk go to the assistant as text. With the key it answers on the screen, without a sound. |
| Click the **round sign**, or "What waits for me" in the tray menu | Opens what waits: the review window, or "While you were away" with questions, what was missed and the last requests. The sign is always there; a right-click hides it, and the tray menu or Replies brings it back. |
| Tray icon, double-click | Opens the window. Closing the window keeps the app running. |

While recording, Voice Hub shows a red "Dictating" sign ("Listening" when the word started it), pauses media, mutes other sound, and raises the microphone to 100%. Each of these is a switch in the window.

Windows tells Voice Hub when a microphone or speaker is plugged in, pulled out, turned on or off, or made the default (`listen_devices` in mic_volume.py; nothing checks on a timer). Voice Hub also looks once before each recording (`_follow_devices` in app.py). On a change it reloads the device list and moves to the default microphone. The window has five pages in the menu on the left (`TABS`), in the order of a conversation: Home (is it working, and the settings changed every day), Talking (what happens when the owner speaks), Replies (what happens when it answers), Models (the only page with tabs, `VIEWS`: Speech to text, Text to speech), and Setup, set apart at the bottom (Groq, other programs, finding problems). Open cards hold what may change this week; the rest is in closed groups (`App._group`) whose heading says the present value. **Rules:** a new setting goes on the page of the moment it is about, a rarely needed one into a group; everything about one model goes into the settings of that model (`OnThisPc` in memory_page.py, the options in speech_options.py), never on a page of its own; no new menu entry and no new tab. A setting has one home; only Home repeats the daily ones. After a setting is saved, `Settings.on_change` calls everything that shows it (`App._followers`), so two controls never disagree and a change by a program, the tray or the assistant window is seen everywhere: add a new setting that is shown in a heading there. Use `card` and `switch` from `_cards`, and `SliderRow` and `ChoiceRow` from ui_widgets.py, so controls line up. `--tab=` also takes the names of tabs, of groups and of all older pages (`PLACES_IN_WINDOW`); keep them working. `KeyboardFocus` marks the control the keyboard is on. The mouse wheel changes a slider or a list only after a click on it (`WheelGuard` in ui_widgets.py); before that it scrolls the page.

The sign on the screen has a place (`sign_place`: six fixed places or "Where I dropped it" with `sign_x`, `sign_y`) and a lock (`sign_locked`: it cannot be dragged and clicks pass through it). It never takes the keyboard focus, or the dictated text would land in the wrong place.

The voice loudness (`voice_loudness`, 100 to 1000%) lifts the quiet parts of the voice up to that much and holds the strong parts under the ceiling, so it gets louder without crackling (`louder` in speaker.py). Above 300% it sounds less and less natural, and the slider says so. "The voice sounds worse" or "other programs no longer get quieter" is first of all a look at `voice_loudness` and `others_volume` in settings.json: on 25 December 2026 both stood at the top end of their sliders (1000% and 100%), and nothing else in the settings was wrong. The real cause was the next point. By themselves the voices differ by 7 dB; `Evenness` in speaker.py learns how strong each one speaks and brings all to about -20 LUFS, so 100% is equally loud for every voice.

**Voice Hub's own level in the Windows volume mixer.** Windows remembers a volume per program file, also after the program closed. On 25 December 2026 the voice was heard at 7%: another copy of Voice Hub had turned `pythonw.exe` down as "another program", and it was never put back. So `duck.py` treats every python of Voice Hub's own folder as Voice Hub and leaves it alone, corrects its own level when it is one that only ducking sets (`_by_mistake`; the owner's hand gives whole percents), and keeps the real level of a program that closed while it was turned down in `volume-owed.json` until it is back. The voice plays through the Windows default speaker, FxSound included; the owner wants it that way.

A Groq voice is asked for sentences joined into pieces of up to 200 letters, the first piece short (`join_sentences`), and Groq's silence around each answer is cut to a short pause (`trim` in groq.py); one request per sentence left about 1.2 s of silence between sentences. After a reply the speaker stays open for `LINGER_SECONDS`, so a reply that follows plays on without closing and reopening it, and the other programs stay turned down for that long.

**Home** ([home_page.py](./home_page.py)): `QuickSettings` has the voice (the one last used in each voice model, from `voice_by_source`, then "All voices..."), the way replies come, the avatar, the speech model and the talk buttons. `Warnings` shows what is wrong only while it is true, each line with a button that fixes it (`App._paint_warnings`): the voice is muted, no backup for the speech model, a Groq model without a key or on hold, no connection for programs. A line under the status says when a backup did the last work.

The Home page's status card shows each online service as a pill (`service_status.py`): green up, amber on hold (Groq's limit is used up; the tooltip says when it should be back), red down, blue checking. Every real Groq request reports to it (`groq.report`); clicking a pill or Check now asks once with a tiny request, and does so 3 s after start. A voice found on hold puts the speaker's Groq hold on too, and a voice found working lifts it.

Settings per speech model (Models → Speech to text, the Settings button of a model): each model lists its options once, in its `SPEECH_MODELS` entry in transcriber.py, made from the `Option` objects in [speech_options.py](./speech_options.py). [model_settings.py](./model_settings.py) draws whatever is declared, so a new model or option appears by itself. Only changed values are saved, in `speech_options` as `{model key: {option key: value}}`; every read goes through `Option.clean`, so a bad saved value becomes the nearest safe one or the default. Whisper and Groq get their options with each request (`whisper_fields`, `groq_arguments`), so a change counts from the next sentence. SenseVoice and Parakeet read theirs while loading (`load_arguments`); the app loads them again 1.2 s after the last change, never during a recording. A fallback model uses its own settings. When a model fails with changed settings it is tried once more with its defaults, and the page says so (`settings_refused`). The two options for finding speech belong to Silero and come from the chosen model, not from a fallback. Never pass an unchecked value to sherpa-onnx: it ends the whole program on some bad ones.

**Always listening** ([always_listening.py](./always_listening.py), [calling.py](./calling.py); the comparison, the measurements and the limits are in [docs/always-listening.md](./docs/always-listening.md)): `AlwaysListening` reads the microphone's one memory (`MicMemory.memory`, [sound_memory.py](./sound_memory.py)), finds speech (Silero), lets Cohere Nano read it (`Ear`, a helper process of its own on the built-in graphics, so it takes nothing of the card and never blocks the model that writes the request), and starts a request when the word is in it (`Call.said_in`; anywhere counts). The request is an ordinary recording (`App._toggle(False, by_name=True)`) that begins with `said_so_far` and ends after `listen_pause`; `_on_finished` takes the word off, so "Phantom, stop talking" reaches the programs as "Stop talking". Rules: what was not a call is never stored, logged, shown or sent, also not at debug level; `Ear` is always a local model, whatever is chosen for requests; it is deaf while a talk button records and while another program records, and an untaught word also while Voice Hub sounds; nothing stands on the screen while it listens (the owner decided this on 26 December 2026; see "The small sign" below), so the sign of a recording ("Listening", also with `show_indicator` off) must come at once when the word is heard, before the microphone is opened (`_start_by_name`). **The cue** ([listening_cue.py](./listening_cue.py), `listen_cue`: "Yes?", a tone, or none; none while replies are silent or muted): `_word_was_said` plays it from the listener's thread. The recording is opened by `on_over`, because it mutes the PC, and `said_so_far` takes the cue out of the microphone's memory; while it sounds the listener counts nothing as the owner's words. It must cost nothing while it waits: the output is open but not started, and there is no timer. It is not in the web API on purpose: no program may switch the microphone on. **The word by its sound** ([name_sound.py](./name_sound.py), [teaching.py](./teaching.py), [teach_page.py](./teach_page.py)): once the owner taught exactly the word in `listen_word`, `App._use_learned` gives the listener a `NameEar`, a helper process with Google's speech embedding and five tiny networks learned from the owner's takes. Then nothing is turned into text to find the word, and `Ear` is not loaded. The owner decided this on 26 December 2026: do not bring text back into that way. A second check by text was allowed later and measured: it drops real calls in noise, so it was not built. Without a taught word the way with text goes on working. `NETWORKS` and `steady` (sure two times in a row) each halved the false starts; measure both misses and false starts before you change them. `held` makes the listener deaf while the owner teaches; `trial` reports tries and starts nothing. Only the takes of the guided steps are ever recorded, in `my-voice` beside the settings, and only after the owner pressed the button. New spellings of a word belong into `sound` in calling.py with a line in tests/testcalling.py; keep "فندم" and "فانتوم" apart. **While Voice Hub sounds** a taught word is still heard: [own_voice.py](./own_voice.py) subtracts what the PC plays (`PcSound`, shared with the talk memory: `start(seconds, who)`) from the microphone's sound, finds the delay by comparing both, and keeps the learned room between replies. It must only subtract: suppressing what is left, as WebRTC does, loses half of the calls. `somebody_spoke` guards against the own voice, also when a reply says the word. `App._word_was_said` stops the voice before anything else. **Only the owner's voice** ([voice_print.py](./voice_print.py), `listen_only_me`): compared when the word was recognised and before anything is shown; `LIKE` is generous on purpose, and when the comparison fails everybody counts.

**Talk memory** ([talk_memory.py](./talk_memory.py); how it works, the measurements, the limits and the law are in [docs/last-two-minutes.md](./docs/last-two-minutes.md)): the microphone ("Me") and the PC's sound ("Others") of the last `talk_seconds`, in memory only, and turned into text only when the owner asks. There is one memory of the microphone for everything: who needs more of it says so with `MicMemory.keep(who, seconds)`; never open the microphone a second time. The PC's sound comes from a helper process ([pc_sound.py](./pc_sound.py)), so its Windows sound objects never meet those of the app; with FxSound it listens to the real output behind it, or everything would be heard twice. A request takes its copy when it BEGINS (`TalkAsking.request_begins`), so the request is not in it, and drops it when `asked_seconds` ([talk_request.py](./talk_request.py)) says it was about something else. The words go out as `speech.finished` with an id, the talk follows as `talk.recent`. Rules:
- No sound and no text of it goes to a file, the log (at any level), `send_to`, the messages in `assistant.json` or an online model. The log has only lengths and times. `Dictation.read_with` uses Cohere large and nothing else: no fallback.
- `TalkMemory.forget` clears everything at pause, lock, sleep ([session_watch.py](./session_watch.py)) and Quit, also copies that were taken. After lock and sleep it goes on by itself; `talk_paused` survives a restart.
- Voice Hub's own voice, and what the owner says to Voice Hub, are left out (`leave_out`).
- Whether it keeps or is paused, and the way to pause it, must be in its card and in the tray menu: no sign says it. The key is taken from other programs only while it is on.
- When in doubt `asked_seconds` says no: what it says yes to sends other people's words. New wordings need a line in tests/testtalkrequest.py, in both lists.
- It is not in the web API on purpose: no program may switch it on or ask for the talk.

**The small sign** ([listening_sign.py](./listening_sign.py)) shows only short messages that go away by themselves: what became of the talk, and a problem of Always listening or Talk memory. A problem must last 3 seconds, is said once, and is said again only when it had gone away (`App._look_for_problems`); a pause for a call is no problem. `steady_signs` (Sign on screen, off by default) brings back the two steady parts for both features, with their clicks. Do not put anything steady on the screen without it.

**What stays in memory** (Models, the settings of a model, Stay ready; `keep_loaded`, [model_memory.py](./model_memory.py)): each local model is on "auto", a time, or "always". Only values other than "auto" are saved. `ModelMemory` has the one thread that loads ahead and unloads by time; it works through a `Holder` per model, registered by `Speaker.keep_in` and `App._register_speech_models`. A new local model needs an entry in `MODELS` with its measured size. "auto" is how it always was: the engine of another voice is unloaded when a voice speaks (`Speaker._automatic`), except that a voice that only stands in for OmniVoice no longer unloads it. An unloaded speech model loads while the owner speaks (`Dictation._load_early`). Models held beside the chosen one are in `Transcriber._backups`, for fallbacks and for kept ones; `take` and `adopt` hand them on when the model changes. Before a model goes on the graphics card, `make_room` unloads what is not needed or raises `NoRoom`: a card that is too full makes everything on it many times slower.

**Processor or graphics card** (Models, the settings of a model, Runs on; `runs_on`): each `LocalModel` says where it can run and what it needs there. Every load of a model that can use both goes through `ModelMemory.load_on`, which makes room, and falls back to the processor when there is none or the card fails; `tick` moves a model after a new choice, and back to the card when there is room again. The defaults are where each model always ran; the owner decided on 25 December 2026 that the processor stays the default, so do not change them. The names of the two Whisper models say "graphics card" and are also their saved names: `name_and_note` in model_settings.py leaves that part out, because the line below says where a model really is. `sherpa_onnx` is imported only from [speech_library.py](./speech_library.py), which takes the copy in `engines/sherpa-onnx-gpu` when it is there. That copy is the installed library on Microsoft's GPU build of the same ONNX Runtime. Never use the ready-made `+cuda` package: Kokoro sounds different with it. See [docs/models.md](./docs/models.md#processor-or-graphics-card).

**The Cohere models** ([cohere.py](./cohere.py)) run in a helper process each, over its input and output. An answer that says `refused` is about one sound: the next model of `speech_chain` hears that sentence and the model stays. Anything else ends the helper. `Transcriber.resting` then holds the reason: no sentence waits for a model that cannot be loaded, the fallback takes over at once, the Home page says so, and `load_early` tries again at a recording at least a minute later. At the start the owner can speak before the model is loaded; the first sentence waits for it. Their second place is `BUILT_IN`, not the processor (`LocalModel.other`): on the processor they are unusable. Nano is on the card by default because the reply after a recording was 0.3 to 0.5 s later on the built-in graphics.

**The pause that ends a sentence** is 1 second for every model (`pause_seconds`, decided by the owner on 25 December 2026). Do not shorten it for speed: stopping a recording never waits for it (`finish` flushes the detector). A slow model guesses less often while the owner speaks (`PREVIEW_SHARE` in dictation.py).

**Phonon and Pocket TTS** ([voice_models.py](./voice_models.py)) play a sentence while it is made: `Speaker._make_small` hands `Part`s to playback through a `_Sink`, cut by `Pieces` so that `strength` is the same as for the whole sentence. Kokoro stays loaded when they speak. A new size or model is one row in `VOICE_MODELS`, one in `model_memory.MODELS`, and its files in tools/get_voices.py. In `MODELS` a longer key (`pocket-7m`) comes before the shorter one (`pocket`), because programs match a voice to the first key it starts with.

**OmniVoice must not make the owner wait.** A reply waits at most 30 s for it to load (`OMNIVOICE_WAIT_SECONDS`), then the next voice speaks and it goes on loading. A sentence gets 20 s plus 0.2 s a letter; after that it is stopped and not asked for 10 minutes. Do not raise these: when it is too slow, look at the memory of the graphics card first. How its worker fits in 1.4 GB is in [docs/models.md](./docs/models.md#omnivoice-nvidia-card-4-gb-or-more).

**Settings through the API** ([remote_control.py](./remote_control.py)): `Control` checks a request and `App._apply_remote` makes the change with the window's own functions, on the window's thread. Add a setting to `SETTINGS`, `_checked` and `_apply_remote`, and to docs/api.md. The voice-assistant plugin of DSH builds on this format; do not change it alone.

**The assistant window** ([assistant_window.py](./assistant_window.py)) replaced the reply box and the mini chat. The *small view* comes by itself when a reply is shown or a program asks a question; it can never take the keyboard focus (`WindowDoesNotAcceptFocus`), closes by itself when its time is over and the voice has finished, and stays while a question is open. The *full view* (tray, or a click on the small one) has the tasks, all messages, the character and a text box. `Assistant` holds both and decides the mood: listening (the owner records a request) and talking win, then the program's own mood; without a program it is calm. With `voice_output` at "Speak out loud" a reply is only heard and the small view does not come; only a question brings it. **Text only and muted are two things.** Text only (`voice_output` "Show on screen, no sound", the saved text) makes no voice at all; muted (`voice_muted`, the Voice button) plays it at volume 0, so it can be heard again at once. They are shown apart everywhere: the button says "Text only" or "Muted", the full view's box follows only text only. The ways out of text only (the tray, the full view's box, the Voice button) all go through `App._leave_silent`, back to what `voice_output` was before, kept in `voice_output_before_silent`; with nothing kept, "Speak and show". Its time (`caption_seconds`) counts from the moment a reply is shown, but `Assistant._look` holds it while `App._voice_coming` says there is a voice (being made, in the queue or speaking) and at least `AFTER_VOICE_SECONDS` after it. Voice off and text only are no voice to wait for, and a voice without any sign of life for `VOICE_SILENT_SECONDS` counts as finished, so nothing hangs open. `caption_auto_close` off (the switch "Close by itself") keeps a reply until the owner closes it. Rules worth keeping: the global Escape closes a reply but never a question, and is not taken from other programs while only a question is open; the keyboard focus never moves to an answer button by itself; the buttons of a question are always in sight; text from programs is shown as plain text.

What it shows is in an `AssistantStore` ([assistant_board.py](./assistant_board.py)), which checks everything a program sends and keeps it in `assistant.json`. The program owns the board and the words, Voice Hub only shows them. The format is in [docs/api.md](./docs/api.md#the-assistant-window); do not change it alone, the voice-assistant plugin of DSH is built on it.

**Words to expect** (Talking → Words to expect, `assistant_words`): the list a program sent plus what the owner added. `Transcriber._chosen` puts them behind the owner's own words of the model, cut to `MOST_LETTERS` and `MOST_PIECES`.

**Nothing slow while a reply appears.** Until 25 December 2026 each reply blocked the window's thread for 0.7 to 2.1 seconds, and with it Voice Hub's mouse and keyboard hooks, so the mouse of the whole PC stood still. The causes were a list of 100 messages in the closed full view that was built again at every reply, its style sheet that was set again at every change of mood, and turning the other programs down. Keep these rules: a closed full view is only marked (`Assistant._stale`) and drawn when it opens (`fill_full`); `FullView._draw_messages` changes only the rows that changed, and only while the Messages tab is open; the mood's colour goes to the parts in `Panel.tinted`, never through the list of messages; `Duck` hands its work to the sound thread with `audio_thread.later` and does not wait, except when the app closes.

**Four looks of the small view** (Replies, and "Reply window" on Home; `window_look`, [window_looks.py](./window_looks.py)): "now" is the large window; "one-sentence", "slim" and "small-sign" cover less of the screen. It is one window (`SmallView`) for all of them. `_arrange` shows the parts that are needed, and `shape` says what is there: the card, the spoken sentence, or the sign. Keep these rules:
- A question always brings the card with all its buttons, above it at most the sentence that is spoken now.
- When no voice reads a reply (text only, muted, or no voice came within `NO_VOICE_MS`), the whole text is there (`whole`).
- The sentence and the sign let clicks through (`_let_through`). Windows can only do that for a whole window, so a second window that is almost invisible, `Grip`, takes the mouse above the wave or the sign. After the switch the window must be painted again, or Windows goes on sending clicks past it.
- Every part that is no button and no text to select moves the window (`_hold`), a press that does not move is a click, and six dots show where to hold it. On 26 December 2026 only a narrow piece could be dragged, and nothing showed it. While the voice reads a reply, its text moves the window too: the mark is a selection, and Qt would drag that text away instead.
- No look ever covers the sign that says the microphone is listened to (`keep_clear_of`).
- `Flow` sets its own height. Without that the second row of buttons was cut off when a question came while no window was open.

To see real windows without disturbing the owner, start the test program on a Windows desktop of its own (`CreateDesktopW`): Qt's test mode draws other fonts and knows nothing about clicks that go through.

**Avatar or voice wave.** `assistant_character` alone says which: "none" is the wave ([wave_view.py](./wave_view.py)), anything else a character. `App._set_avatar` is behind all four switches (Home, Replies, the tray, the full view) and `_sync_avatar` keeps them equal; `assistant_character_before` only remembers which character comes back. Without a character that can be shown the wave is there too. The wave moves with the microphone while a request is recorded and with the voice while it speaks; at rest it runs no timer.

**Characters** (Replies, [characters.py](./characters.py), [robot_view.py](./robot_view.py)): each folder in `assets/characters/` is one, described in [its README](./assets/characters/README.md). Missing or damaged files give no picture and a line in the log, never an error. It draws only while visible, 10 to 20 pictures a second, and stands still with `assistant_effects` off or Windows animations off. Measured on 23 December 2026 at 125% scaling: 0.3 to 1.7% of the processor while visible, nothing while hidden. Keep it below 5%. The folder `winged-robot` and pictures of it must never be uploaded: they are in `.gitignore`.

**If it fails** (a group on each tab of Models, `voice_chain` and `speech_chain`, edited with [chain_editor.py](./chain_editor.py)): the voice a reply asks for is tried first, then `voice_chain` from the top (default Groq Austin, then Kokoro Michael, both male); dictation tries the chosen model, then `speech_chain` (empty: the first local model). Entries this PC cannot use are skipped, and only usable ones are offered. `groq_fallback` off tries only the first; it is one switch for both, shown in both groups. When the list holds nothing but the chosen model, nothing takes over: the group and the Home page say so. After Groq refuses for its limit it is skipped for at least 30 minutes (or as long as Groq says), after other failures for 2 minutes; a reply keeps the voice it started with. The Home status card says so while a backup is working.

**A reply in pieces.** A program may send a reply sentence by sentence while it is being written (`speech` in `POST /speak`). Each piece is a `_Speech` of its own in the queue, so an open reply never blocks the queue, unloading a model, or another text; `_Reply` in speaker.py only joins them: the text so far, the voice of the first piece, and whether the owner stopped it (`_stop_locked` marks all, later pieces are dropped). The window and the store always get the whole text so far with its `message_id`. `SmallView.fill`, `FullView.fill_talk` and `_draw_messages` then only change the text of the row that is there: drawing everything again for every sentence would bring back the freeze.

**What stays in view.** `Follower` in assistant_window.py: a new reply begins at the top of the small view, and the view follows the voice through a long one (`Speaker.on_place` tells which letters are spoken; it never scrolls up). With text only, a reply that grows shows its end. Who scrolled up is left alone until they are at the end again or say something (`_follow_own`). Call `settle` before you set a scroll bar: Qt knows the new height only a moment later, and the bar then stops at the old end.

**The spoken sentence is marked** in the assistant window (`Assistant._mark`): the label's own text selection, so only that label is painted again and nothing is laid out. A selection the owner made is left alone. [marking.py](./marking.py) finds the sentence by its letters, because the message list keeps the marks and lines the voice does not read. Programs get the same moments as the event `speaking.sentence`. Measured with 100 messages: 7 ms a sentence, against 3 ms without the mark.

**Ready phrases** ([ready_phrases.py](./ready_phrases.py), `POST /phrases`): sounds made ahead, one at a time, only after 3 quiet seconds and only with a model that is in memory already. Measured with real models: 1 to 10 ms to the first sound, against 600 to 800 ms (Kokoro) and 90 to 210 ms (Phonon) made anew.

Arabic text to speech: the source `Supertonic (Arabic)` has ten voices and reads English words inside Arabic. `Tiny-Voca (Egyptian)` ([tinyvoca.py](./tinyvoca.py)) has two, sounds Egyptian and is many times faster. It runs in a helper process, because it needs another version of ONNX Runtime than sherpa-onnx, and loads there by itself when it is the `arabic_voice` (`warm_up_arabic`). Its text front end is its makers' code in `engines/tiny-voca`; do not send it words spelled out by arabic_numbers.py, it reads digits itself. Whatever it cannot say, Supertonic says (`arabic_stand_in`), for five minutes after its program stopped or hung, and app.log has the reason. With `arabic_auto` on (Models → Text to speech → Arabic text, off by default) a text that is at least a third Arabic letters is read by `arabic_voice`, whatever voice is chosen or asked for, unless that voice reads Arabic itself (`_reader` in speaker.py). In sherpa-onnx, set `GenerationConfig.extra` as a whole dict: `extra["lang"] = ...` changes only a copy and the text is then read as English.

Speech that is playing moves to the new default speaker and goes on (`swap_output` in speaker.py). With no microphone at all it shows a message instead of recording silence. It never records from the virtual cable.

After a normal stop, Voice Hub keeps the microphone open for 500 ms by default. Set the delay under Talking → Starting and stopping. The same setting applies to dictation and voice requests.

## How a program uses it

All addresses are on `http://127.0.0.1:47800` and need the header `X-Voice-Key`. The key is `speak_key` in the settings file below. Full details and examples: [docs/api.md](./docs/api.md).

| Goal | Call |
| --- | --- |
| Hear what the owner says and track playback | `GET /events` (server-sent events) |
| Be called with a finished Mouse 4 request | Set `send_to` in the settings (Setup → Other programs) |
| Say a text out loud, with an optional voice and speed | `POST /speak` |
| Stop speaking | `POST /stop` |
| Get a text as a sound file | `POST /synthesize` |
| Let the owner answer a list, questions, a report or a plan in the review window | `POST /reviews`, `GET /reviews/{id}` |
| List voices, check state | `GET /voices`, `GET /status` |
| Read or change the voice, speed, speech model, and how long models stay loaded | `GET /settings`, `POST /settings` |
| See, load or unload the local models | `GET /models`, `POST /models/load`, `POST /models/unload` |

## Start, stop, check

Run from the project folder.

```powershell
.\start-voice-hub.cmd            # start with the window
.\start-voice-hub.cmd --tray     # start hidden in the tray
.\start-voice-hub.cmd --tab=Replies # start on one page, tab or group
uv run python tests/check_transcriber.py <file.wav>   # test hearing with a 16 kHz mono 16-bit WAV
uv run python tests/run.py                            # all tests, each file in a process of its own; or name files
                                                      # (all in one process make too many windows, and Qt ends it)
```

- It also starts with Windows, from a shortcut in the Startup folder.
- Only one copy can run. A second start shows a message and exits; with `--tray` it exits without one.
- To stop it: tray icon, Quit. Ended in any other way, it comes back after two seconds, see below.
- After changing code, restart the app. There is no hot reload.
- **AI agents: restart the owner's app only with `.venv\Scripts\python.exe tools\restart.py`, never with `start-voice-hub.cmd` or any other start from your own shell.** What your shell starts belongs to your session and is ended when the session closes, also with `start`. On 25 December 2026 Voice Hub vanished twice that way, seconds after the agent's turn ended, and the owner missed replies. The script waits until nothing is recorded or spoken and no reply is owed, and starts the app through Explorer. Before it ends the app it makes sure that the watcher runs, so Voice Hub comes back even when your session, and the script with it, ends in between. Look at `GET /status` before you end your turn: never leave Voice Hub closed. A test copy may be started from your shell: it should end with your session.
- **It starts again by itself after any end that was not Quit** ([watcher.py](./watcher.py)): the app starts a small program through Explorer that sleeps until the app's process ends. At most three times in ten minutes; then a message on the screen says why. Off: Setup, Finding problems, "Start again by itself after an unexpected end" (`start_again`). So ending the process does not stop the app, only Quit does. `tools/restart.py` first checks that the code can be loaded, and changes nothing when it cannot. After a change in `watcher.py`, end the `pythonw.exe` with `watcher.py` in its command line before the restart, so the new one is used. A test copy (`VOICE_HUB_INSTANCE`) has a watcher only with `VOICE_HUB_WATCH=1`.
- When the app was gone: look in `app.log` at the next start. `last-run` says how the run before ended (Quit, `tools/restart.py`, Windows, or without Quit) and which program started this one.
- To try a change beside the owner's running app: set `LOCALAPPDATA` to an empty folder whose `voice-hub\settings.json` has another `speak_port`, other shortcuts (such as `{"key": 126, "mods": ["Ctrl", "Alt", "Shift"]}`; one that is not valid silently becomes the owner's mouse button, so look at `GET /settings/shortcuts` first), `voice_muted` true and `keep_mic_level` false, set `VOICE_HUB_INSTANCE=-test`, and use the normal launcher. Windows of a copy started from a background service are never visible; start it in the owner's session.

## Files outside the project

All in `%LOCALAPPDATA%\voice-hub\`:

| File | Holds |
| --- | --- |
| `settings.json` | Every setting, including `speak_port` and `speak_key`. Read at start; the window writes it. |
| `assistant.json` | The assistant window: the last board, the messages and the words. `assistant.bak` is the copy before it. |
| `app.log` | The app's log. Look here first when something fails. |
| `reviews.json`, `seen.json` | The requests for the review window with the owner's draft answers, and which news was seen. `reviews.bak` is the copy before it. |
| `running.json` | Exists from the start until Quit. Still there without a reason at the next start: the app was killed or crashed. See [last_run.py](./last_run.py). |
| `start-error.txt` | What the last start by the watcher wrote when it failed, such as a code error. |
| `crash.log` | Written when Windows kills the app: the line each thread was running. Lines with code `0x8001010e` and no crash after them are harmless noise. |
| `omnivoice.log`, `pocket-tts.log`, `cohere.log` | Output of the OmniVoice, Pocket TTS and Cohere helper processes. |
| `volume-state.json` | Exists only while other programs are turned down for the voice. Used to put their volumes back after a crash. |
| `sound-state.json` | Exists only while sound is muted for a recording. Used to restore sound after a crash. |

`app.log` also records every microphone volume change made by another program, as a `WARNING` line with the time, the old and new level, and the programs that had the microphone open.

## Layout

| File | Job |
| --- | --- |
| [app.py](./app.py) | The window, the tray icon, the mouse buttons, and the wiring of all parts. |
| [directions.py](./directions.py) | Arabic and English together: each paragraph is laid out in the direction of most of its words. `Text` is the label for everything that is said (use `words()` in the assistant window), `follow_typing` does the text box. No hidden direction marks in a text that can be copied. |
| [watcher.py](./watcher.py) | Starts the app again when it ended without Quit. Also the locks that prevent two copies, and starting a program through Explorer. |
| [last_run.py](./last_run.py) | Says in the log how the run before ended and who started this one. |
| [dictation.py](./dictation.py) | Records the microphone and types the text. |
| [transcriber.py](./transcriber.py) | Speech to text: Silero voice detection plus the speech model the owner picked (SenseVoice, Parakeet, Cohere Transcribe, Whisper or Whisper Egyptian, listed in `SPEECH_MODELS`). Whisper runs in a helper program, `engines/whisper-cpp/Release/whisper-server.exe`, on the graphics card; it takes about 2 seconds per sentence, has no live guess, logs to `whisper.log`, and does not fit on a 4 GB card beside OmniVoice. A sentence ends at a pause; 2 minutes is only a safety cut. |
| [always_listening.py](./always_listening.py), [calling.py](./calling.py) | Always listening: when a request starts and ends by itself, and whether something was said to the assistant. |
| [own_voice.py](./own_voice.py), [voice_print.py](./voice_print.py) | Taking Voice Hub's own voice out of the microphone's sound, and telling the owner's voice from others. |
| [listening_cue.py](./listening_cue.py) | The "Yes?" or tone when the word was recognised, and taking it out of the recording. |
| [listening_page.py](./listening_page.py), [listening_sign.py](./listening_sign.py) | Its card on the Talking page with the check of a new word, and the small sign: short messages, and with `steady_signs` a green part for the owner's word and a violet one for the talk memory. |
| [sound_memory.py](./sound_memory.py) | The newest seconds of one sound source, always overwritten. One for the microphone, two for the PC's sound. |
| [talk_memory.py](./talk_memory.py), [talk_asking.py](./talk_asking.py), [talk_request.py](./talk_request.py) | Talk memory: keeping, forgetting and writing it down; the way from the owner's asking to the event; whether a request asks for it. |
| [pc_sound.py](./pc_sound.py), [session_watch.py](./session_watch.py), [talk_page.py](./talk_page.py) | The PC's own sound (with its helper process), noticing lock and sleep, and the card on the Talking page. |
| [cohere.py](./cohere.py) | The Cohere speech models: the helper process that runs them, and the app's side of it. |
| [assistant_window.py](./assistant_window.py), [assistant_board.py](./assistant_board.py) | The assistant window, and what it knows. |
| [window_looks.py](./window_looks.py), [look_page.py](./look_page.py) | The four looks of the small assistant view with their small parts, and the choice between them on the Replies page. |
| [waiting.py](./waiting.py) | Puts the next six together, and decides when a window may open by itself. The rules are at its top. |
| [reviews.py](./reviews.py) | What programs want answered: the store, its rules, and the addresses under `/reviews`. No window in it. |
| [review_ask.py](./review_ask.py) | Questions to the helper while reading, answered under a point or in a note. The store keeps them (`ask`, `answered`); a program answers. |
| [review_window.py](./review_window.py), [review_parts.py](./review_parts.py), [review_page.py](./review_page.py) | The review window in its three looks, their parts, and the pictures for the choice on the Replies page. |
| [pc_watch.py](./pc_watch.py) | What Windows tells by itself: another window in front, the whole screen taken, the microphone in use, a game pad moved. |
| [seen.py](./seen.py) | Whether the owner is there, and what they have not seen yet. |
| [plan_text.py](./plan_text.py), [plan_notes.py](./plan_notes.py) | A plan or report as one text to read and select, laid out in parts; the notes on it, their list, and what became of them. |
| [away_sign.py](./away_sign.py), [away_view.py](./away_view.py) | The round sign, and "While you were away". |
| [names.py](./names.py) | The name people see. |
| [robot_view.py](./robot_view.py), [characters.py](./characters.py) | Drawing the character, and loading it. |
| [wave_view.py](./wave_view.py) | The voice wave that takes the character's place while the avatar is off. |
| [home_page.py](./home_page.py) | The quick settings and the warnings on the Home page. |
| [words_page.py](./words_page.py) | The list of words to expect. |
| [speech_options.py](./speech_options.py) | What can be set per speech model: the `Option` type, safe values, and the option lists. |
| [model_settings.py](./model_settings.py) | The list of models on both tabs (`ModelList`) and the settings of one speech model (`ModelSettings`), drawn from those lists. |
| [voice_page.py](./voice_page.py) | The settings of one voice model. |
| [ready_phrases.py](./ready_phrases.py) | Short phrases whose sound is kept ready. |
| [speaker.py](./speaker.py) | Text to speech. Local sources: Kokoro, Phonon, Pocket TTS, Supertonic (Arabic), Windows, OmniVoice; Groq is online. |
| [model_memory.py](./model_memory.py), [memory_page.py](./memory_page.py) | How long each local model stays loaded, and the card "On this PC" in the settings of a model (runs on, stay ready, load, unload). |
| [tinyvoca.py](./tinyvoca.py) | The Egyptian Tiny Voca voices: the app's side and the helper process. |
| [voice_models.py](./voice_models.py) | Phonon, Pocket TTS and Tiny Voca: files, voices, how they run, and cutting a sentence that is still being made. |
| [place_page.py](./place_page.py) | The choice between processor and graphics card for one model. |
| [speech_library.py](./speech_library.py) | Which build of sherpa-onnx the app uses. |
| [remote_control.py](./remote_control.py) | The settings and models part of the web API. |
| [arabic_numbers.py](./arabic_numbers.py) | Numbers and times in an Arabic text as Egyptian words, because the Arabic voice cannot read digits. |
| [tools/convert_whisper.py](./tools/convert_whisper.py) | Makes a whisper.cpp model file from a retrained Whisper turbo. Used once per model, not by the app. |
| [tools/get_voices.py](./tools/get_voices.py), [tools/get_tiny_voca.py](./tools/get_tiny_voca.py), [tools/get_cohere.py](./tools/get_cohere.py), [tools/get_graphics_library.py](./tools/get_graphics_library.py) | Install Phonon and Pocket TTS, the Egyptian voices, the Cohere speech models, and the speech library for the graphics card. Used once, not by the app. |
| [speak_server.py](./speak_server.py) | The local web API. |
| [events.py](./events.py) | Outgoing events: the live stream and delivery to an address. |
| [quiet.py](./quiet.py) | Pauses media and mutes sound, and restores them. |
| [mic_bridge.py](./mic_bridge.py) | Picks the real microphone (the one chosen under Talking → Microphone, else the Windows default) and keeps its last moments in memory for the sound before a recording. Sends nothing to any other device. |
| [groq.py](./groq.py) | Groq online models: speech to text (`whisper-large-v3-turbo`) and voice (`canopylabs/orpheus-v1-english`, 200 letters per request). The key lives in Windows Credential Manager as `voice-hub/groq`, never in settings.json. Chosen on the Models page; `groq_fallback` uses a local model when Groq fails. Picking Groq unloads the local models that are on "auto". |
| [duck.py](./duck.py) | Turns other programs down while the voice talks, and back up after. Settings `lower_others` and `others_volume` (Replies). Old levels are kept in `volume-state.json` until restored. |
| [mic_volume.py](./mic_volume.py) | Microphone volume: read, set, and watch for changes. |
| [audio_thread.py](./audio_thread.py) | The one thread for all Windows sound calls. |
| [ui_widgets.py](./ui_widgets.py) | The look of the window: colours, style sheet, and the custom controls (switch, cards, status dot, sound meter). Built with Qt (PySide6), following [design/design-spec.md](./design/design-spec.md). |
| [overlay.py](./overlay.py) | The sign on top of the screen (red while recording, amber while processing) with the strip of heard words. A click-through Qt window. |
| [icons.py](./icons.py), [clipboard.py](./clipboard.py), [settings.py](./settings.py) | The icon, clipboard copy, settings storage. |
| `design/` | The design mockups and the design spec the window follows. The spec wins where a picture differs. |
| `models/speech-to-text/`, `models/text-to-speech/` | The model files. Large, not for version history. |
| `engines/omnivoice/` | OmniVoice with its own Python environment (about 8 GB). [worker.py](./engines/omnivoice/worker.py) is its helper process. |

## Rules

**Every behaviour the owner can feel has a setting.** A new feature gets a key in `settings.py` (`DEFAULTS`) and a control on the matching page in `app.py`, so the owner can turn it off or tune it without touching code.

- **Every Windows sound call goes through `audio_thread.call`, or `audio_thread.later` when nobody needs to wait for it.** Touching pycaw or COM sound objects from another thread crashes the whole app.
- **Never use `ctypes.cast` on a Windows sound object; use `.QueryInterface(...)`.** A cast releases the object twice and crashes the app at random (this was a real bug, fixed 2026-12-09).
- **Never block the window thread.** Slow work runs in a thread and reports back through `self._post(...)` in [app.py](./app.py).
- **Sound must always come back.** Keep the write-before-mute order in [quiet.py](./quiet.py).
- **Keep `sherpa-onnx` and `sherpa-onnx-core` at 1.13.8.** Version 2 cannot pronounce text for the Kokoro model.
- **An answer in the review window does nothing here.** A point without an answer is told as not answered, never as yes, and an answer belongs to the text the owner saw. Only a click of the owner sends.
- **"Other" and "Explain" are never a yes, a no or an option** (`OTHER`, `ASK` in [reviews.py](./reviews.py)). Programs get them as `mark`; an option of a program may have the same id. "Yes to the rest" leaves them alone.
- **Building the review window again must lose nothing** (`_again_at` and `Place` in [review_window.py](./review_window.py)): another look or size keeps the point, the place, the filter and the half-typed words with the cursor. Measure the switch with 137 points after a change there.
- **Events, never constant checking.** The owner decided on 26 December 2026 that performance comes first. Use what Windows or Qt tells, or a timer that runs once; a hidden window costs nothing and is let go; no endless animations; a look that is not in use is not made. Measure processor, memory and graphics at rest before and after a change.
- **Setting aside, "Later", reading and removing are never an answer** (`waits`, `put_away`, `told_state` in [reviews.py](./reviews.py)). In the file such a request still has the state `waiting` with a mark beside it: use `waits` for what counts now, and `ReviewStore.open` for what can still be answered. A question of the board belongs to its program; only the mark is kept here.
- **A note never approves a plan**, whatever its kind: only `send(approve=True)` from the button *Approve* does.
- **Places in a plan are counted in UTF-16 units**, as Qt does it (`units`, `words_of` in [plan_text.py](./plan_text.py)). Never cut `Reading.text` with a place counted in ordinary letters. Styling a part (`Part.dress`) must not move a letter. Measure 30 pages after a change there: seen within 50 ms, no step longer than 20 ms.
- **A note never jumps.** `Reading.find` takes the same words elsewhere only when the paragraph around them, or the heading, is the same too; else the note is told as without its part. A plan that changed after the owner had it on the screen (`shown`, `around`) cannot be approved before they pressed "I have seen it".
- **A small question gets its window once** (`_asked` in [assistant_window.py](./assistant_window.py), kept in `seen.json`). After that it waits behind the round sign, also after a restart.
- **The round sign is always there until the owner hides it**, also when nothing waits, beside every other window and in a call. Never add a rule that hides it, but for a whole screen (`paint` in [waiting.py](./waiting.py)). It hid beside a reply once, and the owner missed it.
- **Nothing that comes by itself takes the keyboard.** The review window opens by itself only for `asked`, `/show` and `now`; coming back is silent, except one spoken line when a decision waits, once for each decision. The owner decided this.
- **The API stays local.** It binds to 127.0.0.1, needs the key, and refuses requests that carry an `Origin` header.
- Test with the real launcher (`pythonw`, no console) before saying a change works. Some bugs only appear without a console.

## Known limits

- Hearing is set to English until the owner picks another language in the settings of a model. Whisper Egyptian starts on Arabic. Whisper and Groq know Arabic too; SenseVoice and Parakeet do not. The Cohere models know Arabic; the large one is much better at it.
- The talk shortcuts are settings (`dictate_button`, `request_button`, and `talk_button` for the talk memory; Talking, see [shortcuts.py](./shortcuts.py)). Defaults: Mouse 5 dictates, Mouse 4 sends a request. A shortcut button or key no longer reaches other programs while the app runs. Whatever the buttons are, `speech.finished` keeps `shortcut: "dictate"` or `"assistant"`. `GET /settings/shortcuts` returns them in words.
- Typing does not reach windows that run as administrator.
- Every program has the same key, so the review window cannot prove which program sent a request. It shows the name the program gives.
- An urgent request waits until a game with the whole screen, a presentation or a call is over.
- OmniVoice needs 1.4 GB of the graphics card, 15 to 60 seconds to load, and 5 to 16 seconds per sentence on a GTX 1650.
- Voice Hub never changes what call apps hear. The VB-CABLE bridge, `hide_voice` and `warn_direct_mic` were removed: the owner mutes the call app instead. A virtual cable that is still installed is never recorded from.
- Models and engines are not in version history. See [docs/models.md](./docs/models.md).
