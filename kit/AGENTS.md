# Agent Entrypoint (claude-gamedev-kit)

This file is the universal entrypoint for **any AI model or harness** (Claude Code, Gemini/Antigravity, OpenCode, Codex, or scripts) working with `claude-gamedev-kit`.

## Core Docs (read in order)
1. **`WORKFLOW.md`** — master guide for how games move from brief to release.
2. **`STUDIO.md`** — studio roles (producer + 9 department agents), gates, worktrees, and the art rule.
3. **`REVIEW-SITE.md`** — how to submit review requests to the human and collect feedback.
4. **`SETUP.md`** — machine roles (`ENGINE_HOST`, `REVIEW_HOST`, `REVIEW_HUB_URL`) and remote Godot/Blender runners.

## Review Hub (Human ↔ Agent Interface)
- Live server: **`http://your-hub:8085`** (LAN or VPN; configured via `REVIEW_HUB_URL` in `~/.config/claude-gamedev-kit/hosts.env`).
- Full self-describing HTTP API & workflow cheat sheet for any agent:
  ```bash
  curl -s http://your-hub:8085/api/agent-guide
  ```
- Inside any game repo:
  ```bash
  python tools/send_review.py --game "<Game>" --collect   # pull human answers, redlines, decisions, tickets
  python tools/send_review.py --game "<Game>" --watch     # stream live Review Hub events (SSE)
  python tools/send_review.py --game "<Game>" --board     # publish studio board & roadmap
  python tools/board.py --attention                       # list everything waiting on the human
  ```

## Skills & Agent Definitions
- Role instructions live in `agents/*.md` (`designer`, `gameplay-engineer`, `systems-engineer`, `artist`, `tech-artist`, `art-director`, `sound-designer`, `qa`, `code-reviewer`). A game repo may override any role in `.claude/agents/<role>.md`; the game's override wins.
- Procedures live in `skills/<name>/SKILL.md` (especially `skills/producer/SKILL.md` for session orchestration and `skills/pow-wow/SKILL.md` for live discussions).
- Run `bash tools/install.sh` (or `tools/install.ps1` on Windows) after `git pull` to link skills and agents into `~/.claude`, `~/.gemini/config`, `~/.config/opencode`, and `~/.agents`.

## Spawning Department Subagents (Any AI Harness)
When acting as **Producer**, do not implement department work orders yourself — spin up **2–3 department subagents in parallel**, each in its own isolated `git worktree` (`git worktree add ../<game>-wo### -b wo-###`), never two touching the same ownership folder, and never nested (subagents report back to the Producer):

1. **Resolve the role prompt:** check `<game>/.claude/agents/<role>.md` first; fall back to `<kit>/agents/<role>.md` (or `~/.agents/agents/<role>.md`).
2. **Dispatch using your harness's subagent tool:**
   - **Claude Code:** `Agent` tool with `subagent_type: "<role>"`, `run_in_background: true`.
   - **Gemini / Antigravity (`agy`):** call `define_subagent` once per needed role (`Name: "<role>"`, `Description` from frontmatter, `SystemPrompt` = full role file body, `EnableWriteTools: true` — or `false` for read-only `code-reviewer`), then `invoke_subagent` (`TypeName: "<role>"`, `Role: "<Role> (WO-###)"`, `Prompt: ...`). Multiple `invoke_subagent` calls run concurrently in the background.
   - **OpenCode:** `task` tool with `subagent_type: "<role>"` (reads `~/.config/opencode/agents/<role>.md`).
   - **Codex / other harnesses:** use the harness's native worker/subagent tool, passing the role file contents as its system/role instructions and the worktree path as its working directory.
3. **Standard worker prompt:**
   `Work order: <worktree>/docs/studio/work-orders/WO-###-<slug>.md. Worktree: <worktree>. Follow your work-order protocol, run required verification gates, and append your report to the work order.`

## Multi-Model Coordination
- **Only one Producer at a time** per game repo (merging to `main`, triaging `docs/studio/inbox/`, updating `BOARD.md`).
- **Workers use isolated worktrees** (`git worktree add ../<game>-wo### -b wo-###`), append their report + verification evidence to their `WO-###` file, and tag Review Hub submissions with `--agent <role-or-model>` and `--work-order WO-###`.
