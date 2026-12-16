"""Fill an empty Review Hub with sample data, for screenshots and manual testing.

Run against a throwaway instance only (it creates accounts):
    python scripts/seed_demo.py http://127.0.0.1:18097 <password>
Creates the owner "olive" and the friend "felix" (both with the given password),
a game with several reviews (images, questions, rounds), friend feedback, a redline,
replies with mentions, ideas and a Community Hub post. Prints the review ids.
Needs httpx and Pillow (both are in the Review Hub image once httpx is installed).
"""
from __future__ import annotations

import io
import json
import sys

import httpx
from PIL import Image, ImageDraw


def png(w: int, h: int, color: tuple[int, int, int], label: str) -> bytes:
    im = Image.new("RGB", (w, h), color)
    d = ImageDraw.Draw(im)
    for x in range(0, w, 40):
        d.line([(x, 0), (x, h)], fill=tuple(min(255, c + 25) for c in color))
    d.text((20, 20), label, fill=(255, 255, 255))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def main(base: str, password: str) -> None:
    with (
        httpx.Client(base_url=base, timeout=30) as owner,
        httpx.Client(base_url=base, timeout=30) as friend,
    ):
        r = owner.post("/api/auth/setup", json={"username": "olive", "display_name": "Olive Owner", "password": password})
        r.raise_for_status()
        key = r.json()["api_key"]
        with httpx.Client(base_url=base, timeout=60, headers={"X-API-Key": key}) as agent:
            def review(title: str, thread: str, rnd: str, n_images: int, questions: list, note: str) -> str:
                files = [
                    ("files", (f"shot{i + 1}.png", png(1280, 720, (40 + 30 * i, 90, 120 - 20 * i), f"{title} {i + 1}"), "image/png"))
                    for i in range(n_images)
                ]
                meta = {
                    "project": "Mend River",
                    "project_slug": "mend-river",
                    "dept": "art",
                    "agent": "artist",
                    "work_order": "WO-031",
                    "thread_key": thread,
                    "round_label": rnd,
                    "title": title,
                    "note": note,
                    "questions": questions,
                    "captions": {f"shot{i + 1}.png": f"View {i + 1} — a fairly long caption to see how it wraps on a phone" for i in range(n_images)},
                }
                rr = agent.post("/api/reviews", data={"metadata": json.dumps(meta)}, files=files)
                rr.raise_for_status()
                return rr.json()["review"]["id"]

            qs = [
                {"q": "Which bank silhouette reads better from the casting spot?", "options": ["Option A: low grass lip", "Option B: deep undercut", "Neither, try again"], "proposal": 0},
                {"q": "Is the water colour too green for early morning?", "options": ["Fine as it is", "Slightly less green", "Much bluer"], "proposal": 1},
            ]
            r1 = review("Bank feature blockout", "bank", "Round 1", 3, qs, "First pass at the undercut bank. Two silhouettes to choose from; the long note checks wrapping on narrow screens.")
            r2 = review("Bank feature blockout", "bank", "Round 2", 2, qs[:1], "Round 2 after feedback: lip lowered by about a hand's width.")
            r3 = review("Trout idle animation", "trout-idle", "Round 1", 1, [{"q": "Approve the idle loop?", "options": ["Yes", "Needs tweaks"], "proposal": 0}], "Short idle loop for the brown trout.")

            owner.post("/api/admin/users", json={"username": "felix", "display_name": "Felix Friend", "password": password}).raise_for_status()
            fid = next(u["id"] for u in owner.get("/api/admin/users").json()["users"] if u["username"] == "felix")
            owner.post(
                f"/api/admin/users/{fid}/grants",
                json={"scope_type": "project", "project_slug": "mend-river", "scope_value": "mend-river", "permission": "commenter"},
            ).raise_for_status()

            friend.post("/api/auth/login", json={"username": "felix", "password": password}).raise_for_status()
            fb = friend.post(f"/api/reviews/{r1}/feedback", json={"general_comment": "Option A reads better, but the lip still looks a bit high from the casting spot."})
            fb.raise_for_status()
            fb_id = fb.json()["feedback"]["id"]
            media_id = friend.get(f"/api/reviews/{r1}").json()["media"][0]["id"]
            rl = friend.post(
                f"/api/reviews/{r1}/redlines",
                json={
                    "media_id": media_id,
                    "kind": "image_redline",
                    "annotations": [
                        {
                            "tool": "circle",
                            "points": [{"x": 0.3, "y": 0.4}, {"x": 0.5, "y": 0.6}],
                            "color": "#e5534b",
                        }
                    ],
                    "overall_comment": "This rock blocks the view of the riffle.",
                },
            )
            rl.raise_for_status()
            owner.post("/api/replies", json={"target_type": "feedback", "target_id": str(fb_id), "body": "How much lower, @felix? A hand's width?"}).raise_for_status()
            friend.post("/api/replies", json={"target_type": "feedback", "target_id": str(fb_id), "body": "About that, yes. @olive the rock too."}).raise_for_status()
            agent.post("/api/replies", json={"target_type": "redline", "target_id": str(rl.json()["redline"]["id"]), "body": "Moved the rock left in Round 2."}).raise_for_status()

            t = friend.post(
                "/api/tickets",
                json={"project_slug": "mend-river", "title": "Jumping trout splash particles", "type": "idea", "area": "art", "details": "Would make the deep pool feel alive at dusk."},
            )
            t.raise_for_status()
            owner.post("/api/replies", json={"target_type": "ticket", "target_id": t.json()["ticket"]["id"], "body": "Love it. Which pool, @felix?"}).raise_for_status()
            owner.post(
                "/api/tickets",
                json={"project_slug": "mend-river", "title": "Line drift too fast in slow water", "type": "bug", "area": "engineering", "priority": "now", "details": "Drift speed ignores the flow field near the bank."},
            ).raise_for_status()

            friend.post(
                "/api/community/posts",
                data={"metadata": json.dumps({"title": "Felix's sketch of the mill", "game": "Felix's Game", "body": "Rough paint-over, thoughts welcome."})},
                files=[("files", ("mill.png", png(900, 600, (90, 70, 50), "mill"), "image/png"))],
            ).raise_for_status()

            print(json.dumps({"reviews": [r1, r2, r3], "feedback": fb_id}))


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("Usage: python scripts/seed_demo.py <base_url> <password>")
    main(sys.argv[1], sys.argv[2])
