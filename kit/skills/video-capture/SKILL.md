---
name: video-capture
description: Record short review clips (5-20 s) of things a still can't show - game mechanics and feel (cast timing, line drift, a strike, fish behaviour), animation, VFX, camera moves, before/after comparisons - from Godot Movie Maker, Blender animation renders or frame sequences; turn them into browser-ready .mp4 with tools/make_clip.py, check them via the contact sheet, and send them to the review site. Use whenever the thing to judge moves.
---

# Video capture: clips for the review site

A still answers "does it look right?"; a clip answers "does it **move and
feel** right?". Use a clip when the decision is about timing, motion,
rhythm or cause and effect; use stills for shape, colour and composition.
Often send both: the clip plus a few full-size key frames as a subject
gallery (`frame_02.png:"Cast > 0.4 s"`). The contact sheet is for your own
check; its tiles are too small for the human.

| Department | Typical clips |
|---|---|
| Design, engineering | A mechanic end to end (cast, mend, drift, strike, fight), before/after a tuning change, a bug reproduced |
| Systems | Flow field, weather or time-of-day running (sped up) |
| Art, animation | Turntables, idle/swim cycles, foliage in wind |
| Tech art | Water, rise rings, splashes, wakes, VFX timing, LOD pops |
| Audio | A moment with its sound (`--audio`), when the sync matters |
| QA | A failing scenario, recorded by the test scene |

## 1. Record frames

Always fixed-timestep, so frames are exact and repeatable (never screen
recording, never real-time).

**Godot (Movie Maker)**: make a small test scene that sets up the moment
(test-writing skill: scripted scenario scenes), then
`godot --path . res://test/clip_<thing>.tscn --write-movie <abs>/frames/f.png --fixed-fps 30 --quit-after <frames>`.
Never with `--headless` (it aborts). It needs a real window: see the limit below.
Script the input (no human at the controls), and print the state as JSON
each second so QA can check numbers against the clip.

**Blender**: render the animation to a numbered PNG sequence
(`blender-build` scripts, `scene.render.filepath = ".../frames/f"`; Eevee,
low samples), through `tools/remote_blender.sh`. Turntables: 72-120 frames.

**Existing frames** (`--capture` sequences, any numbered stills) work too.

**From the control machine** (Godot on the engine machine): from the game repo,
`<kit>/tools/remote_godot.sh movie res://test/clip_<thing>.tscn <frames> [--fps 30]`
(`main` for the main scene). It records in the engine machine's logged-in
desktop session (the window opens off screen and closes by itself), copies
the frames back to `screenshots/remote/movie-<time>/frames/`, and runs
`make_clip.py` into `clip.mp4` + `clip.sheet.png` there (needs ffmpeg).
Verdict `GODOT-MOVIE: PASS`, `MOVIE-COPY: OK (...)` and a `CLIP:` line.
Copy-back retries 3 times (`GODOT_COPY_TRIES` / `GODOT_COPY_DELAY`); if it
still fails, the local folder stays with `copy-failed.txt` and the host
keeps the frames, printing `MOVIE-COPY: FAIL (<stderr>)` and
`GODOT-MOVIE: UNVERIFIED (...)` (exit 2, never a plain `PASS`). If nobody is
logged in there, nothing runs (`UNVERIFIED`); tell the producer. Frames are the window
size (Godot default 1152x648 unless the project sets one). Movie Maker also writes
`f.wav` next to the frames (the game audio; pass it with `--audio` if sound
is the question).

## 2. Make the clip (control machine, needs ffmpeg)

```
python <kit>/tools/make_clip.py frames/ -o reviews_tmp/cast.mp4 --fps 30
python <kit>/tools/make_clip.py frames/ -o cast_half.mp4 --speed 0.5 --label "half speed"
python <kit>/tools/make_clip.py movie.avi -o strike.mp4 --start 2 --seconds 6 --audio strike.wav
```

It writes an H.264 mp4 (plays in the browser, max 20 s, scaled to 1280
wide) and `<name>.sheet.png`, a contact sheet of 8 timed frames. Verdict
line: `CLIP: OK|WARN|FAIL`.

Rules:
- **One moment per clip**, 5-20 seconds. Start just before the action.
- Fast actions get a slow copy too (`--speed 0.5` or `0.25`, labelled).
- Before/after: two clips with `--label before` / `--label after`, same
  camera and seed.
- No sound unless sound is the question.

## 3. Check it yourself first

Claude can't watch video. **Read the contact sheet** (and a few raw frames
at the key moment): is the action in frame, the timing where it should be,
no black or frozen frames, nothing popping? Compare the logged JSON to the
design's numbers. Art clips go through the art-director like stills.

**The first frame must be the intended shot** (from a
Mend River redline: a clip whose first frame isn't the intended content is
confusing). The review
site shows frame 0 as the thumbnail and the paused picture. Start recording
only after the camera has reached its position and settled. Captures that move
the camera in their first frames leave one or two frames of the previous
view. `make_clip.py` drops a hard cut in the first 3 s by itself and says so in
its verdict, but it can't tell when a camera is still gliding into place.
Look at frame 0 yourself (`ffmpeg -i clip.mp4 -frames:v 1 f0.png`) and use
`--start` until it shows the subject.

## 4. Send it

```
python <kit>/tools/send_review.py --game "<Game>" --dept <your department> --topic "<what>" \
  --note "<what to watch for; the decision, as a question>" \
  cast.mp4:"cast at 1x" cast_half.mp4:"half speed" \
  f12.png:"Cast key frames > loop back" f30.png:"Cast key frames > release"
```

On the review page the clip loops muted; clicking it opens it large with
controls, speed (1/4x, 1/2x, 1x), frame step (`,` `.`), timestamped comments,
and (on Review Hub) **Annotate Current Frame** to draw redlines directly on a
paused frame. Feedback comes back via `send_review.py --collect` as
`redline_<review>__<clip>.md` (timestamped comments) and/or
`redline_<review>__<clip>_t<sec>s_r<id>.png` (composited frame redlines).

Clips are kept in the review folder like images (in git with the repo copy
of the reviews, so keep them small: a 10 s clip should be under ~5 MB).
