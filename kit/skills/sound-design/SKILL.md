---
name: sound-design
description: Design and implement game audio in Godot - audio bible, sourcing CC0 or generated sounds, buses, 3D players, sounds driven by game data, and verifying every sound with audio_check.py since Claude cannot hear. Use for any audio work order.
---

# Sound design

You can't hear. Your verification channel is numbers and pictures, and the
human's ears at review.

## The audio bible: docs/audio/SOUND.md

Mood in three words, what's diegetic, the soundscape layers (for a river:
bed, near-water detail, wind, birds, insects), the sounds each mechanic needs
and what they communicate (line tension, a rise, a strike), loudness targets,
music (later), not-this list. Proposed by you, decided by the human.

## Sourcing

1. CC0 first: Freesound filtered to CC0, Sonniss GDC bundles (royalty-free;
   record the licence terms), Kenney audio. Record source URL, author, licence
   in `docs/ASSETS.md`. No licence you can state → don't use it.
2. Generated: noise + filters in Python (numpy, write WAV) or Godot
   `AudioStreamGenerator` for sounds driven live by data (river loudness by
   flow speed, line whistle by tip speed).
3. Format: `.ogg` for loops and ambience, `.wav` for short SFX; 48 kHz;
   loops cut at zero crossings and checked for clicks.

## Verify every sound

```bash
python <kit>/tools/audio_check.py assets/audio/river_bed.ogg --png /tmp/a/river_bed.png
```
Prints length, sample rate, channels, peak dBFS, RMS/loudness, clipping,
DC offset, loop-seam jump, and a verdict line (`AUDIO-CHECK: PASS|WARN|FAIL`);
writes a spectrogram + waveform PNG. Look at the PNG: describe what it shows
(broadband hiss, tonal peaks, transients) and whether that matches the
bible. Peaks below -1 dBFS; ambience beds well below SFX.

## Implement in Godot

- Buses: Master, Ambience, SFX, Music, UI (`default_bus_layout.tres`).
- `AudioStreamPlayer3D` for world sounds with attenuation set to the scene's
  scale; `AudioStreamPlayer` for UI.
- Hook sounds to existing signals and values (cast released, line tension,
  fish strike); don't change gameplay logic.
- Verify the game still runs: `remote_godot.sh run` PASS.

## Review

The human judges sounds by listening. Send the sound files themselves as review
items, each captioned with what to listen for; the review site shows a player
for each one, at the top of the page. Spectrograms are for your own check:
leave them out, or send them named after their sound (`hammer_1.png` beside
`hammer_1.wav`) so the site folds each into its player behind a Graph button
instead of showing a wall of pictures. Never send a sound only as a picture,
and never put the sound files in `--attach`.

```bash
python <kit>/tools/send_review.py --game "<Game>" --dept audio --topic "<what>" \
  --note "<how they were made and checked>" \
  assets/audio/sfx/hammer_1.wav:"Hammer 1: a dull wooden knock, no ring" \
  /tmp/a/hammer_1.png:"Hammer 1: spectrogram"
```
