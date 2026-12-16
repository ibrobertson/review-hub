"""Offline unit tests for team checkout CLI parsing in send_review.py and stdio MCP in review_hub_mcp.py."""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS_DIR))
import send_review  # noqa: E402


class TestTeamCliAndMcp(unittest.TestCase):
    def test_parse_claim_target(self) -> None:
        self.assertEqual(send_review._parse_claim_target("WO-130"), ("wo", "WO-130"))
        self.assertEqual(send_review._parse_claim_target("wo-042"), ("wo", "WO-042"))
        self.assertEqual(send_review._parse_claim_target("T-20261215-120000"), ("ticket", "T-20261215-120000"))
        self.assertEqual(send_review._parse_claim_target("ticket:T-123"), ("ticket", "T-123"))
        self.assertEqual(send_review._parse_claim_target("review:2026-12-15-trout"), ("review", "2026-12-15-trout"))
        self.assertEqual(send_review._parse_claim_target("2026-12-15-trout"), ("review", "2026-12-15-trout"))

    def test_team_flags_parse_without_files(self) -> None:
        a = send_review.parse_args(["--game", "Mend River", "--claims"])
        self.assertTrue(a.claims)
        a = send_review.parse_args(
            ["--game", "Mend River", "--claim", "WO-130", "--paths", "scenes/river.tscn", "scripts/fish/", "--branch", "wo-130"]
        )
        self.assertEqual(a.claim, "WO-130")
        self.assertEqual(a.paths, ["scenes/river.tscn", "scripts/fish/"])
        self.assertEqual(a.branch, "wo-130")
        a = send_review.parse_args(["--game", "Mend River", "--collect", "--mine"])
        self.assertTrue(a.collect and a.mine)
        a = send_review.parse_args(["--game", "Mend River", "--next-wo"])
        self.assertTrue(a.next_wo)

    def test_stdio_mcp_initialize_and_ping(self) -> None:
        mcp_script = TOOLS_DIR / "review_hub_mcp.py"
        msgs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
        ]) + "\n"
        proc = subprocess.run(
            [sys.executable, str(mcp_script)],
            input=msgs,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        lines = [json.loads(l) for l in proc.stdout.strip().splitlines() if l.strip()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["id"], 1)
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "review-studio-local")
        self.assertEqual(lines[1], {"jsonrpc": "2.0", "id": 2, "result": {}})


if __name__ == "__main__":
    unittest.main()
