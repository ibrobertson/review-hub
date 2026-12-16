"""Phone-sized screenshots of Review Hub pages, plus a check for anything wider than the screen.

Drives a local Google Chrome (headless) over the DevTools protocol, using only the
Python standard library. Signs in by setting the session cookie, so give it a cookie
for a throwaway instance, never a real one.

    python scripts/mobile_shots.py --base http://localhost:18097 --cookie <rh_session> \
        --out /tmp/shots --widths 375,414 --pages pages.json

pages.json is a list of {"name": "...", "path": "/?view=tickets", "actions": ["js to run", ...]}.
Each action is JavaScript run in the page, with a short wait after it (to open menus, etc.).
Writes <out>/<name>-<width>.png and prints, per shot, whether the page scrolls sideways
and the widest elements that stick out.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

OVERFLOW_JS = r"""
(() => {
  const vw = document.documentElement.clientWidth;
  const out = [];
  for (const el of document.querySelectorAll('body *')) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none') continue;
    if (r.right > vw + 1 || r.left < -1) {
      // skip things inside a horizontally scrolling box or a hidden off-canvas drawer
      let p = el.parentElement, clipped = false;
      while (p) {
        const ps = getComputedStyle(p);
        if (['auto', 'scroll', 'hidden', 'clip'].includes(ps.overflowX)) { clipped = true; break; }
        if (ps.transform !== 'none' && p.getBoundingClientRect().right <= 0) { clipped = true; break; }
        p = p.parentElement;
      }
      if (clipped) continue;
      const cls = (el.className && el.className.baseVal === undefined ? el.className : '') || '';
      out.push({tag: el.tagName.toLowerCase(), cls: String(cls).slice(0, 60), left: Math.round(r.left), right: Math.round(r.right),
                text: (el.innerText || '').trim().slice(0, 50)});
    }
  }
  out.sort((a, b) => b.right - a.right);
  return JSON.stringify({vw, scrollWidth: document.documentElement.scrollWidth, items: out.slice(0, 8)});
})()
"""


class WS:
    """Just enough of a WebSocket client for the DevTools protocol."""

    def __init__(self, url: str):
        assert url.startswith("ws://")
        hostport, path = url[5:].split("/", 1)
        host, port = hostport.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=30)
        self.sock.settimeout(30)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("WebSocket handshake closed by peer")
            resp += chunk
        if b" 101 " not in resp.split(b"\r\n")[0]:
            raise RuntimeError(resp[:200])
        self.buf = resp.split(b"\r\n\r\n", 1)[1]
        self.next_id = 0

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass

    def _recv_exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise ConnectionError("closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send_frame(self, opcode: int, data: bytes) -> None:
        mask = os.urandom(4)
        n = len(data)
        head = bytes([0x80 | (opcode & 0x0F)])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def send(self, obj: dict) -> None:
        self._send_frame(0x1, json.dumps(obj).encode())

    def recv(self) -> dict:
        payload = b""
        while True:
            b1, b2 = self._recv_exact(2)
            opcode = b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._recv_exact(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._recv_exact(8))[0]
            frame_data = self._recv_exact(n)
            if opcode == 0x9:  # Ping -> reply Pong
                self._send_frame(0xA, frame_data)
                continue
            if opcode == 0xA:  # Pong
                continue
            if opcode == 0x8:  # Close
                raise ConnectionError("WebSocket closed by server")
            payload += frame_data
            if b1 & 0x80:
                return json.loads(payload)

    def call(self, method: str, **params) -> dict:
        self.next_id += 1
        my = self.next_id
        self.send({"id": my, "method": method, "params": params})
        while True:
            msg = self.recv()
            if msg.get("id") == my:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--cookie", required=True, help="rh_session value for a throwaway instance")
    ap.add_argument("--out", required=True)
    ap.add_argument("--widths", default="375,414")
    ap.add_argument("--height", type=int, default=780)
    ap.add_argument("--pages", required=True)
    ap.add_argument("--wait", type=float, default=2.5)
    args = ap.parse_args()

    base = args.base.rstrip("/")
    chrome_bin = (
        shutil.which("google-chrome")
        or shutil.which("chromium")
        or shutil.which("chromium-browser")
    )
    if not chrome_bin:
        raise RuntimeError("Could not find google-chrome or chromium in PATH")

    pages = json.loads(Path(args.pages).read_text())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    port = 9300 + os.getpid() % 500
    profile = tempfile.mkdtemp(prefix="rh-shots-")
    chrome = subprocess.Popen(
        [
            chrome_bin,
            "--headless=new",
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--hide-scrollbars",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    ws: WS | None = None
    try:
        page = None
        for _ in range(50):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2) as resp:
                    tabs = json.load(resp)
                page = next((t for t in tabs if t.get("type") == "page"), None)
                if page:
                    break
            except Exception:
                time.sleep(0.2)
        if not page:
            raise RuntimeError(f"Chrome DevTools page target did not become ready on port {port}")
        ws = WS(page["webSocketDebuggerUrl"])
        ws.call("Page.enable")
        ws.call("Network.enable")
        ws.call("Network.setCookie", name="rh_session", value=args.cookie, url=base, path="/")
        ws.call(
            "Network.setUserAgentOverride",
            userAgent="Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1",
        )
        ws.call("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)
        report = []
        for w in [int(x) for x in args.widths.split(",")]:
            for p in pages:
                ws.call("Emulation.setDeviceMetricsOverride", width=w, height=args.height, deviceScaleFactor=2, mobile=True)
                path = p["path"] if str(p["path"]).startswith("/") else f"/{p['path']}"
                ws.call("Page.navigate", url=base + path)
                time.sleep(args.wait)
                for act in p.get("actions", []):
                    ws.call("Runtime.evaluate", expression=act, awaitPromise=True)
                    time.sleep(1.0)
                res = ws.call("Runtime.evaluate", expression=OVERFLOW_JS, returnByValue=True)
                ov = json.loads(res["result"]["value"])
                shot = ws.call("Page.captureScreenshot", format="png", captureBeyondViewport=p.get("full", True))
                fn = out / f"{p['name']}-{w}.png"
                fn.write_bytes(base64.b64decode(shot["data"]))
                wide = ov["scrollWidth"] > ov["vw"]
                report.append({"shot": fn.name, "scrolls_sideways": wide, "scrollWidth": ov["scrollWidth"], "vw": ov["vw"], "sticking_out": ov["items"]})
                print(f"{fn.name}: {'SCROLLS SIDEWAYS ' + str(ov['scrollWidth']) + 'px' if wide else 'fits'}"
                      + (f"; {len(ov['items'])} element(s) stick out, widest: {ov['items'][0]}" if ov["items"] else ""))
        (out / "report.json").write_text(json.dumps(report, indent=1))
    finally:
        if ws is not None:
            ws.close()
        chrome.terminate()
        try:
            chrome.wait(5)
        except subprocess.TimeoutExpired:
            chrome.kill()
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    main()
