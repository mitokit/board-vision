"""The live recorder against a stand-in for the Pi clock (22 Dec).

A drawn video plays at real speed as the 'camera'; a small web server answers /api/state like
chess_clock.py does, raising the move counts just after each drawn move, and then once more with no move
made (which must stop the clocks through /api/pause). Run: python3 -m pytest -q tests/test_live.py
"""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import chess.pgn

from boardvision import live
from boardvision.games import SAMPLE_GAMES
from boardvision.synth import BORD, SIDE, default_places, render_games


def test_live_records_presses_and_flags(tmp_path):
    video = str(tmp_path / "v.mp4")
    game = SAMPLE_GAMES[0][:8]
    truth = render_games(video, [game], fps=10)
    fps = truth["fps"]
    # two more seconds of the final position, so there is time for the extra press
    import cv2
    cap = cv2.VideoCapture(video)
    frames = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        frames.append(f)
    vw = cv2.VideoWriter(video, cv2.VideoWriter_fourcc(*"mp4v"), fps, (frames[0].shape[1], frames[0].shape[0]))
    for f in frames + [frames[-1]] * (2 * fps):
        vw.write(f)
    vw.release()
    press_at = [(f + 3) / fps for f in truth["done_at"]]          # 0.3 s after the hand leaves
    press_at.append(press_at[-1] + 0.8)                           # a press with no move made
    state = {"pauses": 0, "t0": None}

    class Clock(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj):
            body = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if state["t0"] is None:
                state["t0"] = time.monotonic()
            done = sum(time.monotonic() - state["t0"] >= p for p in press_at)
            mw, mb = (done + 1) // 2, done // 2
            self._json({"count": 1, "boards": [{"label": "Test board", "state": "running",
                        "active": "B" if done % 2 else "W", "white": f"4:{59 - mw:02d}", "black": f"4:{59 - mb:02d}",
                        "moves_w": mw, "moves_b": mb}]})

        def do_POST(self):
            if self.path == "/api/pause":
                state["pauses"] += 1
            self._json({"ok": True})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Clock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    corners = tmp_path / "corners.json"
    pl = default_places(1, (1280, 720))[0]
    inner = [list(map(float, pl.to_frame(pt))) for pt in ((BORD, BORD), (SIDE - BORD, BORD), (SIDE - BORD, SIDE - BORD), (BORD, SIDE - BORD))]
    corners.write_text(json.dumps([inner]))
    out = str(tmp_path / "session")
    live.main(["--clock", f"http://127.0.0.1:{srv.server_address[1]}", "--video", video, "--realtime", "--headless",
               "--corners", str(corners), "--out", out, "--boards", "1", "--photos", "1"])   # the single-photo path; tests/test_tournament_live.py covers the six-photo one
    srv.shutdown()

    pgn = chess.pgn.read_game(open(os.path.join(out, "board1-game1.pgn")))
    got = [n.san() for n in pgn.mainline()]
    assert got == game
    clocks = [n.clock() for n in pgn.mainline()]
    assert all(c is not None for c in clocks)            # every move carries the clock time
    log = [json.loads(l) for l in open(os.path.join(out, "presses.jsonl"))]
    assert len(log) == len(game) + 1
    assert "flags" in log[-1] and "move" not in log[-1]  # the empty press was flagged...
    assert state["pauses"] == 1                          # ...and the clocks were stopped
    assert len(os.listdir(os.path.join(out, "snaps"))) == len(game) + 1
