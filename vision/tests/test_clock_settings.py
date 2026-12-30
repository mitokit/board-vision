"""The recorder takes its switches and recorder choice from the clock's web page (David, 30 Dec: "feature
switches and recording device selection" through the browser, and the clock must never depend on the Mac).

A stand-in clock serves a drawn game's presses plus the page's settings, and keeps the recorder's check-ins.
"""
import os
import sys, json, threading, time, http.server, socket
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

GAME = ["e4", "e5", "Nf3", "Nc6"]


def run(tmp_path, features, selection, early=0.4, extra=()):
    from boardvision import synth, live
    tmp_path.mkdir(parents=True, exist_ok=True)
    info = synth.render_games(str(tmp_path / "game.mp4"), [GAME], fps=10)
    p = synth.default_places(1, (1280, 720))[0]
    B, S = synth.BORD, synth.SIDE
    corners = [[list(map(float, p.to_frame(pt))) for pt in [(B, B), (S - B, B), (S - B, S - B), (B, S - B)]]]
    (tmp_path / "corners.json").write_text(json.dumps(corners))
    t0 = [time.monotonic()]
    press_at = [d / 10 - early for d in info["done_at"]]
    checkins = []
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            done = sum(1 for x in press_at if x <= time.monotonic() - t0[0])
            st = {"count": 1, "boards": [{"name": "Dark Star", "state": "running", "active": "W" if done % 2 == 0 else "B",
                  "moves_w": (done + 1) // 2, "moves_b": done // 2, "white": "9:00", "black": "9:00"}],
                  "features": features, "selection": selection, "voice_board": 1}
            self.send_response(200); self.end_headers(); self.wfile.write(json.dumps(st).encode())
        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n)
            if self.path == "/api/recorder":
                checkins.append(json.loads(body))
            self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    out = tmp_path / "out"
    t0[0] = time.monotonic()
    live.main(["--video", str(tmp_path / "game.mp4"), "--realtime", "--headless", "--delay", "0",
               "--corners", str(tmp_path / "corners.json"), "--clock", f"http://127.0.0.1:{srv.server_port}",
               "--out", str(out), "--photos", "1", *extra])
    srv.shutdown()
    recs = [json.loads(l) for l in open(out / "presses.jsonl")] if (out / "presses.jsonl").exists() else []
    return recs, checkins


ALL_ON = {"out_of_turn": True, "relook": True, "alarm": False, "voice": False, "clocks_screen": False}


def test_page_switch_turns_the_relook_off_and_on(tmp_path):
    recs, checkins = run(tmp_path / "a", dict(ALL_ON, relook=False), {"recorder": "auto", "camera": None})
    assert any("flags" in r for r in recs)               # look-again off: presses with the hand still there flag
    recs, _ = run(tmp_path / "b", ALL_ON, {"recorder": "auto", "camera": None})
    assert [r.get("move") for r in recs] == GAME         # look-again on: every move read
    me = socket.gethostname().split(".")[0]
    assert checkins and checkins[-1]["id"] == me and "recording 1 board" in checkins[-1]["status"]


def test_another_recorder_chosen_means_this_one_records_nothing(tmp_path):
    recs, checkins = run(tmp_path, ALL_ON, {"recorder": "none", "camera": None}, early=-0.5)
    assert not any(r.get("move") for r in recs)
    assert "paused" in checkins[-1]["status"]


def test_a_word_in_the_start_command_beats_the_page(tmp_path):
    recs, _ = run(tmp_path, dict(ALL_ON, relook=False), {"recorder": "auto", "camera": None},
                  extra=("--busy-retries", "8"))
    assert [r.get("move") for r in recs] == GAME
