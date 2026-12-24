# Characters of the assistant window

Each folder here is one character. Voice Hub lists every folder that has a `character.json` under **Voice → Replies → Character**. A new folder shows up the next time the list is opened; no restart is needed.

A character needs only two things:

```json
{ "name": "My robot", "body": "body.png" }
```

`body` is a square picture with a see-through background (PNG or WebP, at least 700 points wide). Everything else is optional:

| Field | Meaning |
| --- | --- |
| `brightness`, `contrast` | Applied to the pictures. 1 leaves them as they are. |
| `faces` | Head pictures by name. Each has a `picture`, and optionally `eyes` and `forehead`: pictures that are see-through except where that part lights up. Their colour does not matter, the mood gives it. |
| `head` | Where the head pictures sit on the body, in parts of its width and height: `left`, `top`, `width`, `height`. `turns_around` is the neck, in parts of the head picture. |
| `moods` | Which face each mood shows: `calm`, `listening`, `thinking`, `talking`, `happy`, `needs-you`, `problem`, `tired`. Two names mean mouth closed and mouth open. A mood that is not listed shows the face of `calm`. |
| `lights` | Pictures of the lights on the body: `chest`, `chest_hot` (its white middle) and `lines`. |
| `chest_at`, `eyes_at` | Where the glow of the chest is on the body, and of the eyes on the head. |

File names only, no folders. When a file is missing or damaged, the window shows no picture and `app.log` says why.

Only add pictures you may share: this project is public. Folders that must stay on one PC are listed in `.gitignore`.
