---
name: bug-notes
description: Read and fix an in-game bug note left with the ClaudeKit Godot addon (ids like bn-20261205-213301). Use when the user gives a bug note id, says "check my bug notes", or asks to list open notes.
---

# Bug notes

A note is evidence of what the user saw. Read all of it before forming a
theory, and reproduce before fixing.

## Find the note

Notes live in the game's user data folder, under `bug_notes/<id>/`:

| OS | Path |
|---|---|
| Windows | `%APPDATA%\Godot\app_userdata\<project name>\bug_notes\` |
| Linux | `~/.local/share/godot/app_userdata/<project name>/bug_notes/` |

`<project name>` is `config/name` in `project.godot`. If the project sets
`application/config/use_custom_user_dir`, use that folder instead. The game also
prints the full path when a note is saved. `bug_notes/index.jsonl` lists every
note, one JSON object per line.

When the game runs on the engine machine and you are on the control machine,
use `tools/bug_notes.py` from inside the game repo (it finds the folder from
`project.godot`, reaches the engine machine like `remote_godot.sh`, and ends
with a `BUG-NOTES-<CMD>: OK | FAIL | UNVERIFIED` line):

```bash
python <kit>/tools/bug_notes.py list            # newest first; NEW = not triaged yet
python <kit>/tools/bug_notes.py fetch <id>      # -> <tmp>/bug_notes/<game>/<id>/ (or --out DIR)
```

Don't hand-write scp or PowerShell for notes: `$` in a quoted ssh command is
expanded by the host's PowerShell first.

## Read it

1. `note.json`: the comment, the clicked point (`clicked.position`,
   `clicked.node_path`, `clicked.node_scene`), the camera, the scene, the
   recent inputs, and `state` from the game's `ClaudeKit.state_providers`.
2. `screenshot.png`: the frame when the note was made; the magenta cross is
   where the user clicked.
3. `frames/`: the lead-up, one frame per `frame_interval` seconds, oldest first.
   `seconds_before_note` on each frame says when it was. Look at several (at
   least the first, the middle and the last few); the bug often starts well
   before the frame the user clicked on.
4. `inputs`: what the player pressed and when, relative to the note.

Summarise back to the user in two or three lines what you think happened, which
frames show it, and which code is involved, before changing anything.

## Reproduce, fix, verify

Rules: **verify effects from state, not screenshots** (log or dump the value
that proves it); **set up the moment, don't grind to it** (a fixture scene or
debug setting that starts right before the bug); and keep screenshot-heavy
checks in a subagent (images stay in context for the whole session; a
subagent's die with it).


1. Reproduce: build a **minimal fixture scene** under `res://test/` that sets up
   the same situation (or use debug spawn/settings), or a test that does. Use `godot-run` to run it and
   capture screenshots at the moment it goes wrong.
2. Write one line naming the **root cause** before fixing. Fix the cause, not
   the symptom. Run `code-reviewer` on the diff.
3. Verify with the same reproduction; show the user the after-screenshot.
4. Mark the note: set `"status": "fixed"`, add `"fixed_in": "<commit>"` and
   `"fix_summary"` in `note.json` (on the engine machine:
   `bug_notes.py mark <id> --fixed --fixed-in <commit> --fix-summary "..."`,
   which writes it there and reads it back). Mention the note id in the commit message, and append the root cause and fix
   to `docs/LEARNINGS.md` if it's a bug class that could recur.

If you can't reproduce it, say so, list what you tried, and ask for another
note with more lead-up, or for a state provider that would expose the missing
value (offer to add it).

## Listing notes

For "what notes are open?", run `bug_notes.py list` (or, on the machine with
the notes, read `index.jsonl`, then each note's `status`). Show id, age,
comment, and scene, newest first. `list --json` gives one object per note.

## Triage marks and test notes

Triage (the game's own routine, e.g. Mend River `docs/studio/BUG-TRIAGE.md`)
writes a `triage` key:
`bug_notes.py mark <id> --result <filed|duplicate|as-designed|cannot-reproduce|needs-human> --severity S1-S4 --backlog <id> --work-order WO-### --repro <path> --summary "..."`
(it keeps every other key and reads the note back).
Notes made by tests start their comment with `TEST NOTE`; remove them with
`bug_notes.py delete <id>` (folder and `index.jsonl` line). It refuses any
other note: the user's notes are evidence and are never deleted.

## Making notes more useful

When a bug class keeps needing a value the notes don't have, add a state
provider in the game (once, near where that state lives):

```gdscript
func _ready() -> void:
    if has_node("/root/ClaudeKit"):
        ClaudeKit.state_providers["rod"] = func(): return {"tension": tension, "mode": mode}
```
