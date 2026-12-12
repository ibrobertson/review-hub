# Toolkit log

Every skill, tool, agent or MCP connector added to or changed in the kit's
studio after a "Toolkit proposal" (STUDIO.md, "Growing the toolkit"), with
the human's approval, in the order they were logged.

| change | proposed by (work order) |
|---|---|
| `tools/send_review.py --attach` hardened (PIPE-009): supports both repeated `--attach f1 --attach f2` and legacy multi-file `--attach f1 f2`, never silently swallows `path:"caption"` items or uncaptioned media into `--attach` (handles Windows drive paths, missing files, and text-only `--attach` reviews), with stdlib unit tests (`tools/test_send_review.py`) and `REVIEW-SITE.md` docs | art-director (Mend River WO-035; built in WO-051) |
| `tools/ref_search.py commons "<query>" --out <dir>`: Wikimedia Commons photo search and download (stdlib only) with descriptive User-Agent, JPEG/PNG/WebP filtering, HTTP 429/503 `Retry-After` and exponential back-off, `LINKS.md` rows + `commons_meta.json` attribution, `REF-SEARCH-COMMONS: PASS/FAIL`, and unit tests (`tools/test_ref_search.py`) | art-director (WO-024; built in WO-027, Mend River) |
| `tools/sketch.py` (+ `tools/test_sketch.py`): Pillow-only design schematic helper (timeline bands, side-view & top-down 2D views, clipped line charts, callouts, legends, tables, `SKETCH: PASS/FAIL`); `skills/design-spec/SKILL.md`, `README.md`, `SETUP.md` updated | designer (WO-001, WO-002); built by systems-engineer (WO-026, Mend River) |
| ART-CHECKLIST: captions say whether an in-engine image shows the approved asset or a placeholder; a placeholder change is never presented as a Locked-element change | art-director (Mend River WO-032) |
| Checkpoints: every working agent commits `WIP WO-###:` on its branch after each step that works (at least every 20 min) and keeps a `## Progress (<agent>)` section in the work order; producer skill and STUDIO.md say how to resume an interrupted order | the human's request |
| Multi-AI subagent dispatch: `tools/install.sh` and `install.ps1` now link skills & agents into `~/.claude`, `~/.gemini/config`, `~/.config/opencode`, and `~/.agents`; `AGENTS.md`, `templates/AGENTS.md`, `STUDIO.md`, and `skills/producer/SKILL.md` document how every AI harness spins up department subagents from `agents/*.md` | the human's request |
| LEARNINGS: headless MultiMesh keeps no instance transforms | WO-014 |
| tools/bug_notes.py (list, fetch, mark, delete over SSH) approved; built in WO-030 | WO-021 |
| Approved: test runner and test mode (WO-025), sketch.py (WO-026), ref_search commons (WO-027), perf mode (WO-028) | WO-001, WO-002, WO-009, WO-018, WO-022, WO-024 |
| Test runner template hardened (engine errors fail a test, zero tests FAIL, `known_bug_*`), runs from `_initialize()` and awaits coroutine tests; `remote_godot.sh test` / `godot_check.py test`: import first when the class cache is missing or stale, timeout (`TESTS: UNVERIFIED`) | systems-engineer (WO-009, WO-018; built in WO-025, Mend River) |
| Studio set up: producer, nine agents, skills, board/tickets/attention, audio_check | the human's request |
| Standing rule: the producer approves technical toolkit proposals itself unless they directly contradict existing documentation (STUDIO.md "Growing the toolkit", producer skill) | the human |
| Approved (producer, standing rule): remote_godot.sh movie copy-back keeps the folder, retries, prints MOVIE-COPY: FAIL with stderr; test runner flags known_bug tests that return before their main assertion, plus an event-reason helper (rig.event_where). Built in Mend River WO-033 | WO-007 (gameplay-engineer, code-reviewer) |
| Approved (producer, standing rule): perf probe reports GPU and render-CPU time; remote_godot.sh shot documents that extra files written next to --capture come back. Built in Mend River WO-028 | WO-036 (tech-artist) |
| Producer standing rule "Token efficiency": do small work in the producer session, continue the original agent for follow-ups, scale gates to risk, cheaper models for reading jobs | the human |
| Approved (producer, standing rule): ART-CHECKLIST "Shaded and backlit" line | WO-035 (art-director) |
| ART-CHECKLIST: "small gameplay subjects readable under new light" | art-director proposal (Mend River WO-045) |
| Plain-English rule for every question to the human: STUDIO.md "Asking the human", all agents' "Needs the human" line, REVIEW-SITE.md rules, producer skill check | the human's request |
| remote_godot.sh / remote_blender.sh: ssh timeouts + keepalives + 25 s reachability probe ending UNVERIFIED | tech-artist proposal (Mend River WO-054) |
| ART-CHECKLIST: "plain-English text in images" | art-director proposal (Mend River WO-054) |
| code-reviewer and art-director agents run on Sonnet (model: sonnet); builders and QA stay on the session model | the human's request |
| ART-CHECKLIST: "visible from the game camera, not only close up" | art-director proposal (Mend River WO-046) |
| producer: code-reviewer runs on Opus for diffs touching the game's "Critical code" list, Sonnet otherwise | the human's request |
| godot_check: `test` imports first when an asset's imported copy is missing (new models after a merge) | Mend River WO-046 merge, 26 false test failures |
| tools/sync_engine_kit.sh: the control machine keeps the engine machine's kit clone current with a git bundle over scp (no network git on the engine machine); remote_godot.sh and remote_blender.sh run it before each job (KIT_SYNC=0 off) | Mend River WO-023 (PIPE-003) |
| ART-CHECKLIST: captions claim only what the image shows | art-director proposal (Mend River WO-061) |
| Token-efficiency rules: fresh agent past ~150k context; producer reads art-director verdicts not every image; small-fix re-checks on Sonnet; dispatch only with order+worktree; cost units; daily producer session with compaction on; producer on the control machine; agents: token habits (named sections only, no sleep loops, contact sheets, context limit), engineers check CLAUDE.md pitfalls; reports in their own files | producer |
| ART-CHECKLIST: options differ at sheet size; the brief's adjectives are visible | art-director proposal (Mend River WO-063) |
| The control machine is a second Blender machine: `remote_blender.sh` `RENDER_HOST=local|auto` (same output and verdict lines; real exit codes from Windows), `lanes.py` `vram_floor` + `check` + hang-up release, a per-machine `~/.lanes/config.json` (VRAM floor when another program shares the GPU, blender slots) | Mend River WO-064 (PIPE-016), systems-engineer |
