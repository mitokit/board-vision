"""A press while the hand is still over the board (30 Dec real test: a reach across Dark Star and its shadow).

Each press here comes 0.4 s BEFORE the drawn hand has left the board. With retries off the recorder flags;
with the default retries it looks again until the hand has gone and reads the move.
"""
import os
import sys, json, threading, time, http.server
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest

GAME = ["e4", "e5", "Nf3", "Nc6"]


def run(tmp_path, retries):
    from boardvision import synth, live
    info = synth.render_games(str(tmp_path / "game.mp4"), [GAME], fps=10)
    p = synth.default_places(1, (1280, 720))[0]
    B, S = synth.BORD, synth.SIDE
    corners = [[list(map(float, p.to_frame(pt))) for pt in [(B, B), (S - B, B), (S - B, S - B), (B, S - B)]]]
    (tmp_path / "corners.json").write_text(json.dumps(corners))
    t0 = [time.monotonic()]
    press_at = [d / 10 - 0.4 for d in info["done_at"]]
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            done = sum(1 for x in press_at if x <= time.monotonic() - t0[0])
            st = {"count": 1, "boards": [{"name": "Dark Star", "state": "running", "active": "W" if done % 2 == 0 else "B",
                  "moves_w": (done + 1) // 2, "moves_b": done // 2, "white": "9:00", "black": "9:00"}]}
            self.send_response(200); self.end_headers(); self.wfile.write(json.dumps(st).encode())
        def do_POST(self):
            self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    out = tmp_path / f"out{retries}"
    t0[0] = time.monotonic()
    live.main(["--video", str(tmp_path / "game.mp4"), "--realtime", "--headless", "--no-alarm", "--delay", "0",
               "--corners", str(tmp_path / "corners.json"), "--clock", f"http://127.0.0.1:{srv.server_port}",
               "--busy-retries", str(retries), "--photos", "1", "--out", str(out)])
    srv.shutdown()
    return [json.loads(l) for l in open(out / "presses.jsonl")]


def test_without_retries_the_hand_causes_flags(tmp_path):
    recs = run(tmp_path, 0)
    assert any("flags" in r for r in recs)


def test_with_retries_every_move_is_read(tmp_path):
    recs = run(tmp_path, 8)
    assert [r.get("move") for r in recs] == GAME
    assert not any("flags" in r for r in recs)
