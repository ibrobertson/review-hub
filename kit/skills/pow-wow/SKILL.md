---
name: pow-wow
description: A Pow Wow is the human and the producer (the main session) talking a question through in chat, for anything too big for the review site's answer box - design choices with trade-offs, art direction, scope, toolkit proposals. Use when the human says "pow wow" (optionally naming a topic), when they ticked Pow Wow on a question on the review site, or when the producer needs a real discussion before a decision.
---

# Pow Wow: talk it through with the human

The answer box on the review site is for quick answers. When the human ticks
**Pow Wow** instead (or says "pow wow" in chat), the producer, the main
session they talk to, runs a discussion. Never hand a Pow Wow to a
subagent: background agents can't hold a conversation.

## 1. Gather the topics

```
python <kit>/tools/send_review.py --game "<Game>" --collect   # answers and decisions from Review Hub (or Downloads in legacy mode)
python <kit>/tools/board.py --attention                       # NEEDS-YOU: pow wow ... lines
```
Each Pow Wow item points to an answers or decisions file in
`docs/studio/inbox/` (the question, any comment the human added) and to its
review and work order. If the human named a topic in chat, start with it.

Say what's on the list in one line each and ask which to start with (or
take them in order if there are few).

## 2. One topic at a time

For each topic, before asking anything, give the human what they need in
plain words, short:
1. **The question**, and why it matters for the game (which pillar, what
   the player would feel).
2. **What exists today** (from the code and docs you've read, not guessed).
3. **The options**, each with what it means in play and what it costs
   (time, performance, risk); show pictures or clips from the review if
   there are any.
4. **Your recommendation** and why, clearly marked as yours.

Then listen. Follow their thinking; offer an example, a sketch, a quick
render or a clip when words aren't enough (send it as a review, `--dept`
of the topic). Don't push; don't pile up questions: one at a time. If the
discussion turns up new work, note it as a ticket.

Close each topic by saying back the decision in one or two sentences and
getting a yes.

## 3. Record it (the same turn)

- The decision, **with the human's own words**, into the owning doc's
  decision log (design file, STYLE.md, SOUND.md, ROADMAP change log...) and
  into the work order (`## Decisions (Pow Wow, <date>)`); set the work
  order's status to `ready` (or what follows) and its gate notes.
- Toolkit proposals: a `Toolkit decision: approved|declined (user,
  <date>): "<their words>"` line under the proposal, and the change in the
  kit with docs/TOOLKIT-LOG.md if approved.
- Move the answers/decisions file to `docs/studio/inbox/filed/` once every
  item in it is applied, then `board.py --check`, `--write`, and
  `send_review.py --board`, commit.
  Publishing the board is what marks the Pow Wow resolved on Review Hub
  (v1.0.3+): the review leaves Pow Wow once its work order is out of
  `waiting on user`, and Pow Wow decisions clear once they are collected and
  no longer on the board. Check with
  `curl -s <hub>/api/projects/<slug>/overview` (`pow_wow_reviews`,
  `pow_wow_decisions` empty) and say so in the closing line.

## Ending

Stop when the human wants to, even mid-list; what's left stays in Needs you
as Pow Wow items. Finish with one line per decision and what the studio
does next.
