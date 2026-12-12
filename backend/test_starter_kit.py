"""Tests for the public starter-kit endpoints: /agent-guide.md and /kit.tar.gz."""
from __future__ import annotations

import hashlib
import io
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from test_multi_creator import make_client

KIT = Path(__file__).resolve().parent.parent / "kit"


def run_all_tests() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        client = make_client(tmp)

        # Owner exists (so the hub is not in open setup mode).
        r = client.post("/api/auth/setup", json={"username": "alice", "password": "correct horse battery staple"})
        assert r.status_code == 200, r.text
        client.cookies.clear()

        # 1. The agent guide is public, in both places, with the base URL filled in.
        for path in ("/agent-guide.md", "/api/agent-guide"):
            r = client.get(path)
            assert r.status_code == 200, (path, r.status_code, r.text[:200])
            assert "## Start here" in r.text and "{BASE_URL}" not in r.text
            assert "http://testserver/kit.tar.gz" in r.text
            assert "## 5. Studio Board Payload" in r.text and '"resolved_reviews"' in r.text
            assert "\\init.ps1" in r.text  # Windows paths survive the non-raw string

        # 2. Everything else still needs auth.
        for path in ("/api/projects", "/api/inbox?project=all", "/api/reviews", "/api/projects/x/board"):
            r = client.get(path)
            assert r.status_code == 401, (path, r.status_code)
        r = client.post("/api/projects/x/board", json={"board": {}})
        assert r.status_code == 401, r.status_code

        # 3. The kit tarball is public, in both places, and matches kit/.
        for path in ("/kit.tar.gz", "/api/kit.tar.gz"):
            r = client.get(path)
            assert r.status_code == 200, (path, r.status_code)
            assert r.headers["content-type"] == "application/gzip"
        with tarfile.open(fileobj=io.BytesIO(r.content), mode="r:gz") as tar:
            members = {m.name: m for m in tar.getmembers()}
            assert all(n.startswith("claude-gamedev-kit/") for n in members), "one top folder"
            assert not any("__pycache__" in n or n.endswith(".pyc") for n in members)
            assert members["claude-gamedev-kit/init.sh"].mode == 0o755
            assert members["claude-gamedev-kit/tools/install.sh"].mode == 0o755
            origin = tar.extractfile("claude-gamedev-kit/.kit-origin").read().decode()
            assert "source: http://testserver/kit.tar.gz" in origin
            files = dict(
                (line.split("  ", 1)[1], line.split("  ", 1)[0])
                for line in origin.split("files:\n", 1)[1].splitlines()
            )
            on_disk = [
                p for p in KIT.rglob("*")
                if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc" and p.name != ".kit-origin"
            ]
            assert len(files) == len(on_disk), (len(files), len(on_disk))
            for p in on_disk:
                rel = p.relative_to(KIT).as_posix()
                assert files[rel] == hashlib.sha256(p.read_bytes()).hexdigest(), rel
            dl = tmp / "dl"
            tar.extractall(dl, filter="data")

        # 4. The downloaded kit makes a user-owned copy, refuses to overwrite, and --diff is clean.
        dest = tmp / "home" / "claude-gamedev-kit"
        init = dl / "claude-gamedev-kit" / "init.sh"
        out = subprocess.run(["bash", str(init), str(dest)], capture_output=True, text=True)
        assert out.returncode == 0 and "KIT-INIT: PASS" in out.stdout, out.stdout + out.stderr
        assert "source: http://testserver/kit.tar.gz" in (dest / ".kit-origin").read_text()
        out = subprocess.run(["bash", str(init), str(dest)], capture_output=True, text=True)
        assert out.returncode == 1 and "KIT-INIT: FAIL" in out.stdout, out.stdout
        out = subprocess.run(["bash", str(init), "--diff", str(dest)], capture_output=True, text=True)
        assert out.returncode == 0 and "KIT-DIFF: PASS (0 upstream changes" in out.stdout, out.stdout

        # 5. A hub without kit/ says so instead of serving an empty tarball.
        app_mod = sys.modules["app"]
        saved = app_mod.KIT_DIR
        app_mod.KIT_DIR = tmp / "no-kit"
        try:
            r = client.get("/kit.tar.gz")
            assert r.status_code == 404, r.status_code
        finally:
            app_mod.KIT_DIR = saved
        shutil.rmtree(dl, ignore_errors=True)

    print("ALL STARTER-KIT TESTS PASSED!")


if __name__ == "__main__":
    run_all_tests()
