"""Tests for team roles (contributor/lead/co_owner + dept scope), atomic checkouts, claim-aware inbox, next-wo, and /mcp."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from test_community import png_bytes
from test_multi_creator import make_client

PW = "amber-otter-lantern-42"


def login(app, username: str) -> TestClient:
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"username": username, "password": PW})
    assert r.status_code == 200, r.text
    return c


def mcp_call(client: TestClient, method: str, params: dict | None = None, req_id: int = 1):
    return client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}},
    )


def run_all_tests() -> None:
    with tempfile.TemporaryDirectory() as td:
        owner = make_client(Path(td))
        app = sys.modules["app"].app
        db = sys.modules["db"]

        # 1. Setup owner + create project + create team members (all without can_create_projects)
        r = owner.post("/api/auth/setup", json={"username": "raid", "display_name": "Raid", "password": PW})
        assert r.status_code == 200, r.text
        owner_key = r.json()["api_key"]
        owner_agent = TestClient(app, headers={"X-API-Key": owner_key})

        r = owner.post("/api/projects", json={"slug": "mend-river", "name": "Mend River"})
        assert r.status_code == 200, r.text

        users: dict[str, int] = {}
        for uname, dname in (
            ("alice", "Alice"),
            ("bob", "Bob"),
            ("carol", "Carol"),
            ("dave", "Dave"),
            ("eve", "Eve"),
        ):
            r = owner.post("/api/admin/users", json={"username": uname, "display_name": dname, "password": PW})
            assert r.status_code == 200, r.text
            users[uname] = r.json()["user"]["id"]

        # Validate co_owner cannot be granted at dept scope
        r = owner.post(
            f"/api/admin/users/{users['carol']}/grants",
            json={"scope_type": "dept", "project_slug": "mend-river", "scope_value": "art", "permission": "co_owner"},
        )
        assert r.status_code == 400, r.text

        # Grant roles:
        # - alice: contributor on dept:art
        # - bob: lead on dept:art + contributor on project
        # - carol: co_owner on project
        # - dave: contributor on project
        # - eve: viewer on project
        grants = [
            ("alice", "dept", "art", "contributor"),
            ("bob", "project", "mend-river", "contributor"),
            ("bob", "dept", "art", "lead"),
            ("carol", "project", "mend-river", "co_owner"),
            ("dave", "project", "mend-river", "contributor"),
            ("eve", "project", "mend-river", "viewer"),
        ]
        for uname, st, sv, perm in grants:
            r = owner.post(
                f"/api/admin/users/{users[uname]}/grants",
                json={"scope_type": st, "project_slug": "mend-river", "scope_value": sv, "permission": perm},
            )
            assert r.status_code == 200, (uname, r.text)

        alice = login(app, "alice")
        bob = login(app, "bob")
        carol = login(app, "carol")
        dave = login(app, "dave")
        eve = login(app, "eve")

        # 2. Contributor without can_create_projects CAN create an Agent API key scoped to their shared game; viewer cannot
        assert eve.post("/api/admin/api-keys", json={"name": "Eve Key"}).status_code == 403
        r = alice.post("/api/admin/api-keys", json={"name": "Alice Art Agent", "project_slug": "mend-river"})
        assert r.status_code == 200, r.text
        alice_agent = TestClient(app, headers={"X-API-Key": r.json()["key"]})

        r = dave.post("/api/admin/api-keys", json={"name": "Dave Agent", "project_slug": "mend-river"})
        assert r.status_code == 200, r.text
        dave_agent = TestClient(app, headers={"X-API-Key": r.json()["key"]})

        r = bob.post("/api/admin/api-keys", json={"name": "Bob Lead Agent", "project_slug": "mend-river"})
        assert r.status_code == 200, r.text
        bob_agent = TestClient(app, headers={"X-API-Key": r.json()["key"]})

        # 3. Dept-scoped contributor agent can upload to art, NOT engineering
        r = alice_agent.post(
            "/api/reviews",
            data={"metadata": json.dumps({"project": "Mend River", "project_slug": "mend-river", "title": "Eng test", "dept": "engineering"})},
        )
        assert r.status_code == 403, r.text

        # Server-minted WO numbers are sequential and atomic
        r1 = alice_agent.post("/api/projects/mend-river/next-wo")
        r2 = dave_agent.post("/api/projects/mend-river/next-wo")
        assert r1.status_code == 200 and r2.status_code == 200
        assert r1.json()["work_order"] == "WO-001"
        assert r2.json()["work_order"] == "WO-002"

        # Alice uploads WO-001 to art with branch + pr_url
        r = alice_agent.post(
            "/api/reviews",
            data={
                "metadata": json.dumps({
                    "project": "Mend River",
                    "project_slug": "mend-river",
                    "title": "Trout Blockout R1",
                    "dept": "art",
                    "work_order": "WO-001",
                    "thread_key": "WO-001",
                    "branch": "wo-001",
                    "pr_url": "https://github.com/example/game/pull/11",
                })
            },
            files=[("files", ("trout.png", png_bytes((80, 45)), "image/png"))],
        )
        assert r.status_code == 200, r.text
        art_rev_id = r.json()["review"]["id"]
        assert r.json()["review"]["branch"] == "wo-001"
        assert r.json()["review"]["pr_url"] == "https://github.com/example/game/pull/11"
        assert r.json()["review"]["created_by_user_id"] == users["alice"]

        # Dave uploads WO-002 to engineering
        r = dave_agent.post(
            "/api/reviews",
            data={
                "metadata": json.dumps({
                    "project": "Mend River",
                    "project_slug": "mend-river",
                    "title": "Cast Physics R1",
                    "dept": "engineering",
                    "work_order": "WO-002",
                    "thread_key": "WO-002",
                    "branch": "wo-002",
                })
            },
        )
        assert r.status_code == 200, r.text
        eng_rev_id = r.json()["review"]["id"]

        # 4. Lead vs Contributor decision authority
        # Alice (contributor) submitting feedback is advisory (does NOT change status)
        r = alice.post(f"/api/reviews/{art_rev_id}/feedback", json={"decision": "approved", "general_comment": "Looks fine to me"})
        assert r.status_code == 200 and r.json()["feedback"]["advisory"] is True
        assert r.json()["review_status"] == "needs_review"

        # Bob (lead on art, contributor on eng) submits official changes_requested on art -> changes status!
        r = bob.post(f"/api/reviews/{art_rev_id}/feedback", json={"decision": "changes_requested", "general_comment": "Fix tail fin"})
        assert r.status_code == 200 and r.json()["feedback"]["advisory"] is False
        assert r.json()["review_status"] == "changes_requested"

        # Bob on engineering (only contributor there) is advisory!
        r = bob.post(f"/api/reviews/{eng_rev_id}/feedback", json={"decision": "approved", "general_comment": "Nice"})
        assert r.status_code == 200 and r.json()["feedback"]["advisory"] is True
        assert r.json()["review_status"] == "needs_review"

        # Carol (co_owner) CAN manage grants & approve engineering, CANNOT delete project!
        r = carol.post(f"/api/reviews/{eng_rev_id}/feedback", json={"decision": "changes_requested", "general_comment": "Tighten drag"})
        assert r.status_code == 200 and r.json()["feedback"]["advisory"] is False
        assert r.json()["review_status"] == "changes_requested"
        assert carol.delete("/api/projects/mend-river").status_code == 403
        r = carol.post(
            f"/api/admin/users/{users['eve']}/grants",
            json={"scope_type": "project", "project_slug": "mend-river", "scope_value": "mend-river", "permission": "commenter"},
        )
        assert r.status_code == 200, r.text

        # 5. Atomic checkouts, review<->WO linking, path-overlap warnings, round upload -> in_review
        r = alice_agent.post(
            "/api/claims",
            json={
                "project_slug": "mend-river",
                "target_type": "review",
                "target_id": art_rev_id,
                "branch": "wo-001",
                "paths": ["assets/models/trout/", "scenes/river.tscn"],
                "note": "Fixing tail fin",
            },
        )
        assert r.status_code == 200, r.text
        alice_claim_id = r.json()["claim"]["id"]
        assert r.json()["claim"]["work_order"] == "WO-001"
        assert r.json()["path_warnings"] == []

        # Dave tries to check out WO-001 directly -> 409 Conflict!
        r = dave_agent.post(
            "/api/claims",
            json={"project_slug": "mend-river", "target_type": "wo", "target_id": "WO-001"},
        )
        assert r.status_code == 409, r.text

        # Dave checks out WO-002 with overlapping path scenes/ -> succeeds with non-blocking path_warning!
        r = dave_agent.post(
            "/api/claims",
            json={
                "project_slug": "mend-river",
                "target_type": "review",
                "target_id": eng_rev_id,
                "branch": "wo-002",
                "paths": ["scenes/"],
            },
        )
        assert r.status_code == 200, r.text
        dave_claim_id = r.json()["claim"]["id"]
        assert len(r.json()["path_warnings"]) == 1
        assert "scenes/" in r.json()["path_warnings"][0]["overlapping_paths"][0]

        # 6. Claim-aware inbox: Alice only sees WO-001 feedback, Dave only sees WO-002 feedback!
        r_a = alice_agent.get("/api/inbox?project=mend-river")
        r_d = dave_agent.get("/api/inbox?project=mend-river")
        assert r_a.status_code == 200 and r_d.status_code == 200
        a_fb_revs = {f["review_id"] for f in r_a.json()["feedback"]}
        d_fb_revs = {f["review_id"] for f in r_d.json()["feedback"]}
        assert art_rev_id in a_fb_revs and eng_rev_id not in a_fb_revs
        assert eng_rev_id in d_fb_revs and art_rev_id not in d_fb_revs

        # Dave cannot ack Alice's feedback item!
        alice_fb_id = r_a.json()["feedback"][0]["id"]
        r = dave_agent.post("/api/inbox/ack", json={"feedback_ids": [alice_fb_id], "collected_by": "dave"})
        assert r.status_code == 200
        # Still uncollected in Alice's inbox!
        assert any(f["id"] == alice_fb_id for f in alice_agent.get("/api/inbox?project=mend-river").json()["feedback"])

        # Shared ticket pool: Owner files a ticket; neither Alice nor Dave gets it in `tickets`, both see it in `unclaimed_tickets`
        r = owner.post(
            "/api/tickets",
            json={"project_slug": "mend-river", "title": "Water ripple jitter", "area": "art", "priority": "soon"},
        )
        assert r.status_code == 200, r.text
        tk_id = r.json()["ticket"]["id"]
        a_in = alice_agent.get("/api/inbox?project=mend-river").json()
        assert tk_id not in [t["id"] for t in a_in["tickets"]]
        assert tk_id in [t["id"] for t in a_in["unclaimed_tickets"]]

        # Alice claims the ticket -> moves into Alice's `tickets`, gone from Dave's `unclaimed_tickets`
        r = alice_agent.post(
            "/api/claims",
            json={"project_slug": "mend-river", "target_type": "ticket", "target_id": tk_id},
        )
        assert r.status_code == 200, r.text
        tk_claim_id = r.json()["claim"]["id"]
        assert tk_id in [t["id"] for t in alice_agent.get("/api/inbox?project=mend-river").json()["tickets"]]
        assert tk_id not in [t["id"] for t in dave_agent.get("/api/inbox?project=mend-river").json()["unclaimed_tickets"]]

        # 7. Uploading Round 2 on WO-001 flips Alice's claim to in_review & attaches PR link
        r = alice_agent.post(
            "/api/reviews",
            data={
                "metadata": json.dumps({
                    "project": "Mend River",
                    "project_slug": "mend-river",
                    "title": "Trout Blockout R2",
                    "dept": "art",
                    "work_order": "WO-001",
                    "thread_key": "WO-001",
                    "round_label": "Round 2",
                    "branch": "wo-001",
                    "pr_url": "https://github.com/example/game/pull/12",
                })
            },
        )
        assert r.status_code == 200, r.text
        assert r.json()["claim"]["state"] == "in_review"
        assert r.json()["claim"]["pr_url"] == "https://github.com/example/game/pull/12"

        # 8. Lease expiry: active claim past expires_at expires; in_review claim does NOT expire!
        with db.get_conn() as conn:
            conn.execute("UPDATE claims SET expires_at = '2020-01-01T00:00:00Z' WHERE id IN (?, ?)", (dave_claim_id, alice_claim_id))
        cl_list = owner_agent.get("/api/claims?project=mend-river&state=active").json()["claims"]
        active_ids = {c["id"] for c in cl_list}
        assert alice_claim_id in active_ids  # in_review survives expiry
        assert dave_claim_id not in active_ids  # active expired cleanly

        # Lead (bob) can force-release Alice's art ticket claim
        assert bob.post(f"/api/claims/{tk_claim_id}/release").status_code == 200

        # 9. Built-in /mcp Streamable HTTP JSON-RPC endpoint
        anon = TestClient(app)
        assert mcp_call(anon, "initialize").status_code == 401
        r = mcp_call(dave_agent, "initialize")
        assert r.status_code == 200 and r.json()["result"]["serverInfo"]["name"] == "review-studio"
        r = mcp_call(dave_agent, "tools/list")
        tool_names = {t["name"] for t in r.json()["result"]["tools"]}
        assert {"list_claims", "claim_work", "next_work_order", "get_inbox", "ack_inbox", "release_claim"} <= tool_names

        r = mcp_call(dave_agent, "tools/call", {"name": "next_work_order", "arguments": {"project_slug": "mend-river"}})
        assert r.status_code == 200 and r.json()["result"]["isError"] is False
        assert r.json()["result"]["structuredContent"]["work_order"] == "WO-003"

        r = mcp_call(
            dave_agent,
            "tools/call",
            {
                "name": "claim_work",
                "arguments": {
                    "project_slug": "mend-river",
                    "target_type": "wo",
                    "target_id": "WO-003",
                    "branch": "wo-003",
                    "paths": ["scripts/cast/"],
                },
            },
        )
        assert r.status_code == 200 and r.json()["result"]["isError"] is False
        mcp_claim_id = r.json()["result"]["structuredContent"]["claim"]["id"]
        r = mcp_call(dave_agent, "tools/call", {"name": "complete_claim", "arguments": {"claim_id": mcp_claim_id}})
        assert r.status_code == 200 and r.json()["result"]["structuredContent"]["claim"]["state"] == "completed"

        # 10. Board sync advances next_wo_number past higher repo WOs
        r = carol.post(
            "/api/projects/mend-river/board",
            json={
                "name": "Mend River",
                "board": {
                    "milestone": "M1",
                    "depts": {
                        "art": {"orders": [{"id": "WO-130", "title": "Fight tuning", "status": "ready"}]}
                    },
                },
            },
        )
        assert r.status_code == 200, r.text
        r = owner_agent.post("/api/projects/mend-river/next-wo")
        assert r.status_code == 200 and r.json()["work_order"] == "WO-131"

        # Verify bob_agent (art lead) can also call /mcp list_claims
        r = mcp_call(bob_agent, "tools/call", {"name": "list_claims", "arguments": {"project": "mend-river"}})
        assert r.status_code == 200 and r.json()["result"]["isError"] is False

        # 11. Single user running two different harnesses (two API keys) simultaneously
        k1 = owner.post("/api/admin/api-keys", json={"name": "Claude Code", "project_slug": "mend-river"}).json()["key"]
        k2 = owner.post("/api/admin/api-keys", json={"name": "Antigravity", "project_slug": "mend-river"}).json()["key"]
        claude_harness = TestClient(app, headers={"X-API-Key": k1})
        agy_harness = TestClient(app, headers={"X-API-Key": k2})

        r_c = claude_harness.post(
            "/api/reviews",
            data={"metadata": json.dumps({"project": "Mend River", "project_slug": "mend-river", "title": "Claude Task", "dept": "engineering", "work_order": "WO-132"})},
        )
        r_a = agy_harness.post(
            "/api/reviews",
            data={"metadata": json.dumps({"project": "Mend River", "project_slug": "mend-river", "title": "Agy Task", "dept": "art", "work_order": "WO-133"})},
        )
        assert r_c.status_code == 200 and r_a.status_code == 200
        claude_rev = r_c.json()["review"]["id"]
        agy_rev = r_a.json()["review"]["id"]

        # Same user's second harness gets 409 if first harness already checked out WO-132
        assert claude_harness.post("/api/claims", json={"project_slug": "mend-river", "target_type": "review", "target_id": claude_rev}).status_code == 200
        assert agy_harness.post("/api/claims", json={"project_slug": "mend-river", "target_type": "wo", "target_id": "WO-132"}).status_code == 409
        assert agy_harness.post("/api/claims", json={"project_slug": "mend-river", "target_type": "review", "target_id": agy_rev}).status_code == 200

        # Owner gives feedback on both; mine=1 isolates each harness to its own API key's checkouts!
        owner.post(f"/api/reviews/{claude_rev}/feedback", json={"decision": "changes_requested", "general_comment": "For Claude"})
        owner.post(f"/api/reviews/{agy_rev}/feedback", json={"decision": "changes_requested", "general_comment": "For Agy"})
        c_inbox = claude_harness.get("/api/inbox?project=mend-river&mine=1").json()["feedback"]
        a_inbox = agy_harness.get("/api/inbox?project=mend-river&mine=1").json()["feedback"]
        c_ids = {f["review_id"] for f in c_inbox}
        a_ids = {f["review_id"] for f in a_inbox}
        assert claude_rev in c_ids and agy_rev not in c_ids
        assert agy_rev in a_ids and claude_rev not in a_ids

    print("PASS test_team_collaboration")


if __name__ == "__main__":
    run_all_tests()
