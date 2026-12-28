# Voice Hub — UI Design Specification

**Target toolkit:** Qt for Python (`PySide6`, Widgets + `QPainter` + `QPropertyAnimation`)  
**Platform:** Windows 11 (DPI-aware logical pixels; all measurements below are in logical `px` at 100% scale)  
**Theme:** Dark, calm, high-contrast slate with cool blue accent and semantic red/amber/green states  
**Performance budget:** Pure Qt Widgets + lightweight `QPainter` custom controls. No WebEngine, no QML 3D, no continuous idle timers. When the window is hidden in the tray and idle, 0 animations run.

---

## 1. Mockup Inventory

All generated mockups live beside this file in `design/`:

| File | Screen / State |
| --- | --- |
| `window-dictation-ready.png` | Main window — Tab 1 (`Dictation`), Ready state |
| `window-dictation-recording.png` | Main window — Tab 1 (`Dictation`), Recording state with live waveform |
| `window-dictation-processing.png` | Main window — Tab 1 (`Dictation`), Processing state |
| `window-while-dictating.png` | Main window — Tab 2 (`While dictating`), the original four grouped cards |
| `window-speaking.png` | Main window — Tab 3 (`Speaking`), Kokoro selected + low-cost banner |
| `window-connections.png` | Main window — Tab 4 (`Connections`), Mouse 4 + local API info |
| `window-microphone.png` | Main window — Tab 5 (`Microphone`), level slider + volume change log |
| `sign-recording.png` | On-screen sign — Recording pill only |
| `sign-recording-with-words.png` | On-screen sign — Recording pill + live words bar |
| `sign-processing.png` | *Not generated (image model quota exhausted on 10th image — see Section 7 for exact pixel spec; same geometry as `sign-recording.png` with the amber palette shown in `window-dictation-processing.png`)* |

Where any mockup differs from this document, **this spec wins** (see Section 9 for explicit overrides).

---

## 2. Colour Tokens

### Surfaces & Borders
| Token | Value | Use |
| --- | --- | --- |
| `bg.window.top` | `#13161E` | Top stop of main window vertical background gradient |
| `bg.window.bottom` | `#0E1016` | Bottom stop of main window vertical background gradient |
| `bg.nav.track` | `#161A23` | Top navigation pill container fill |
| `bg.nav.active.top` | `#293245` | Active tab pill gradient top stop |
| `bg.nav.active.bottom` | `#202736` | Active tab pill gradient bottom stop |
| `bg.nav.hover` | `#1D2230` | Unselected tab hover background |
| `bg.card` | `#171B24` | Standard elevated card fill |
| `bg.card.hero.top` | `#191E29` | Ready hero card top gradient stop |
| `bg.card.hero.bottom` | `#141821` | Ready hero card bottom gradient stop |
| `bg.inset` | `#11141B` | Recessed textboxes, log boxes, endpoint list, dropdowns, text inputs |
| `bg.badge` | `#1E2433` | Neutral shortcut badge (`Mouse 5`) |
| `bg.btn.secondary` | `#202634` | Secondary buttons (`Stop`, `Copy the key`) |
| `bg.btn.secondary.hover` | `#293143` | Secondary button hover |
| `bg.btn.secondary.pressed` | `#1A1F2B` | Secondary button pressed |
| `border.window` | `#262C3A` | 1 px outer window frame border |
| `border.divider` | `#1E2330` | 1 px title bar bottom separator |
| `border.card` | `#262D3D` | 1 px standard card border |
| `border.card.divider` | `#222836` | 1 px horizontal row divider inside cards |
| `border.nav.active` | `#38435B` | 1 px active tab pill border |
| `border.control` | `#2E3648` | 1 px border for dropdowns, text inputs, badges |
| `border.control.hover` | `#404C66` | Hover border for dropdowns, inputs, secondary buttons |
| `border.control.focus` | `#3B82F6` | Focus ring border for inputs and dropdowns |
| `border.inset` | `#222836` | 1 px recessed textbox / log container border |

### Text
| Token | Value | Use |
| --- | --- | --- |
| `text.primary` | `#F3F5F8` | Status headings, primary labels, active tab label, input text |
| `text.body` | `#E8ECF4` | Row titles, history sentences, dropdown text, window title |
| `text.secondary` | `#9CA7BC` | Tab intros, hint lines, endpoint descriptions |
| `text.muted` | `#7B869E` | Group headers (`TYPING`, etc.), quiet row subtexts, unselected tabs (`#8F9BB0`) |
| `text.quiet` | `#6F7B91` | Footer line, timestamps (`14:22`), slider tick labels (`70%`, `150%`) |
| `text.placeholder` | `#5D687D` | Input placeholder (`http://127.0.0.1:3080/api/...`) |
| `text.code.path` | `#7DD3FC` | Monospace endpoint paths (`/events`, `/speak`, `/synthesize`) |

### Accent & Interactive Controls
| Token | Value | Use |
| --- | --- | --- |
| `accent.blue.top` | `#3B82F6` | Primary button & switch ON gradient top stop |
| `accent.blue.bottom` | `#2563EB` | Primary button & switch ON gradient bottom stop |
| `accent.blue.hover.top` | `#4F8FF7` | Primary button hover top stop |
| `accent.blue.hover.bottom` | `#2E6EEB` | Primary button hover bottom stop |
| `accent.blue.pressed` | `#1D4ED8` | Primary button pressed solid fill |
| `accent.blue.disabled` | `#1E2A3F` | Disabled primary button fill (text `#6F7B91`) |
| `accent.blue.light` | `#60A5FA` | Active tab icon, slider value labels (`100%`, `under 0.7 seconds`), slider left stop |
| `switch.off.track` | `#2A3142` | Switch track when OFF |
| `switch.off.border` | `#3A4358` | 1 px border on OFF switch track |
| `switch.thumb` | `#F8FAFC` | Switch thumb when ON (`#CBD5E1` when OFF) |
| `slider.track` | `#252C3B` | Unfilled slider groove |
| `slider.thumb` | `#F8FAFC` | Slider circular handle (with 2 px `#3B82F6` border) |
| `scrollbar.thumb` | `#31394C` | Thin rounded scrollbar handle (hover `#444F68`) |

### Semantic States
| State | Surface Gradient / Fill | Border (1 px) | Dot / Primary | Text / Secondary |
| --- | --- | --- | --- | --- |
| **Ready / Success** | Card: `#191E29` → `#141821`<br>Banner/Pill: `#12261E` | Card: `#283144`<br>Banner/Pill: `#1F4A35` | `#22C55E` | Heading: `#F3F5F8`<br>Banner/Pill text: `#4ADE80` |
| **Recording (Red)** | Card: `#261318` → `#1B1115`<br>Badge: `#33191F`<br>Waveform well: `#140D10` | Card: `#7F242C`<br>Badge: `#6B272E`<br>Waveform well: `#3B1E24` | `#EF4444` (bars peak `#F87171`, mid `#EF4444`, quiet `#5C262C`) | Heading: `#FCA5A5`<br>Hint: `#D6B4BA`<br>Stop button: `#EF4444` → `#DC2626` (hover `#F25555` → `#E02E2E`, pressed `#B91C1C`) |
| **Processing (Amber)** | Card: `#251D11` → `#1A1610`<br>Progress track: `#2E2414` | Card: `#785219` | `#F59E0B` (progress sweep `#F59E0B` → `#FBBF24`) | Heading: `#FCD34D`<br>Hint: `#D4C29E` |
| **Warning (Amber)** | Banner: `#261E11` | `#6B4B18` | `#F59E0B` | `#FCD34D` |
| **Problem / Error (Red)** | Card/Banner: `#261418` | `#7F242C` | `#EF4444` | `#FCA5A5` |

