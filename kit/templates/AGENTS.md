# Agent Entrypoint

This repo uses `claude-gamedev-kit` and **Review Hub** (`http://your-hub:8085`). Any AI model or harness (Claude, Gemini/Antigravity, OpenCode, Codex) should start here:

## Start-of-Session Checklist
1. **Read project rules:** Read `CLAUDE.md`, `docs/README.md`, `docs/studio/ROADMAP.md`, and `docs/studio/BOARD.md` (and `git pull` first).
2. **Pull human feedback from Review Hub:**
   ```bash
   python <kit>/tools/send_review.py --game "<Game>" --collect
   ```
   (Or inspect `http://your-hub:8085/api/agent-guide` for direct HTTP endpoints if `<kit>` isn't installed locally.)
3. **Check live studio state:**
   ```bash
   python <kit>/tools/board.py
   python <kit>/tools/board.py --attention
   ```
4. **Spin up department subagents (Producer workflow — any AI harness):**
   - Only one Producer session should triage `docs/studio/inbox/`, update `BOARD.md`, and merge to `main` at a time.
   - As Producer, do not implement department work orders yourself: create one `git worktree` per work order (`git worktree add ../<repo>-wo### -b wo-###`) and spin up **2–3 department subagents in parallel** (never two editing the same folder in `CLAUDE.md`'s ownership map; no nesting).
   - **Role prompts:** check `.claude/agents/<role>.md` first (game override), else `<kit>/agents/<role>.md` (roles: `designer`, `gameplay-engineer`, `systems-engineer`, `artist`, `tech-artist`, `art-director`, `sound-designer`, `qa`, `code-reviewer`).
   - **How to spawn per harness:**
     - **Claude Code:** `Agent` tool (`subagent_type: "<role>"`, `run_in_background: true`).
     - **Gemini / Antigravity (`agy`):** `define_subagent` (`Name: "<role>"`, `Description` from frontmatter, `SystemPrompt` = role file body, `EnableWriteTools: true` — `false` for `code-reviewer`) → `invoke_subagent` (`TypeName: "<role>"`, `Role: "<Role> (WO-###)"`, `Prompt: ...`).
     - **OpenCode:** `task` tool (`subagent_type: "<role>"`, linked into `~/.config/opencode/agents/` by `<kit>/tools/install.sh`).
     - **Codex / other harnesses:** native subagent/worker tool with the role file body as instructions and the worktree path as working directory.
   - **Worker prompt:** `Work order: <worktree>/docs/studio/work-orders/WO-###-<slug>.md. Worktree: <worktree>. Follow your work-order protocol, run required verification gates, and append your report to the work order.`
5. **Send anything needing human judgement to Review Hub:**
   ```bash
   python <kit>/tools/send_review.py --game "<Game>" --dept <dept> --agent <agent> --work-order WO-### \
     --topic "<short title>" --note "<what changed and what to decide>" \
     --ask "<question> || <option> || *<proposed option>" \
     file1.png:"caption"
   ```
   Always share the printed `http://your-hub:8085/...` link with the human.
