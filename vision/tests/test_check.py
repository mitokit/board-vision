"""The configuration test against a stand-in clock that 'presses' its own buttons (23 Dec).
Run: python3 -m pytest -q tests/test_check.py"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from boardvision import check


def test_check_against_stand_in_clock(tmp_path):
    st = {"t0": None, "paused": False, "pauses": 0}

    def board():
        t = time.monotonic() - st["t0"]
        if t < 0.5:
            return {"label": "Red", "state": "idle", "active": "W", "moves_w": 0, "moves_b": 0, "white": "5:00", "black": "5:00"}
        if t > 6:                                   # someone holds both buttons: reset
            return {"label": "Red", "state": "idle", "active": "W", "moves_w": 0, "moves_b": 0, "white": "5:00", "black": "5:00"}
        mw, mb = int(t >= 1.0), int(t >= 1.5)       # Black starts, then White presses, then Black
        return {"label": "Red", "state": "paused" if st["paused"] else "running", "active": "W" if mw == mb else "B",
                "moves_w": mw, "moves_b": mb, "white": "4:58", "black": "4:59"}

    class Clock(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj):
            body = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if st["t0"] is None:
                st["t0"] = time.monotonic() + 1.5   # the test's own checks take a moment first
            if time.monotonic() < st["t0"]:
                return self._json({"count": 1, "boards": [{"label": "Red", "state": "idle", "active": "W", "moves_w": 0, "moves_b": 0}]})
            self._json({"count": 1, "boards": [board()]})

        def do_POST(self):
            st["paused"] = not st["paused"]
            st["pauses"] += 1
            self._json({"ok": True})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Clock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    code = check.main(["--clock", f"http://127.0.0.1:{srv.server_address[1]}", "--boards", "1", "--skip-camera",
                       "--yes", "--wait", "10", "--out", str(tmp_path)])
    srv.shutdown()
    report = next(tmp_path.glob("check-*.txt")).read_text()
    assert "White button: seen" in report and "Black button: seen" in report
    assert "paused and restarted all clocks from the Mac" in report
    assert st["pauses"] == 2
    assert code == 0, report
