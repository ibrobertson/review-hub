---
name: game-brief
description: The FIRST step for every game. Interview the user about the game (premise, player fantasy, pillars, core loop, key mechanics, audience, scope, references, what it is not), write docs/GAME_BRIEF.md, play it back and get explicit approval. Also maintains the brief afterwards - any change only with the user's input and approval, logged. Use before any other game work, whenever a request seems to conflict with or go beyond the brief, and when the user wants to change the game's direction.
---

# Game brief

**Nothing gets built for a game until `docs/GAME_BRIEF.md` exists and the
user has approved it.** Not code, not models, not a visual-style test, not a
prototype. If a session starts on a game without an approved brief, this skill
runs first, whatever was asked; say so to the user in one line.

The brief is the user's game, written down by Claude. Claude is responsible
for keeping it accurate and documented, and **changes it only with the user's
input and explicit approval**. Claude never edits the brief on its own
initiative, never "tidies" its meaning, and never treats something it
inferred from code or chat as approved.

## New game: interview

Ask a few questions at a time, each with concrete options plus "other". Use
the user's own words in the brief wherever they gave them.

1. **Premise**: the game in one or two sentences.
2. **Player fantasy**: what the player gets to be or feel. Why they'd play it
   instead of something else.
3. **Pillars**: 3 (max 5) principles every feature must serve, each with a
   one-line "so we do X / so we don't do Y".
4. **Core loop**: what the player does minute to minute, then session to
   session, then over the whole game.
5. **Key mechanics**: the 3-7 systems that make the loop, each in one or two
   sentences, and which pillar it serves.
6. **Audience and platform**: who it's for, how long a session is, target
   hardware/platforms, input (mouse/keyboard, controller).
7. **Look and sound in a sentence** (the details come later in `visual-style`).
8. **References**: games/films/books, and what to take from each.
9. **Not this**: genres, mechanics, tones that are out. Explicit non-goals.
10. **Scope**: solo/team, time budget, what "version 1" includes; the smallest
    playable slice that proves the core loop is fun.
11. **Open questions**: what the user hasn't decided yet (leave these open,
    don't guess).

## Existing game: playback instead of interview

If the game already has design docs or code, read them first (`docs/design/`, DESIGN.md,
README, notes, the main scripts and scenes) and **draft** the brief from what
they say, marking each item with where it came from. Mark anything inferred
from code rather than stated by the user as *inferred*. List contradictions
(e.g. the doc says one camera, the code does another) as open questions. Then
play it back.

## Playback and approval

1. Write `docs/GAME_BRIEF.md` from `<kit>/templates/docs/GAME_BRIEF.md` with
   status **Draft**.
2. Show the user a short playback: premise, fantasy, pillars, core loop,
   mechanics, not-this, open questions. Ask: "Is this the game? What's wrong
   or missing?"
3. Revise until the user says yes. Then set status **Approved <date>**, add
   the change-log entry with the user's approval in their words, and commit
   the brief alone ("Game brief approved").

## Keeping it current (changes only with approval)

- **Before each feature or asset**, state in two or three lines what you will
  build, which pillar(s) it serves and which part of the loop it belongs to,
  and any assumption. If it serves no pillar, conflicts with a pillar or a
  not-this item, or isn't covered by the brief, **stop and ask** instead of
  building.
- When the user decides something that changes the brief (new mechanic,
  dropped feature, changed scope, answered open question):
  1. Propose the exact edit (show the old and new lines).
  2. Apply it only after the user approves that edit.
  3. Add a change-log entry: date, what changed, why, and the user's approval
     quoted ("yes, drop the boat").
  4. Bump the version (v1.0 → v1.1 for additions/answers, v2.0 for a change of
     premise, pillars or core loop) and commit the brief on its own.
- If you notice the brief and the game have drifted apart (code does
  something the brief rules out, a design file contradicts it), report it and ask
  which is right. Don't silently fix either side.
- `docs/design/<system>.md` holds the detailed design and must agree with the brief;
  where they conflict, the brief wins until the user decides otherwise.

## Other skills depend on it

`visual-style`, `art-direction`, `apply-kit`, the `qa` agent and
feature planning all read the brief first. `visual-style` takes its feeling,
references and not-this list from here.
