---
type: feature
title: Facts
description: Lasting truths about the owner and their work, one topic per page.
version: "1.0.0"
---

# What a fact page is

A lasting truth about the owner or their work. One topic per page.

# How to write one

- Before adding a page, look in [the list](index.md) for a page on the same topic and rewrite that page.
- The page always holds the current truth. Rewrite it in place; keep no history in it.
- File name: the topic in lowercase letters, digits and hyphens, such as `ticket-style.md`.
- Start the page with this block. The description is one sentence on one line that says when to open the page.

```
---
type: fact
title: Ticket style
description: How the user wants issue tickets worded.
updated: 2026-12-10
by: general-agent
---
```

- A fact replaced by another page gets `status: deprecated` and `superseded_by: <file name>`.

# Latest change

1.0.0 - Created.
