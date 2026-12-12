---
name: resource-lanes
description: Gate heavy jobs (Blender renders/bakes/exports, Godot runs, AI model jobs) through tools/lanes.py so several Claude sessions can work in parallel without exhausting RAM or VRAM. Use whenever you launch a heavy process, and when the user asks what's running or why a job is waiting.
---

# Resource lanes

Parallel sessions share one machine. Every heavy command goes through the gate:

```
python <kit>/tools/lanes.py run --mem <RAM> --vram <VRAM> --tag <tag> [--timeout S] -- <command...>
```

`<kit>` is where the kit is cloned (`~/claude-gamedev-kit`; on Windows
`%USERPROFILE%\claude-gamedev-kit`). The game's CLAUDE.md records the path.

## Sizes to ask for

Starting points; adjust after `lanes.py status` shows real use.

| Job | --mem | --vram | --tag |
|---|---|---|---|
| Blender build script (no render) | 2G | 0 | blender |
| Blender EEVEE preview renders | 3G | 2G | blender |
| Blender Cycles render / bake | 4G | 4G | blender |
| Godot headless import / smoke run / tests | 2G | 0 | godot |
| Godot windowed run / capture | 3G | 2G | godot |
| `remote_godot.sh` (any mode) | automatic: 3G/2G, shot 3G/3G, movie 4G/3G | | godot |
| A performance measurement | `--exclusive` (`GODOT_EXCLUSIVE=1`) | | godot |
| glTF export | 2G | 0 | export |
| Local AI model (image/3D gen) | 8G | model size + 1G | ai |

On the 8 GB GPU machine, Cycles + a windowed Godot + a local model won't fit
together; the gate will queue them. That's the point. Don't lower requests to
skip the queue.

## Two render machines

`remote_blender.sh` runs on the engine machine (default), here
(`RENDER_HOST=local`) or on whichever has a lane free now
(`RENDER_HOST=auto`: the engine machine first). Each machine has its own
lanes; the tool takes the lane on the machine that renders. When an artist
waits on a busy engine machine, `RENDER_HOST=auto` is the first thing to try.
SETUP.md "Blender on the control machine too" has the details.

**A GPU shared with programs that don't take lanes** (for example a local AI
model server). Its `~/.lanes/config.json` sets `vram_floor`: a job asking
for VRAM waits while the real free VRAM is under it (`[lanes] waiting ...:
VRAM free 1.2G under the floor 6.0G (GPU in use outside the lanes)`); under
`auto` it goes to the engine machine instead. Never stop or unload those
models to make room, and don't lower the floor to get a render through.

**Godot on the engine machine:** `remote_godot.sh` takes its lane by
itself (on the engine machine, released when Godot exits, at its time limit,
or when your ssh drops). Don't wrap it in your own holder: home-made holders
waiting on a flag file kept lanes for ~30 minutes when ssh hung (2026-12-10).

## Behaviour

- Waits (printing why) until the request fits under RAM/VRAM budgets and the
  tag's slot limit, runs the command, releases on exit. Exit code is the
  command's; 75 means `--timeout` expired while waiting.
- Lanes held by dead processes are reclaimed automatically.
- `--limit S`: the command's process tree is killed S seconds after the lane
  is granted (exit 124). The lane records that limit; a lane more than 60 s
  past it is dropped as stale (a reused process id can't keep it).
- `--watch-ssh` (or `--watch-pid P`): when the sshd session that started the
  job ends, stop waiting, or kill the command's tree and release (exit 129).
  Windows OpenSSH leaves a remote command running after the client dies, so
  use it for anything started over ssh.
- `--exclusive`: wait until no other lane is held, then hold the whole
  RAM/VRAM budget (exit code is the command's). While it waits, new lanes
  queue behind it. For performance measurements; `remote_godot.sh` does this
  with `GODOT_EXCLUSIVE=1`.
- `--once`: print one wait line (on stdout) instead of one per change of
  reason.
- `--vram-floor S` (or config `vram_floor`): a job with `--vram` (and any
  `--exclusive` run) also waits while the GPU's real free memory is under S,
  or while it can't be read (no or failing `nvidia-smi`: fails closed). With
  several GPUs the one with least free memory counts (or the single
  `CUDA_VISIBLE_DEVICES` index).
- `lanes.py check --mem M --vram V --tag T`: would it start now? Reserves
  nothing; `LANES-CHECK: FITS` (exit 0) or `LANES-CHECK: WAIT (<why>)` (1).
- On Linux a hang-up or kill (SIGHUP, SIGTERM) ends the job and frees the
  lane, like Ctrl-C.
- `lanes.py status` lists holders and headroom; `lanes.py config` shows the
  config at `~/.lanes/config.json` (reserves, VRAM floor, per-tag slots, poll
  interval).

## One Godot per checkout

Two Godot processes in the same project folder corrupt its `.godot/` cache.
`tools/godot_check.py` takes a per-checkout lock; for other Godot commands
in a shared checkout, run them one at a time. Separate worktrees each have
their own `.godot/`, so they can run in parallel (gated by lanes).

## Parallel sessions

One session per git worktree:
```
git worktree add ../<game>-<topic> -b <topic>
```
(or `claude --worktree <name>`). Give each session one topic and a "don't
touch" list (files another session owns). Merge back one at a time; after each
merge run the godot-run import + smoke run before the next.
