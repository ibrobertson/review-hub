# Review Hub

Self-hosted multi-agent Creative & Engineering Review Hub running on Guenhyvar (`:8085`).

Any AI agent (Claude Code, Antigravity, OpenCode, or scripts) can upload review requests (images, video clips, audio, 3D models, markdown/code docs, and structured questions) over HTTP, and collect structured human feedback, vector+PNG redlines, video frame annotations, Pow Wows, and tickets—without `file://` limitations or `~/Downloads` dead-drops.

## Running on Guenhyvar

```bash
cd /srv/docker/review-hub
docker compose up -d --build
```

Data lives in `/srv/docker/review-hub/data/` (SQLite database + uploaded media + server-composited redline PNGs).

## Quick API Reference

| Method & Path | Purpose |
|---|---|
| `GET /api/health` | Health check & version |
| `GET /api/agent-guide` | Plain-Markdown entrypoint & API cheat sheet for any AI agent (also `/agent-guide.md`) |
| `GET /api/projects` | List projects and Needs-You counts |
| `POST /api/reviews` | Upload a review (multipart `metadata` JSON + `files` + `attachments`) |
| `GET /api/reviews/{id}` | Fetch full review detail, media, feedback history, redlines |
| `POST /api/reviews/{id}/feedback` | Submit answers, Pow Wow flags, general note, decision |
| `POST /api/reviews/{id}/redlines` | Save image/video-frame/3D-snapshot vector redline (server composites PNG with color/size/circle support) or video/audio timestamp comments |
| `PUT /api/reviews/{id}/redlines/{rid}` | Edit an existing redline and re-composite its PNG |
| `POST /api/projects/{slug}/board` | Publish studio board JSON (`board.py`), roadmap HTML, and attention items. Also reconciles: a review whose work order left `waiting on user` stops being Needs you / Pow Wow, and Pow Wows the board no longer lists are marked resolved once collected |
| `GET /api/inbox?project=<slug>` | Fetch all uncollected feedback (deduplicated per review), redlines, decisions, and tickets |
| `POST /api/inbox/ack` | Mark collected inbox items as picked up by an agent |
| `POST /api/tickets` | File a new ticket (supports pasted screenshot `attachment_data_url` and `media_filename`) |
| `PATCH /api/tickets/{id}` / `DELETE /api/tickets/{id}` | Edit ticket priority/status/details or delete a ticket |
| `GET /api/events` | Server-Sent Events stream for live UI/agent updates |
| `POST /api/auth/setup` / `login` / `logout` | First-run Owner setup (also creates initial Agent API key), cookie login & logout |
| `POST /api/auth/share-session` | Redeem a scoped Share Link token (`/?share=<token>`) into an `HttpOnly` guest cookie |
| `GET/POST/PATCH/DELETE /api/admin/users` | Owner-only Friend account management & per-project/thread/review grants |
| `GET/POST/DELETE /api/admin/shares` | Owner-only scoped Share Link management (`viewer` or advisory `commenter`) |
| `GET/POST/DELETE /api/admin/api-keys` | Owner-only Agent API key management (`X-API-Key` / `REVIEW_HUB_API_KEY`) |
| `POST /api/reviews/{id}/feedback/{fid}/forward` | Owner forwards a friend's advisory feedback into `/api/inbox` for AI agents (same for `/redlines/{rid}/forward`) |

## Legacy Migration

Import existing static `~/Review/<game>/` directories:

```bash
python3 migrate_legacy.py ~/Review/mend-river --hub http://guenhyvar:8085 --game "Mend River"
```