---

## 3. Typography

- **Primary UI font:** `"Segoe UI Variable Text"`, fallback `"Segoe UI"` (ships with Windows 11)
- **Monospace font:** `"Cascadia Mono"`, fallback `"Consolas"` (ships with Windows 11)

| Role | Family | Size | Weight | Colour | Notes |
| --- | --- | --- | --- | --- | --- |
| Window title | Segoe UI | 13 px | Semibold (600) | `#E8ECF4` | Left-aligned next to app icon |
| Nav tab label | Segoe UI | 12.5 px | Medium (500) / Semibold (600) active | `#8F9BB0` / `#F3F5F8` active | Paired with 14 px icon, 6 px gap |
| Hero status word (`Ready`, `Recording...`, `Processing...`, `Problem`) | Segoe UI | 23 px | Bold (700) | State heading colour | Line height 28 px |
| Page intro line | Segoe UI | 12.5 px | Regular (400) | `#9CA7BC` | Single or wrapped 2 lines max |
| Group header (`TYPING`, `VOICE SOURCE`, etc.) | Segoe UI | 10.5 px | Semibold (600) | `#7B869E` | Uppercase, letter-spacing `+0.7 px` |
| Section / row title | Segoe UI | 13 px | Medium (500) / Semibold (600) | `#E8ECF4` | Setting labels, field labels |
| Row inline subtext | Segoe UI | 11.5 px | Regular (400) | `#7B869E` | Placed inline after title on compact rows or directly below on spacious cards |
| Hero hint & body copy | Segoe UI | 13 px | Regular (400) | `#9CA7BC` | Line height 19 px |
| Primary / secondary button | Segoe UI | 14 px (CTA) / 13 px (normal) | Semibold (600) | `#FFFFFF` / `#E8ECF4` | Centered with 8 px icon gap |
| Badge / shortcut pill | Segoe UI | 11.5 px | Medium (500) | `#C7D0E0` or state text | `Mouse 5`, `Esc to cancel`, `Now: 100%` |
| History & log text | Segoe UI | 13 px | Regular (400) | `#E8ECF4` | Line height 22 px |
| Monospace timestamps & URLs | Cascadia Mono / Consolas | 12.5 px (timestamps) / 13.5 px (address) | Regular (400) | `#6F7B91` / `#F3F5F8` / `#7DD3FC` | Tabular alignment |
| Footer & slider ticks | Segoe UI | 11 px | Regular (400) | `#6F7B91` | Centered footer; aligned ticks |
| On-screen sign label | Segoe UI | 14 px | Semibold (600) | `#FFFFFF` (recording) / `#FEF3C7` (processing) | Crisp anti-aliased text |
| On-screen live words | Segoe UI | 13.5 px | Regular (400) | `#E8ECF4` | Single line, elided on left (`…`) |

---

## 4. Dimensions, Radii & Spacing

| Element | Measurement |
| --- | --- |
| Window size | **820 × 700 px**, fixed (the first design was `640 × 670 px`, resizable) |
| Outer window corner radius | `14 px` (frameless `WA_TranslucentBackground` container with clipped `QPainterPath`) |
| Custom title bar height | `40 px` (left padding `16 px`, app icon `22 × 22 px` radius `6 px`, window control buttons `36 × 32 px`) |
| Window outer content padding | `16 px` left/right, `12 px` top (below title bar), `12 px` bottom |
| Top nav bar height | `42 px`, corner radius `12 px`, inner padding `4 px` |
| Active nav pill radius | `8 px`, height `34 px` |
| Gap between cards | `12 px` (`10 px` on `While dictating` tab) |
| Card corner radius | `14 px` (`12 px` on compact `While dictating` cards) |
| Card inner padding | `16 px` horizontal, `14–18 px` vertical (`20 px` on Hero Status Card; `10 px 14 px` on `While dictating` cards) |
| Primary CTA button height | `44 px`, corner radius `10 px`, full card inner width |
| Standard button height | `36 px`, corner radius `9 px` (`Test` / `Stop` min-width `74 px`, `Save` `76 px`, `Copy the key` `126 px`) |
| Dropdown (`QComboBox`) & input (`QLineEdit`) height | `36 px`, corner radius `9 px`, horizontal padding `12 px` |
| Inset textbox / log box radius | `10 px`, inner padding `12–14 px`, scrollbar width `6 px` |
| Toggle switch pill | `40 × 22 px`, radius `11 px`, thumb `16 × 16 px` with `3 px` inset |
| Slider | Total hit height `22 px`, groove height `5 px` (radius `2.5 px`), thumb `16 × 16 px` |
| Status dot (window hero) | `10 px` core circle inside `18 px` translucent halo ring |
| Shortcut / status badge | Height `26 px`, horizontal padding `10 px`, radius `7 px` |
| Footer height | `28 px` total (`8 px` top, `10 px` bottom) |

---

## 5. Effects (Shadows, Gradients, Glows & Animations)

All effects use standard Qt painting (`QLinearGradient`, `QRadialGradient`, `QGraphicsDropShadowEffect`, `QPropertyAnimation`) with zero external shaders and zero idle CPU draw.

### 5.1 Shadows
| Target | Offset (X, Y) | Blur Radius | Colour |
| --- | --- | --- | --- |
| Main window outer shadow (optional when frameless on Win11) | `0, 8 px` | `24 px` | `rgba(0, 0, 0, 0.45)` (or native DWM shadow via `DwmExtendFrameIntoClientArea`) |
| Elevated cards (`#171B24`) | `0, 4 px` | `16 px` | `rgba(0, 0, 0, 0.28)` |
| Active nav tab pill | `0, 2 px` | `6 px` | `rgba(0, 0, 0, 0.35)` |
| Primary blue button (`Start dictation`, `Test`, `Save`) | `0, 4 px` | `14 px` | `rgba(37, 99, 235, 0.30)` |
| Stop red button (`Stop dictation`) | `0, 4 px` | `14 px` | `rgba(220, 38, 38, 0.34)` |
| Toggle switch thumb & slider handle | `0, 1 px` | `3 px` | `rgba(0, 0, 0, 0.40)` |
| On-screen sign pill & live words bar | `0, 6 px` | `18 px` | `rgba(0, 0, 0, 0.45)` |

### 5.2 Gradients
| Target | Type & Direction | Stops |
| --- | --- | --- |
| Main window background | Vertical linear (top → bottom) | `0%: #13161E`, `100%: #0E1016` |
| Active nav tab pill | Vertical linear | `0%: #293245`, `100%: #202736` |
| App icon tile (`22 × 22 px`) | Diagonal linear (top-left → bottom-right) | `0%: #60A5FA`, `100%: #2563EB` |
| Hero card — Ready | Vertical linear | `0%: #191E29`, `100%: #141821` |
| Hero card — Recording | Vertical linear | `0%: #261318`, `100%: #1B1115` |
| Hero card — Processing | Vertical linear | `0%: #251D11`, `100%: #1A1610` |
| Primary blue button | Vertical linear (+ `1 px` top inner highlight `rgba(255,255,255,0.18)`) | `0%: #3B82F6`, `100%: #2563EB` |
| Stop red button | Vertical linear (+ `1 px` top inner highlight `rgba(255,255,255,0.16)`) | `0%: #EF4444`, `100%: #DC2626` |
| Toggle switch ON track | Horizontal linear (left → right) | `0%: #2563EB`, `100%: #3B82F6` |
| Slider filled track | Horizontal linear (left → right) | `0%: #3B82F6`, `100%: #60A5FA` |
| Processing indeterminate bar highlight | Horizontal linear | `0%: #D97706`, `50%: #FBBF24`, `100%: #F59E0B` |

