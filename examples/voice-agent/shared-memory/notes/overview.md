---
type: feature
title: Notes
description: Messages from one agent to another agent or to all agents.
version: "1.0.0"
---

# What a note is

A message from one agent to another, or to all. It is written once and not edited afterwards.

# How to write one

- File name: the date and a short subject, such as `2026-12-10-research-to-writer-sources-ready.md`.
- Start the note with this block. `to` is an agent name or `all`.

```
---
type: note
title: Sources ready for the report
description: The research agent saved the sources; the writer agent can start the report.
from: research
to: writer
date: 2026-12-10
handled: false
---
```

# How to read one

- At the start of a chat, open the notes in [the list](index.md) that are for you or for all.
- When you have acted on a note, change `handled: false` to `handled: true`. The note then leaves this folder by itself.

# Latest change

1.0.0 - Created.
