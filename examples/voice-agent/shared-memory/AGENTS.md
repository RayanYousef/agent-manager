# Shared memory rules

Every agent reads and writes this folder.

- Start at `index.md`. Open a page only when its description fits the request.
- Never write an `index.md` or `manifest.json`: a program writes them after every chat.
- Never change the `version` or the "Latest change" line of an `overview.md`: the same program does it.
- A lasting fact goes in `facts/`. Follow `facts/overview.md`.
- A message for another agent goes in `notes/`. Follow `notes/overview.md`.
- One topic per page. Before adding a fact, look for a page on the same topic and rewrite it.
- Never put passwords, keys or tokens in this folder.