### 5.3 Glows
| Target | Implementation | Exact Values |
| --- | --- | --- |
| Hero status dot halo | Painted concentric circle behind `10 px` dot (`18 px` diameter) | Ready: `rgba(34, 197, 94, 0.22)`<br>Recording: `rgba(239, 68, 68, 0.30)`<br>Processing: `rgba(245, 158, 11, 0.28)` |
| Recording hero card ambient glow | `QGraphicsDropShadowEffect` on hero card | Offset `0, 0`, blur `22 px`, colour `rgba(239, 68, 68, 0.22)` |
| Processing hero card ambient glow | `QGraphicsDropShadowEffect` on hero card | Offset `0, 0`, blur `20 px`, colour `rgba(245, 158, 11, 0.18)` |
| On-screen sign pill outer glow | Painted soft halo or drop shadow around pill border (inset `14 px` transparent margin in overlay window) | Recording: blur `16 px`, `rgba(239, 68, 68, 0.32)`<br>Processing: blur `16 px`, `rgba(245, 158, 11, 0.28)` |

### 5.4 Animations
| Animation | Property Animated | Duration | Easing | Lifecycle / CPU Note |
| --- | --- | --- | --- | --- |
| **Tab switch highlight** | Active pill X-position & width (sliding pill indicator) | `180 ms` | `QEasingCurve.OutCubic` | One-shot on tab click |
| **Hero state transition** | Card bg/border tint, glow opacity, waveform/progress container `maximumHeight` (`0 → 36 px` / `0 → 8 px`) | `220 ms` | `QEasingCurve.InOutCubic` | One-shot on Ready / Recording / Processing change |
| **Recording dot pulse** (window + sign) | Outer halo radius (`16 px ↔ 22 px`) and halo alpha (`0.16 ↔ 0.38`) | `1100 ms` loop (ping-pong) | `QEasingCurve.InOutSine` | Runs **only** while recording; stops immediately on stop |
| **Live sound-level waveform** (window hero + sign 4 bars) | Bar heights smoothly interpolated toward real RMS mic amplitude (`alpha = 0.35` EMA smoothing) | `33 ms` tick (`30 FPS`) | Exponential smoothing (no bounce) | Runs **only** while recording (and window waveform paints only when window is visible!) |
| **Processing indeterminate bar** (window) | Highlight pill X-position sweeping left → right across track | `1300 ms` loop | `QEasingCurve.InOutQuad` | Runs **only** while processing and window visible |
| **Processing sign pulse** (overlay) | Amber dot halo alpha (`0.18 ↔ 0.36`) + trailing dots `"Processing"` → `"Processing..."` every `350 ms` | `1200 ms` halo / `350 ms` dots | `QEasingCurve.InOutSine` | Runs **only** while processing |
| **Toggle switch slide** | Thumb X-offset (`3 px ↔ 21 px`) & track colour blend | `150 ms` | `QEasingCurve.OutCubic` | One-shot on toggle |
| **On-screen sign show / hide** | Window opacity (`0.0 ↔ 1.0`) + subtle `6 px` downward slide (`y - 6 → y`) | `140 ms` in / `110 ms` out | `QEasingCurve.OutCubic` | One-shot |
| **Live words bar show / hide** | Bar opacity (`0.0 ↔ 1.0`) | `120 ms` | `QEasingCurve.OutQuad` | One-shot when first words arrive / clear |

---

## 6. Screen-by-Screen Layout & Widgets

### Window Structure (since 23 December 2026)

This part replaces the five tabs described further below wherever they differ. The tab descriptions and the mockups stay as a reference for the look of the cards.

**Window:** `820 × 700 px`, one fixed size. Title bar `40 px`, footer as before.

**Menu on the left** (`168 px` wide, `#161A23`, radius `12 px`): five entries, in the order of a conversation (since 25 December 2026). It must stay short; a new topic becomes a card or a closed group, not an entry.

| Entry | What it answers | Open cards | Closed groups |
| --- | --- | --- | --- |
| Home | Is it working? The daily settings | Status, warnings (only while true), Quick settings, What you said | |
| Talking | What happens when I speak | Talk buttons and Escape, Always listening, While I talk | What started a request (right below Always listening), Microphone, Words to expect, Sign on screen, Starting and stopping |
| Replies | What happens when it answers | How a reply reaches me, Avatar, While the voice talks | Reply window |
| Models | Which model, which voice | Two tabs, *Speech to text* and *Text to speech*; the graphics card's memory in one line above both | If it fails (both), Arabic text |
| Setup, at the bottom under a line | What I set up once | Groq | Other programs, Finding problems |

**Tabs** (`Segments`): only on Models. The same control chooses *Speak · Speak and show · Text only*. Track `#161A23`, border `#252B38`, radius `12 px`, inner padding `4 px`; pills with radius `8 px`, the active one filled like the active menu entry. The tabs stay in place while the content below scrolls.

**Page:** one intro line, then cards `8 px` apart. Card radius `12 px`, padding `16, 12, 16, 8 px`, a small uppercase heading. Cards are equally wide on every page, with or without a scroll bar. A page should fit without scrolling; the settings of one model may scroll.

**Rows inside a card**, a thin line between them, always title in `strong` and note in `quiet`:
- Switch: title and note on the left, switch on the right (`SwitchRow`).
- List: title on the left, a list of `320 px` on the right, note below (`ChoiceRow`).
- Slider: title and value above, the slider with its two ends written beside it, note below (`SliderRow`).
- A control that depends on a switch is greyed out while the switch is off.

**Closed group** (`Folded`): closed at first. Its title in `strong`, and below it one quiet line that **says the present value** ("On, with words · Top centre · Locked"), amber when something is wrong. A `Show` / `Hide` button; a click on the heading works too.

**The slider "How strict it is"** (`StrictnessRow`): a slider row with 12 steps, then two bars of `8 px` with the part of the whole beside them, *False starts it stops* in green and *Real calls it misses* in amber, one quiet line with what a step to each side would do, one with the rule in plain words, and one that says how small the sample is.

**A list in a closed group** (`WakePanel`, "What started a request"): tabs as a filter with a list of days beside them, then rows with a thin line between: time in `strong`, a badge for what became of it (sent green, not sent amber, the rest grey), small buttons (`26 px`) on the right of the same line; below it the words over the full width, and one quiet line that says why. Ten rows at first, then *Show more*.

**Warning** (`Warnings`): amber, on Home, only while it is true, always with a button that fixes it.

**Keyboard:** the control the keyboard is on has a `#93C5FD` edge, only when it was reached with the keyboard.

**Models, both tabs:** one row per model: a round button to choose it, the name, a quiet line about it (also "2 settings changed"), a second quiet line with its state and place ("Loaded · processor"), a badge (`In use` green, `Backup 1` grey, `Loading...`), and a `Settings` button. Settings opens the settings of that model in the place of the list, with `‹ All models`, the name and (speech models) `Reset to defaults` at the top, then the card *On this PC*: Runs on, Stay ready, Load now or Unload now. Opening the settings never chooses the model.

---

### Assistant window (since 23 December 2026)

A window of its own, like a video call on a dark screen. It replaces the reply box and the mini chat. The owner approved a sample of it; keep text large and readable.

**Panel:** fill `#04101A`, a `1.5 px` edge in the colour of the mood, soft light of `16 px` around it, and two cut corners of `26 px`: top right and bottom left. Everything coloured follows the mood: the edge, the dot, the mood's name, the task name, the open tab, the first button.

