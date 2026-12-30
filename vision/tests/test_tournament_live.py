"""The whole thing together on a drawn game: six photos per press, the referee queue with the clocks running,
the hub's pages, and the tournament taking a result from the clock and putting the next game on the board."""
import json, os, socket, sys, threading, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(__file__))
from fakepi import FakePi

GAME = ["e4", "e5", "Nf3", "Nc6", "Bb5", "a6"]


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def video(tmp_path):
    from boardvision import synth
    info = synth.render_games(str(tmp_path / "game.mp4"), [GAME], fps=10)
    p = synth.default_places(1, (1280, 720))[0]
    B, S = synth.BORD, synth.SIDE
    corners = [[list(map(float, p.to_frame(pt))) for pt in [(B, B), (S - B, B), (S - B, S - B), (B, S - B)]]]
    (tmp_path / "corners.json").write_text(json.dumps(corners))
    return info


def hub_get(port, path="/api/hub"):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as r:
        return r.read()


def cmd(port, body):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/cmd", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=6) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return json.load(e)


def run(tmp_path, pi, extra=(), during=None):
    from boardvision import live
    port = free_port()
    th = threading.Thread(target=during, args=(port,), daemon=True) if during else None
    if th:
        th.start()
    pi.t0 = time.monotonic()
    live.main(["--video", str(tmp_path / "game.mp4"), "--realtime", "--headless", "--no-alarm",
               "--corners", str(tmp_path / "corners.json"), "--clock", pi.url, "--hub", str(port),
               "--out", str(tmp_path / "out"), *extra])
    recs = [json.loads(l) for l in open(tmp_path / "out" / "presses.jsonl")]
    return port, recs


def test_six_photos_read_every_move_and_the_projector_shows_them(tmp_path):
    info = video(tmp_path)
    pi = FakePi([d / 10 + 0.5 for d in info["done_at"]])
    seen = {}

    def during(port):
        for _ in range(200):
            time.sleep(0.2)
            try:
                st = json.loads(hub_get(port))
                if st["boards"] and len(st["boards"][0]["moves"]) >= 5:
                    seen["state"] = st
                    seen["projector"] = hub_get(port, "/").decode()
                    seen["referee"] = hub_get(port, "/referee").decode()
                    return
            except Exception:
                pass
    port, recs = run(tmp_path, pi, during=during)
    pi.close()
    assert [r.get("move") for r in recs] == GAME
    assert all(r.get("photos_agree") for r in recs)
    st = seen["state"]
    assert st["boards"][0]["moves"][:5] == GAME[:5] and st["boards"][0]["last"] == ["f1", "b5"]
    assert "Tournament" in seen["projector"] and "Referee" in seen["referee"]
    assert pi.pauses == 0


def test_unclear_press_goes_to_the_referee_clocks_keep_running_and_later_moves_wait(tmp_path):
    info = video(tmp_path)
    times = [d / 10 + 0.5 for d in info["done_at"]]
    # an extra White press before anything moved (a nervous player): nothing changed on the board
    presses = [0.5] + times                                      # before any hand has come to the board
    pi = FakePi(presses)
    got = {}

    def during(port):
        for _ in range(300):
            time.sleep(0.2)
            try:
                st = json.loads(hub_get(port))
            except Exception:
                continue
            if st["referee"]:
                it = st["referee"][0]
                got["item"] = it
                time.sleep(2.5)                                   # the referee takes a moment
                got["waiting_meanwhile"] = json.loads(hub_get(port))["boards"][0]["waiting"]
                got["photo"] = hub_get(port, it["photos"][0])[:3]
                got["answer"] = cmd(port, {"action": "referee", "item": it["id"], "none": True})
                return
    port, recs = run(tmp_path, pi, during=during)
    pi.close()
    assert "nothing" in got["item"]["reason"] and len(got["item"]["photos"]) == 6
    assert got["photo"] == b"\xff\xd8\xff"                         # a real JPEG
    assert got["answer"]["ok"] and pi.pauses == 0                   # the clocks were never stopped
    assert got["waiting_meanwhile"] >= 1                            # the next press waited its turn
    # after the referee's answer, the black press is ignored and the real moves are read in order
    moves = [r["move"] for r in recs if r.get("move")]
    assert moves[:1] == ["e4"] and any("ignored" in r.get("result", "") for r in recs)


def test_tournament_result_from_the_clock_then_next_game_on_the_board(tmp_path):
    from boardvision import live
    live.RESULT_PAUSE = 0.5
    info = video(tmp_path)
    times = [d / 10 + 0.5 for d in info["done_at"]]
    pi = FakePi(times, flag_at=times[3] + 1.0, loser="W")            # White's flag falls after 4 moves
    got = {}

    def during(port):
        for _ in range(100):
            time.sleep(0.1)
            try:
                hub_get(port); break
            except Exception:
                pass
        got["setup"] = cmd(port, {"action": "setup", "players": ["Ann", "Ben"], "times": {"league": [4, 2]}})
        got["start"] = cmd(port, {"action": "start"})
        for _ in range(200):
            time.sleep(0.2)
            st = json.loads(hub_get(port))
            done = [g for g in st["tournament"]["games"] if g["status"] == "done"]
            if done and len(pi.rounds) >= 2:
                got["state"] = st
                return
    port, recs = run(tmp_path, pi, extra=("--tournament", str(tmp_path / "tour")), during=during)
    pi.close()
    assert got["setup"]["ok"] and got["start"]["ok"]
    first = pi.rounds[0]["boards"][0]
    assert (first["white"], first["black"]) in (("Ann", "Ben"), ("Ben", "Ann")) and first["white_minutes"] == 4
    T = got["state"]["tournament"]
    g1 = next(g for g in T["games"] if g["status"] == "done")
    assert g1["result"] == "0-1" and g1["how"] == "time" and g1["moves"][:4] == GAME[:4]
    second = pi.rounds[1]["boards"][0]                              # the other game went onto the freed board
    assert (second["white"], second["black"]) == (first["black"], first["white"])
    saved = json.load(open(tmp_path / "tour" / "tournament.json"))
    assert any(g["result"] == "0-1" for g in saved["games"])
    pgn = open(g1["pgn"]).read()
    import chess.pgn, io
    game = chess.pgn.read_game(io.StringIO(pgn))
    assert game.headers["White"] == first["white"] and game.headers["Result"] == "0-1"
    assert [game.board().san(m) if i == 0 else None for i, m in enumerate(game.mainline_moves())][0] == "e4"
    assert len(list(game.mainline_moves())) == 4
