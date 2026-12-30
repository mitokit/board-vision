"""The voice check: phrases for moves, judging calls, and a whole recorder run with a stand-in microphone.

The real microphone and speech model can't run here (no microphone, and the model download is blocked),
so the recorder test swaps in a stand-in listener that 'hears' scripted calls. What it proves: each press
is judged against the camera's reading, lives go down only on a confident wrong reading, and the calls
are logged as words only.
"""
import os
import sys, json, threading, time, http.server
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import chess
import pytest
from boardvision import voice


def ucis(phrase, board=None):
    forms = voice.spoken_forms(board or chess.Board())
    return forms.get(phrase, set())


def test_common_calls_in_the_starting_position():
    assert ucis("e four") == {"e2e4"}
    assert ucis("pawn to e four") == {"e2e4"}
    assert ucis("e two e four") == {"e2e4"}
    assert ucis("knight f three") == {"g1f3"}
    assert ucis("knight to f three") == {"g1f3"}
    assert ucis("knight g one f three") == {"g1f3"}
    assert ucis("e five") == set()                     # not legal for White


def test_captures_castling_check_and_promotion():
    b = chess.Board("rnbqkbnr/ppp1pppp/8/3p4/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2")
    assert ucis("e takes d five", b) == {"e4d5"}
    assert ucis("pawn captures d five", b) == {"e4d5"}
    b = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    assert ucis("castles short", b) == {"e1g1"}
    assert ucis("castles long", b) == {"e1c1"}
    assert ucis("castles", b) == {"e1g1", "e1c1"}       # both are legal, so it's ambiguous
    assert ucis("castle a eight", b) == set()          # a rook can't get there
    b = chess.Board("4k3/P7/8/8/8/8/8/4K3 w - - 0 1")
    assert ucis("a eight queen", b) == {"a7a8q"}
    b = chess.Board("4k3/8/8/8/8/8/8/R3K3 w - - 0 1")
    assert ucis("rook a eight check", b) == {"a1a8"}
    assert ucis("castle to a eight", b) == {"a1a8"}    # children say castle for rook


def test_two_knights_one_call():
    b = chess.Board("4k3/8/8/8/8/8/8/1N2KN2 w - - 0 1")    # knights b1 and f1 both reach d2
    assert ucis("knight d two", b) == {"b1d2", "f1d2"}
    assert ucis("knight b d two", b) == {"b1d2"}


def test_unknown_words_fall_back_to_spellings_the_model_has():
    forms = voice.spoken_forms(chess.Board(), known=lambda w: w not in ("c", "d"))
    assert "see four" in forms and "c four" not in forms


def test_match_takes_the_last_phrase():
    forms = voice.spoken_forms(chess.Board())
    assert voice.match("[unk] knight f three", forms) == ("knight f three", {"g1f3"})


def test_judging():
    ch = voice.Challenge(lives=3)
    assert ch.judge(True, "e four", {"e2e4"}, "e2e4", "e4")["verdict"] == "right"
    assert ch.judge(False, "e six", {"e7e6"}, "e7e5", "e5")["verdict"] == "wrong"
    assert ch.lives[False] == 2
    assert ch.judge(False, "d six", {"d7d6"}, None, None)["verdict"] == "referee"   # camera unsure: no life lost
    assert ch.judge(False, None, set(), "d7d6", "d6")["verdict"] == "not heard"
    assert ch.lives[False] == 2
    ch.judge(False, "a six", {"a7a6"}, "h7h6", "h6"); ch.judge(False, "a five", {"a7a5"}, "h6h5", "h5")
    assert ch.lives[False] == 0 and "out of the challenge" in ch.line


# ---- whole recorder run: drawn video, stand-in Pi clock, stand-in microphone ----------------------------
GAME = ["e4", "e5", "Nf3", "Nc6"]
CALLS = ["e four", "e six", None, "knight c six"]          # right, wrong, not heard, right


class FakeListener:
    def __init__(self, *a, **k):
        self.error, self.partial, self.n = "", "", 0
        self.fens = []
    def start(self): pass
    def set_position(self, board): self.fens.append(board.fen())
    def take_call(self, since, fen, wait=1.2):
        phrase = CALLS[self.n]; self.n += 1
        if phrase is None:
            return None, set()
        return voice.match(phrase, voice.spoken_forms(chess.Board(fen)))


def test_recorder_judges_each_call(tmp_path, monkeypatch):
    from boardvision import synth, live
    info = synth.render_games(str(tmp_path / "game.mp4"), [GAME], fps=10)
    p = synth.default_places(1, (1280, 720))[0]
    B, S = synth.BORD, synth.SIDE
    corners = [[list(map(float, p.to_frame(pt))) for pt in [(B, B), (S - B, B), (S - B, S - B), (B, S - B)]]]
    (tmp_path / "corners.json").write_text(json.dumps(corners))

    # stand-in clock: each side's move count goes up half a second after the drawn move is finished
    t0 = [None]
    press_at = [d / 10 + 0.5 for d in info["done_at"]]
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            t = time.monotonic() - t0[0] if t0[0] else 0
            done = sum(1 for x in press_at if x <= t)
            st = {"count": 1, "boards": [{"name": "Dark Star", "state": "running", "active": "W" if done % 2 == 0 else "B",
                  "moves_w": (done + 1) // 2, "moves_b": done // 2, "white": "9:00", "black": "9:00"}]}
            body = json.dumps(st).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(body)
        def do_POST(self):
            self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    monkeypatch.setattr(voice, "Listener", FakeListener)
    t0[0] = time.monotonic()
    live.main(["--video", str(tmp_path / "game.mp4"), "--realtime", "--headless", "--no-alarm",
               "--corners", str(tmp_path / "corners.json"), "--clock", f"http://127.0.0.1:{srv.server_port}",
               "--voice", "1", "--out", str(tmp_path / "out")])
    srv.shutdown()
    recs = [json.loads(l) for l in open(tmp_path / "out" / "presses.jsonl")]
    calls = [r["call"] for r in recs if "call" in r]
    assert [r.get("move") for r in recs] == GAME
    assert [c["verdict"] for c in calls] == ["right", "wrong", "not heard", "right"]
    assert calls[1]["lives"] == 2 and calls[1]["camera"] == "e5"
    assert all("audio" not in json.dumps(c) for c in calls)      # words only, never sound