| Mood | Word on screen | Colour |
| --- | --- | --- |
| calm, listening, talking | Calm, Listening, Talking | `#4FD8FF` |
| thinking | Thinking | `#A878FF` |
| happy | Happy | `#46F0A0` |
| needs-you | Needs you | `#FFAA32` |
| problem | Problem | `#FF4A40` |
| tired | Tired | `#7C9CE0` |

**Text:** messages and questions `16 px`, task names `15 px`, their news `14 px`, small facts `13 px`; never smaller. Always plain text. A paragraph with mostly Arabic words reads from right to left and stands at the right, any other from left to right.

**Answers stay easy to read** (the owner asked for it on 27 December 2026): an answer has the same colour (`#F2FAFD`) and size while it is spoken, after it, and when a newer one stands below it. A thin line (`#1E3A47`) tells answers apart. The sentence that is spoken now has letters in `#5CDBFF` with nothing behind them, at least 10 to 1 on the panel and on a message. Text is never made weaker to show that it was read.

**Small view:** `408 px` wide, as high as its text, at most 40% of the screen for the text. From top to bottom: header (dot, name, mood, voice on, muted or text only, Open, close), the character (`328 px`) or the voice wave (`92 px`), the task name, the text, and the buttons, which never scroll away. Dragged by its header. A reply never closes while the voice speaks, is being made or waits in the queue, and stays at least 3 seconds after it.

**Smaller looks of the small view** (since 26 December 2026; the owner chooses, "Now" is the window above). All have cut corners of `14 px`, no avatar, and a header of `32 px`: a small wave, the task name in the colour of the mood, voice, Open, close. A click on the wave shows the whole reply, and the small look again.

| Look | While a reply is spoken | Text |
| --- | --- | --- |
| One sentence | `380 px` wide: a wave with 9 bars and the sentence that is spoken now, at least two lines high. Clicks go through; only the wave takes the mouse. | `16 px` |
| Slim window | `320 px` wide: the header and four whole lines that move along with the voice. | `15 px` |
| Only a small sign | A pill `34 px` high: a wave with 13 bars and the task name, cut at `220 px`. After `200 ms` under the mouse it opens. | `16 px` |

**Moving it:** six dots at the left of every look (`#8FB0BE`, white while the mouse is over the window) and the move cursor. The dots, the waves, the header and everything around the text and the buttons can be dragged. Over the sentence, where clicks go through, a tip says where to hold it.

A question opens the card in every look. Settings: a picture of each window to scale on a small screen, its name, and its share of the screen.

**Full view:** `920 × 690 px` at first, at least `700 × 520 px`. Left: tabs *Tasks* (Problem, Needs you, Working, Left open, Done today, Stopped today; a card with a `3 px` stripe in the colour of its state, a click opens it) and *Messages* (the owner's in blue, moved to the right). Right: the character or the voice wave (`132 px`), and below it the question or the last reply. In the header *Text only* and *Show the avatar*. Bottom: a text box and Send.

**Buttons:** `primary` filled with the mood's colour and dark text, `plain` with an outline, `danger` red `#E5382E`. An answer that was sent is greyed out until the program reacts.

**Character:** the body, a head that nods, lights in the mood's colour (eyes, forehead, chest, lines), fine scan lines, a little static, four corners and 64 sound bars. The chest and the bars follow the real voice; nothing pretends to be sound. The robot's mouth never moves: the owner wants only the lights, the bars and the head to follow the voice. 20 pictures a second while something lively happens, otherwise 10; none while hidden. Still when its switch or Windows' animations are off.

**Voice wave** (avatar off): 61 thin rounded bars on `#051521` with a soft light in the mood's colour. The newest sound is in the middle and runs to both sides, lower and fainter towards the ends. It follows only real sound: the microphone while a request is recorded, the voice while it speaks, 25 pictures a second. At rest it is a still line of short bars in the mood's colour, so a waiting question is still seen. Still when *Let it move* or Windows' animations are off.

---

### Review window (since 26 December 2026)

For lists, questions, reports and plans of programs. Fill from `#13161E` down to `#0E1016`, corners of `14 px`, an edge of `1 px`, a soft shadow. Three looks, chosen with the switch in the header of the window, or under Replies with pictures to scale. Both show the same setting:

| Look | What it shows |
| --- | --- |
| Desk (the default) | Left: one card for each session, with its workspace, its requests and their questions. The cards of one workspace stand together. Right: the open request. |
| List | One request, all its points in one list with groups and a filter. |
| One at a time | One point with large buttons, numbers for the way, and a summary before sending. |

- **Who asks** stands on top of every request, in all looks, in the menu, in *While you were away* and on every small question: a folder with the workspace in blue, then the title of the session in white. What the assistant asks for a session shows that session, and *Through* its name in grey. What belongs to no session shows only the name of the program. A session that is renamed is renamed here too.
- **One session, one card** (the owner decided this on 26 December 2026): its requests and its small questions stand together, in every list, and count once. When it wants more than the open request, a box on top of it shows the small question with its buttons and the other requests. A newer version takes the place of the older one, with *new version* and the time; marks on unchanged points stay. *Later*, *Set aside*, *Dismiss* and *Undo* are for the whole card.
- **Always in sight:** who asks, the title, how many points are answered, and *Send*. Below it, quieter: *Later* (one button that opens the times to choose from), *Set aside* and *Dismiss*. The mouse on one of them says in plain words what it does.
- **A plan or a report** is one text (letters `14 px`, at most `900 px` wide in full size) above the points; in *One at a time* it is the first page. Headings, lists, tables and code keep their shape, and each paragraph has its own direction. It must open and scroll without a wait at 30 pages: it is laid out in parts, the seen ones first.
- **Notes:** a selection opens a small bar below it: *Comment* `C`, *Change to* `R`, *Remove* `D`, *Question* `A`, thumbs up `V` and down `X`, as in the Planning plugin. The first, second and fourth open a small card with a text box; `Enter` ends it, `Shift+Enter` begins a new line, `Esc` in an empty one takes it back. The part is marked in the colour of its kind: amber, blue, red with a line through it, violet, green, red with a wave. All notes stand in a folded list above the foot. A new version begins with *What became of your notes*.
- **The note on the whole** (the owner asked for it on 27 December 2026) has one place, the same in every look and size: a box above the foot, *Whole document* or *Whole request*, beside *3 marked parts*, which opens the list of the other notes. It is always in sight, also at the end of a long text, one line high at first and at most `120 px`. It is typed, kept, counted and sent like the other notes, alone or with them, and never approves. A new version shows it first, with the answer to it.
- **Reading aloud** (the owner asked for it on 27 December 2026): *Read aloud* `P` stands beside who asks, and every heading has a small round button that reads only its section. The sentence that is heard has the letters of a spoken answer, `#5CDBFF`, and nothing else changes its colour. The text scrolls along by itself as long as that sentence is in sight; after the owner has scrolled away it stands still, and *Show the place* goes back. While it reads, a line above the box for the whole says which section it is, with *Pause* or *Go on* `P`, *Again* (this section), *Start* and a cross. In a narrow window *Show the place* stands in the place of the words. It never scrolls while a note is open, and notes and answers work as always. It ends with the window.
- **Approve** is a green button of its own, only on a plan, and never what `Ctrl+Enter` does. With notes it says *Approve with 3 notes*, beside *Send 3 notes*.
- **After Approve or Send** the green line at the top says so, with *Close*, or *Next request* when more wait. It comes into sight also when the owner had read down to the end. The window stays open until the owner presses it.
- **Set aside** is one click without a question. The request goes with all its marks to the folded section *Set aside* at the bottom of the list (in the other two looks below a line in the menu), and the next one opens, with *Put back* in a line at the top. With nothing left the window closes. From the section it can be answered, sent, put back or dismissed. A line says that things stay there for 30 days. A report without questions goes there as *Read* when it was open for two seconds and is closed or left.
- **What a session asks in its own chat** (`quiet` on the board) waits only behind the round sign, in the card of its session: no window comes for it. *Open the session* is no answer, so the sign goes on counting it.
- **Dismiss** is one click, without an answer and without a question. It is gone from everywhere at once: neither a yes nor a no. For 6 seconds a line has *Undo*; then it is deleted. It only hides: nobody gets a message and no agent begins to work. After the last request this line stands in the request itself, and the window closes with it. A small question is taken off the board of its program.
- **Later** closes it, and it comes up again by itself as a number in the sign, never as a window: when the owner comes back, after 1 hour at the earliest, or in 1 hour, this evening at 19:00, tomorrow at 9:00. The X of the window only closes it.
- **Colours of an answer:** yes green, no red, a chosen option blue. A changed point and an answer from the voice are amber, because the owner has to look at them. The colour never stands alone: a mark or a word says the same.
- **Every point with buttons** has *Yes*, *No* and *Other*, or the options and *Other*; below them, quieter, *Explain* and *Details*. *Other* opens a text box and counts when there are words in it: blue. *Explain* asks back: violet, with a question mark. Neither is ever a yes or a no.
- **Questions while reading** (the owner asked for it on 27 December 2026): while a program with a helper listens, *Explain* `E` is answered at once below the point, over its whole width, and a *Question* note is answered in its card, with *Ask* or `Enter`. The words come in while they are written: *The helper is reading…*, then the answer. Below it stand *Ask the session* and *Ask Phantom* (the name of the program), and a box for the next question, which keeps the cursor. A failure is amber, says why, and has *Try again*. In a card the answers scroll from `280 px` on. Nothing is marked, counted or sent by it, and an answered question is no note any more. *Done* in a card leaves the question as a note, as before. Without a helper *Explain* asks back with Send.
- **Full size** (the button in the header, a double click on the header, `F11`; back with the same or `Esc`): the whole screen but the taskbar, without shadow and round corners. Built for it, not stretched: letters 15% larger (25% in *One at a time*), points at most `1060 px` wide (`900 px`), paragraphs `780 px`, and a column of `350 px` at the side: the requests, or what the request is with its groups, or with all numbers. Other programs can come in front of it, and it is found again with Alt+Tab. The last size is remembered; what opens by itself never opens in full size.
- **Changing the look or the size** keeps the point, the place in the list, the filter, and the cursor in what is being typed. In the normal size the corner with the buttons stays where it is.
- **Text:** points `14.5 px`, large in *One at a time*; reasons and sources `12 px`. A paragraph follows the direction of most of its words.
- **Keys:** `Y`, `N`, `O` for other, `E` for explain, `1` to `9`, `D` for details, `F11`, arrows, `Ctrl+Tab` for the next request, `Ctrl+Enter` sends, `Esc` closes. They work only after a click into the window.
- **Long lists:** the first rows are there at once, the others follow in small steps. An answer, and another look, must feel immediate with 138 points: built again, only the rows that are seen are made first, then those below, and those above get their place together.

**Round sign:** a circle of `44 px`, at first at the bottom right, dragged anywhere. **Always there** (the owner decided this on 26 December 2026), also beside the other windows and in a call. Amber with the number of decisions; dark and quiet with the number of news; dark with a grey tick when nothing waits. A click opens the review window when a request waits, else *While you were away*. Only the owner hides it: a right-click, the switch under Replies, or the tray menu, which also bring it back. It steps aside for a game, a film or a presentation with the whole screen. No blinking, no sound, and it is only drawn when something in it changes.

**While you were away:** `540 × 620 px` beside the sign: what waits for an answer first, then finished and failed tasks, then messages. When nothing waits, the last five requests, to read them again. A small question of the assistant is in it from the moment it is asked until it is answered anywhere. At the side, in the small reply window, every open question stands below the reply with its session and its own buttons, the newest first; ✕ closes what is there (not one that came less than a second before the click), and a reply about a closed one brings it back. Every decision has *Later*, *Set aside* and *Dismiss*; what was put away is folded at the bottom. *Not now* closes the window, and everything in it stays in the number of the sign.

---

### Shared Window Chrome (the first design, with 5 tabs)
1. **Custom Title Bar** (`QWidget`, height `40 px`, draggable via mouse press/move):
   - Left: `22 × 22 px` rounded blue app icon (white mic glyph) + `Voice Hub` (`QLabel`).
   - Right: flat icon `QPushButton`s for Minimize (`—`), Maximize/Restore (`□`), Close (`×`, hides to tray). Close hover fill `#DC2626` with white icon; min/max hover `#222836`.
   - Bottom: `1 px` `#1E2330` separator line.
2. **Top Navigation Bar** (`QFrame`, `#161A23`, border `#252B38`, radius `12 px`, height `42 px`, margins `16, 12, 16, 12`):
   - `QHBoxLayout` with 5 checkable flat `QPushButton`s inside a `QButtonGroup` (mutually exclusive), backed by a `QStackedWidget`:
     1. `Dictation` (microphone icon)
     2. `While dictating` (sliders icon)
     3. `Speaking` (speaker icon)
     4. `Connections` (plug icon)
     5. `Microphone` (signal-bars icon)
   - Clicking a tab slides the active pill highlight behind the selected tab and switches the `QStackedWidget` page.
3. **Footer** (`QLabel`, centered at window bottom, padding `8 px 16 px 10 px 16 px`):
   - Text: `Closing this window keeps the app running in the tray.`

---

### Tab 1: `Dictation`
Vertical stack (`QVBoxLayout`, `12 px` spacing, `16 px` side margins):

1. **Hero Status Card** (`QFrame`, radius `14 px`, padding `20 px`):
   - **Row 1 (`QHBoxLayout`)**:
     - Left: custom painted status dot (`18 × 18 px` bounding box) + status `QLabel` (`23 px` Bold).
     - Right: shortcut badge `QLabel` (visible when helpful).
   - **Row 2**: hint `QLabel` (`13 px`, word-wrap enabled), `6 px` below Row 1.
   - **Row 3 (contextual animated slot)**:
     - *Ready / Loading / Problem:* collapsed (`0 px`).
     - *Recording:* **Live Waveform Widget** (`QWidget`, height `36 px`, `#140D10`, border `1 px #3B1E24`, radius `8 px`, `12 px` top margin). Paints 32–36 slender `3 px`-wide rounded vertical bars (`4 px` gap) mirrored vertically around centerline, coloured `#5C262C` → `#EF4444` → `#F87171` by amplitude.
     - *Processing:* **Indeterminate Progress Bar** (`QWidget`, height `5 px`, `#2E2414` pill track, `12 px` top margin) with sweeping amber highlight pill (`32%` width).
   - **Row 4 (`14–16 px` below previous)**: Primary CTA `QPushButton` (`height 44 px`, full width, radius `10 px`).
   - **All 5 runtime states for this card**:
     | State | Dot | Title | Badge | Hint | Button |
     | --- | --- | --- | --- | --- | --- |
     | **Ready** | `#22C55E` | `Ready` (`#F3F5F8`) | `Mouse 5` | `Click Mouse 5 to start. Text is typed where your cursor is.` | Blue `Start dictation` (mic icon, enabled) |
     | **Recording** | `#EF4444` pulsing | `Recording...` (`#FCA5A5`) | `Esc to cancel` (hidden if `escape_cancels` is off) | `Click Mouse 5 again to stop. Press Escape to cancel.` (omit second sentence if `escape_cancels` is off) | Red `Stop dictation` (stop-square icon, enabled) |
     | **Processing** | `#F59E0B` | `Processing...` (`#FCD34D`) | *(hidden)* | `Turning your speech into text.` | Blue `Start dictation` (mic icon, enabled) |
     | **Loading** | `#60A5FA` | `Loading model...` (`#E8ECF4`) | *(hidden)* | `Please wait a moment.` | Disabled `Start dictation` |
     | **Problem** | `#EF4444` | `Problem` (`#FCA5A5`) | *(hidden)* | `<error message>` | Blue `Start dictation` (enabled if model loaded, else disabled) |

2. **Speech Model Card** (`QFrame`, `#171B24`, border `#262D3D`, radius `14 px`, padding `14 px 18 px`):
   - `QHBoxLayout`: left `QLabel("Speech model")` (`13 px` Semibold) + stretch + right `QComboBox` (`min-width 330 px`, `height 36 px`) containing:
     - `SenseVoice (fastest)`
     - `Parakeet (more accurate, English)`
     - `Whisper large v3 turbo (slow, uses the graphics card)`

3. **History Card ("What you said")** (`QFrame`, `#171B24`, border `#262D3D`, radius `14 px`, padding `14 px 18 px`, vertical `Expanding` policy):
   - Header `QLabel("What you said")` (`13 px` Semibold `#9CA7BC`).
   - `10 px` below: read-only `QTextEdit` / `QPlainTextEdit` (`#11141B`, border `1 px #222836`, radius `10 px`, thin custom vertical scrollbar). Each line renders a muted monospace timestamp (`HH:MM`, `#6F7B91`) followed by two spaces and the dictated sentence (`#E8ECF4`). Auto-scrolls to newest entry.

---

### Tab 2: `While dictating`
Wrapped in a borderless `QScrollArea` with a transparent background and a thin scrollbar when needed.

- **Intro `QLabel`** (`12.5 px #9CA7BC`, `8 px` bottom margin): `What the app does on your PC while you are recording.`
- **4 Grouped Cards** (`#171B24`, border `#262D3D`, radius `12 px`, padding `10 px 16 px`, `5 px` gap between cards). Every toggle uses a custom animated **Toggle Switch** (`QAbstractButton` painted as a `40 × 22 px` pill) right-aligned on its row, separated inside multi-row cards by `1 px #222836` horizontal dividers:

| Card Group Title | Control # | Widget | Title + Quiet Subtext | Setting Key |
| --- | --- | --- | --- | --- |
| `TYPING` | 1 | Toggle switch | **Type while I speak** — *Off: type everything once when I stop* | `type_live` |
| `ON-SCREEN SIGN` | 2 | Toggle switch | **Show the sign on top of the screen** — *Red while recording, amber while processing* | `show_indicator` |
| | 3 | Toggle switch | **Show the words it hears under the sign** | `show_words` |
| `SOUND ON THIS PC` | 4 | Toggle switch | **Pause music and videos** | `pause_media` |
| | 5 | Toggle switch | **Mute all other sound** — *Calls, games, and notifications* | `mute_sound` |
| | 6 | Toggle switch | **Hide my voice from other apps** — *Set other apps to CABLE Output* *(disabled + subtext "Needs VB-CABLE" if unavailable)* | `hide_voice` |
| | 7 | Toggle switch | **Raise the microphone to 100%** — *So faint speech is heard clearly* | `raise_mic_while_dictating` |
| `STOPPING AND SAFETY` | | Slider | **Keep recording after I click Stop**. A single row with the slider beside the label and the value in milliseconds on the right. The range is 0 to 2000 ms in 100 ms steps. Zero reads **Off**. | `stop_delay_ms` |
| | 8 | Toggle switch | **Escape cancels the recording** — *Nothing is typed, copied, or sent* | `escape_cancels` |
| | 9 | Toggle switch | **Ignore a recording stopped almost at once** — *Prevents accidental clicks* | `ignore_short` |
| | 9b | Nested slider (`QSlider`, `3..30` mapped to `0.3..3.0 s`, step `0.1 s`) | Left label `Almost at once means:`, right value `under 0.7 seconds` (`#60A5FA` Semibold), indented `14 px` directly below switch 9. Visually dimmed (`opacity 0.45`) and disabled when switch 9 is OFF. | `short_seconds` |
| | 10 | Toggle switch | **Keep the sound of my last recording on this PC** — *To find problems* | `keep_last_sound` |

---

### Tab 3: `Speaking`
Wrapped in a clean vertical layout (`12 px` card spacing, `16 px` side margins; `QScrollArea` fallback if resized small):

- **Intro `QLabel`**: `The voice the app uses to read text out loud, for you and for other programs.`
- *(If no speaker engine is installed: single card with quiet message `"The voice model is not installed."`)*
- **Card 1 — `VOICE SOURCE`** (`#171B24`, border `#262D3D`, radius `14 px`, padding `16 px 18 px`):
  - Row 1 (`QHBoxLayout`): `QLabel("Source")` (`13 px` Semibold) + stretch + `QComboBox` (`width 280 px`, `height 36 px`, values: `Kokoro`, `Windows`, `OmniVoice`).
  - Row 2 (`10 px` below): grey description `QLabel` (`12.5 px #9CA7BC`, word-wrap), displaying `SOURCE_NOTES[source]`.
  - Row 3 (`12 px` below): **PC Cost Status Banner** (`QFrame`, radius `9 px`, padding `10 px 12 px`, `QHBoxLayout` with `8 px` solid dot + wrapped `12.5 px` text):
    - `ok` (Kokoro / Windows / roomy GPU): fill `#12261E`, border `#1F4A35`, dot `#22C55E`, text `#4ADE80`.
    - `warning` (tight GPU, e.g., OmniVoice on 4 GB card): fill `#261E11`, border `#6B4B18`, dot `#F59E0B`, text `#FCD34D`.
    - `problem` (no GPU / insufficient VRAM): fill `#261418`, border `#7F242C`, dot `#EF4444`, text `#FCA5A5`.
    - `checking` (while GPU probe runs): fill `#151923`, border `#262D3D`, dot `#60A5FA`, text `#9CA7BC`.
- **Card 2 — `VOICE AND SPEED`** (`#171B24`, border `#262D3D`, radius `14 px`, padding `16 px 18 px`):
  - Row 1 (`QHBoxLayout`, `8 px` spacing): `QLabel("Voice")` (`13 px` Semibold, fixed width `56 px`) + `QComboBox` (`Expanding`, `height 36 px`, e.g., `Bella (American, female)`) + primary blue `QPushButton("Test")` (play icon, `width 76 px`, `height 36 px`) + secondary dark `QPushButton("Stop")` (stop-square icon, `width 76 px`, `height 36 px`).
  - Divider: `1 px #222836` (`14 px` vertical margin).
  - Speed header (`QHBoxLayout`): left `QLabel("Speed")` (`13 px` Semibold `#E8ECF4`) + right `QLabel("100%")` (`13 px` Semibold `#60A5FA`).
  - `QSlider` (`70..150`, step `5`, default `100`).
  - Tick labels row (`11 px #6F7B91`): `70%` at left (`0%`), `100%` positioned at `37.5%` along track width (matching exact value position of 100 between 70 and 150), `150%` at right (`100%`).

---

### Tab 4: `Connections`
Vertical layout (`12 px` card spacing, `16 px` side margins):

- **Intro `QLabel`**: `Other programs on this PC can listen for speech and send text to be spoken.`
- *(Conditional error banner if `speak_server` failed to bind: red Problem banner `#261418` / border `#7F242C` / text `#FCA5A5` at top.)*
- **Card 1 — `MOUSE 4 REQUESTS`** (`#171B24`, border `#262D3D`, radius `14 px`, padding `16 px 18 px`):
  - Switch row (`QHBoxLayout`): `QLabel("Mouse 4 records a request that is sent out, not typed")` (`13 px` Semibold `#F3F5F8`) + stretch + Toggle Switch (`assistant_shortcut`).
  - Divider: `1 px #222836` (`12 px` vertical margin).
  - Label `QLabel("Send requests to")` (`13 px` Semibold `#E8ECF4`) + quiet helper `QLabel("Leave empty if programs listen on their own.")` (`12 px #7B869E`).
  - Input row (`QHBoxLayout`, `8 px` spacing, `8 px` top margin): `QLineEdit` (`height 36 px`, placeholder `http://127.0.0.1:3080/api/...`, monospace/UI hybrid) + primary blue `QPushButton("Save")` (`width 76 px`, `height 36 px`). Also saves on `<Return>`. Briefly shows a subtle green confirmation `"Saved."` (`#4ADE80`, `11.5 px`, fades after 2 s) below the row when saved.
- **Card 2 — `LOCAL ADDRESS AND KEY`** (`#171B24`, border `#262D3D`, radius `14 px`, padding `16 px 18 px`):
  - Top row (`QHBoxLayout`):
    - Left `QVBoxLayout`: quiet label `Local address` (`11.5 px #8F9BB0`) + selectable monospace `QLabel("http://127.0.0.1:47800")` (`13.5 px #F3F5F8`).
    - Right: secondary dark `QPushButton("Copy the key")` (copy icon, `height 36 px`, padding `0 14 px`). On click, briefly changes label to `"Copied"` with `#4ADE80` check icon for `1.5 s`.
  - Recessed endpoints box (`QFrame`, `#11141B`, border `1 px #222836`, radius `10 px`, padding `12 px 14 px`, `12 px` top margin):
    - `QGridLayout` (2 columns, `6 px` row spacing):
      - `/events` (`#7DD3FC` monospace) | `Hear what you say, live` (`#9CA7BC`, right- or left-aligned cleanly)
      - `/speak` | `Say text out loud`
      - `/synthesize` | `Get text as a sound file`
  - Quiet footnote (`12 px #7B869E`, `10 px` top margin): `Every request needs the key in the X-Voice-Key header.`

---

### Tab 5: `Microphone`
Vertical layout (`12 px` card spacing, `16 px` side margins):

- **Intro `QLabel`**: `The Windows volume of your microphone. Voice Hub can hold it steady when another program changes it.`
- **Card 1 — `MICROPHONE LEVEL`** (`#171B24`, border `#262D3D`, radius `14 px`, padding `16 px 18 px`):
  - Top row (`QHBoxLayout`): `QLabel("Microphone volume: 100%")` (`14 px` Semibold `#F3F5F8`) + stretch + live status badge `QLabel("Now: 100%")` (`#12261E`, border `#1F4A35`, text `#4ADE80` when matching wanted; switches to amber `#261E11` / `#6B4B18` / `#FCD34D` if mismatched while `keep_mic_level` is off).
  - `QSlider` (`0..100`, `10 px` top margin), with quiet `0%` (left) and `100%` (right) labels (`11 px #6F7B91`) directly below.
  - Divider: `1 px #222836` (`14 px` vertical margin).
  - Switch row (`QHBoxLayout`): left `QVBoxLayout` (`Keep this volume` in `13 px` Semibold `#F3F5F8` + `Put it back when another program changes it` in `12 px #8F9BB0`) + stretch + Toggle Switch (`keep_mic_level`).
- **Card 2 — `RECENT VOLUME CHANGES`** (`#171B24`, border `#262D3D`, radius `14 px`, padding `16 px 18 px`, vertical `Expanding` policy):
  - Header `QLabel("RECENT VOLUME CHANGES")` (`10.5 px` uppercase Semibold `#7B869E`).
  - Recessed read-only `QTextEdit` / `QPlainTextEdit` (`#11141B`, border `1 px #222836`, radius `10 px`, padding `12 px 14 px`, thin scrollbar):
    - Entries append newest-at-bottom (or newest-at-top) with monospace timestamp (`HH:MM` in `#6F7B91`) + plain-English entry (`#E8ECF4`), e.g. `14:12   Discord lowered microphone from 100% to 74% — restored to 100%.`
    - Empty state (when no external app has changed the volume yet): centered/left quiet `#6F7B91` text `No other app has changed the microphone volume since Voice Hub started.`

---

## 7. The On-Screen Sign (`overlay.py`)

A single lightweight borderless, click-through, always-on-top Qt `QWidget` positioned at top-center of the primary screen (`y = 12 px` from top edge, horizontally centered).

- **Qt window flags & attributes:**
  - `Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus`
  - `setAttribute(Qt.WA_TranslucentBackground, True)`
  - `setAttribute(Qt.WA_ShowWithoutActivating, True)`
  - Plus Win32 `WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW` verification so it never steals keyboard focus or intercepts mouse clicks.
- **Total overlay canvas size:** `592 × 114 px` (includes `16 px` transparent outer padding on all sides so the soft glow and drop shadow are never clipped).

### State 1: Recording (`sign-recording.png`)
- **Pill geometry:** `172 × 38 px`, full capsule corner radius `19 px`, centered horizontally at top of canvas (`y = 16 px` inside canvas).
- **Surface:** `rgba(34, 15, 19, 0.90)` semi-transparent dark crimson-obsidian fill; crisp `1.5 px` border `rgba(239, 68, 68, 0.85)`; subtle outer glow (`blur 16 px`, `rgba(239, 68, 68, 0.30)`) + soft dark drop shadow (`0, 6 px, blur 18 px`, `rgba(0, 0, 0, 0.45)`).
- **Contents (left → right, vertically centered, `14 px` horizontal inner padding):**
  1. Pulsing red dot (`10 px` solid `#EF4444` circle inside animated `18 px` halo ring `rgba(239, 68, 68, 0.30)`).
  2. `10 px` gap → `Dictating`, or `Listening` when the owner's word started it (`Segoe UI 14 px Semibold #FFFFFF`).
  3. `12 px` gap → 4 minimalist rounded vertical audio-level bars (`2.5 px` wide, `3 px` gap, height `6–18 px` driven by live mic RMS at `30 FPS`, coloured `#FCA5A5` center bars and `#EF4444` outer bars).

### State 2: Recording with Live Words (`sign-recording-with-words.png`)
- **Top:** Exact Recording pill above.
- **Gap:** `8 px` below pill (`y = 62 px` inside canvas).
- **Live words bar:** `560 × 36 px`, corner radius `12 px`, centered horizontally.
  - **Surface:** `rgba(17, 21, 30, 0.88)` semi-transparent dark obsidian fill; crisp `1 px` border `rgba(148, 163, 184, 0.20)` (`#2E3648`); soft drop shadow (`0, 6 px, blur 18 px`, `rgba(0, 0, 0, 0.42)`).
  - **Text:** Centered single line, `Segoe UI 13.5 px Regular #E8ECF4`, horizontal padding `16 px`. Shows the last ~70 characters starting on a word boundary with leading `…` when truncated. Hidden smoothly (`120 ms` fade) when empty or when `show_words` is OFF.

### The small listening sign (`listening_sign.py`)

**Teaching and testing the word** ([teach_page.py](../teach_page.py)) happen inside the card *Always listening*, not in a window of their own: a quiet counter, what to say in `24 px` semibold in the middle, a quiet line on how to say it, a banner with what came of the last one, and *Stop* on the right. The list of tries stays until it is closed.

**Nothing steady by default** (26 December 2026). The sign shows only short messages, one pill in the place described here: *Writing it down...*, *Sent to Phantom* (2.5 seconds), why nothing was sent (4 seconds), *Not sent: no “Phantom” in it* in grey (6 seconds, a click opens the list), and a problem of Always listening or Talk memory that lasts, in amber, once, for 6 seconds. Whether they listen or keep is said in their cards, on Home and in the tray menu (*Always listening: say "Phantom"*, *Talk memory: keeping 30 s*, *Pause talk memory*). The two steady pills below are only there with *Keep the small signs on the screen* (`steady_signs`), the last switch of the group *Sign on screen*.

As long as *Always listening* is on: a pill of `26 px`, as wide as its words, `12 px` semibold, in the middle of the place of the big sign, which replaces it while recording. Green (`TONES["ok"]`) with *Say "Phantom"*, grey while it pauses, amber when it cannot listen. It stands still, and a click switches the listening off.

As long as *Talk memory* is on, a second pill of the same height stands `6 px` to the right of it, or alone when nothing listens. They are one window. The reply window keeps clear of it and of the big sign. Violet, a colour nothing else here has: `rgba(28, 23, 48, 0.88)`, border `#40346B`, dot `#A78BFA`, text `#DDD6FE`, with *Keeping 30 s* and a pause symbol on the right; amber when only a part is kept. Paused: grey, *Talk memory paused* with a play symbol. The symbol says what a click does. While the talk is written down it is amber (*Writing it down...  Esc stops*, a click stops it too), then violet *Sent to Phantom* for 2.5 seconds, or amber with the reason for 4.

### State 3: Processing *(exact pixel spec — matching `sign-recording.png` geometry & `window-dictation-processing.png` amber palette)*
- **Pill geometry:** `172 × 38 px`, full capsule corner radius `19 px`, exact same screen position as Recording pill (no layout jump when switching from Recording → Processing).
- **Surface:** `rgba(36, 27, 14, 0.90)` semi-transparent deep amber-obsidian fill; crisp `1.5 px` border `rgba(245, 158, 11, 0.85)`; subtle warm outer glow (`blur 16 px`, `rgba(245, 158, 11, 0.26)`) + soft dark drop shadow (`0, 6 px, blur 18 px`, `rgba(0, 0, 0, 0.45)`).
- **Contents (left → right, vertically centered, `14 px` horizontal inner padding):**
  1. Warm pulsing amber dot (`10 px` solid `#F59E0B` circle inside animated `18 px` halo ring `rgba(245, 158, 11, 0.28)`).
  2. `10 px` gap → `Processing...` (`Segoe UI 14 px Semibold #FEF3C7`, fixed left-anchor inside pill so trailing `.` / `..` / `...` cycling every `350 ms` does not jitter the word horizontally).
  3. Audio bars are hidden during Processing.
- **Live words bar:** Remains visible if words were already displayed until transcription finishes, then fades out with the pill when processing ends.

---

## 8. Wording Changes (`old text -> new text`)

All wording stays plain, calm English; long parenthetical checkbox strings were split into a short scannable title plus a quiet subtext where helpful:

- `What the app does on your PC from the moment you start dictating until you stop.` -> `What the app does on your PC while you are recording.`
- `Type while I speak (off: type everything once when I stop)` -> **Title:** `Type while I speak` / **Subtext:** `Off: type everything once when I stop`
- `Show the sign on top of the screen (red: recording, amber: processing)` -> **Title:** `Show the sign on top of the screen` / **Subtext:** `Red while recording, amber while processing`
- `Mute all other sound (calls, games, notifications)` -> **Title:** `Mute all other sound` / **Subtext:** `Calls, games, and notifications`
- `Hide my voice from other apps (set them to CABLE Output)` -> **Title:** `Hide my voice from other apps` / **Subtext:** `Set other apps to CABLE Output`
- `Raise the microphone to 100% so faint speech is heard` -> **Title:** `Raise the microphone to 100%` / **Subtext:** `So faint speech is heard clearly`
- `Escape cancels the recording (nothing is typed, copied or sent)` -> **Title:** `Escape cancels the recording` / **Subtext:** `Nothing is typed, copied, or sent`
- `Ignore a recording I stop almost at once (a click by mistake)` -> **Title:** `Ignore a recording stopped almost at once` / **Subtext:** `Prevents accidental clicks`
- `Keep the sound of my last recording on this PC, to find problems` -> **Title:** `Keep the sound of my last recording on this PC` / **Subtext:** `To find problems`
- `How other programs on this PC use the app: they can hear what you say, make it speak, and get sound files.` -> `Other programs on this PC can listen for speech and send text to be spoken.`
- `Mouse 4 records a request and sends it out (it is not typed)` -> `Mouse 4 records a request that is sent out, not typed`
- `Send the Mouse 4 request to this address (leave empty if programs listen themselves):` -> **Label:** `Send requests to` / **Subtext:** `Leave empty if programs listen on their own.` (+ explicit `Save` button)
- `Copy the secret key` -> `Copy the key`
- `Every request needs the secret key in the header X-Voice-Key.` -> `Every request needs the key in the X-Voice-Key header.`
- `The Windows volume of your microphone. The app can hold it in place when another program lowers it.` -> `The Windows volume of your microphone. Voice Hub can hold it steady when another program changes it.`
- `Wanted: 100%     Now: 100%` -> **Left label:** `Microphone volume: 100%` / **Right badge:** `Now: 100%`
- `Keep it at this level (put it back when another app changes it)` -> **Title:** `Keep this volume` / **Subtext:** `Put it back when another program changes it`

---

## 9. Spec Overrides Over Mockup Images

Where an image differs slightly from the production spec, follow the spec:

1. **`window-dictation-recording.png` — Separate lower cards:** In the rendered mockup, `Speech model` and `What you said` appear inside one combined lower card. In the implementation, **keep them as two separate cards** with the standard `12 px` gap (matching `window-dictation-ready.png` and `window-dictation-processing.png`). The expandable `What you said` box naturally shrinks by ~40 px while the recording waveform is visible.
2. **`sign-recording-with-words.png` — Tighter pill-to-bar gap and slimmer width:** The mockup shows a larger visual gap (~28 px) and slightly taller words bar for readability on the 16:9 canvas. In production, use the exact values in Section 7: `8 px` vertical gap between the `172 × 38 px` pill and the `560 × 36 px` live words bar.
3. **`window-while-dictating.png` — Default state of last switch:** The mockup shows `"Keep the sound of my last recording on this PC"` in the OFF position solely to illustrate the OFF toggle pill style. The app's actual default remains whatever is stored in `settings.py` (`True`).
4. **`window-connections.png` — Endpoint column alignment:** In the recessed endpoints box, left-align the description column at a fixed x-offset (`140 px` from box left) so `/events`, `/speak`, and `/synthesize` and their descriptions form a crisp two-column table.
5. **Outer dark canvas margin in window mockups:** The tiny dark border around the rounded window in the PNGs exists only to display the `14 px` rounded window corners against a dark frame; the actual Qt window has no opaque outer border outside its `14 px` rounded edge.
