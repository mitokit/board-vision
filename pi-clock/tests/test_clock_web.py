"""The Pi clock on its own: it must start with no screen and no Mac, and its page must hold the switches."""
import json, os, socket, subprocess, sys, time, urllib.request
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def call(port, path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=None if body is None else json.dumps(body).encode(),
                                 method="GET" if body is None else "POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=3) as r:
        return r.read().decode()


def test_clock_runs_with_no_screen_and_no_recorder(tmp_path):
    import shutil
    shutil.copy(os.path.join(HERE, "chess_clock.py"), tmp_path)
    port = free_port()
    env = dict(os.environ, CLOCK_PORT=str(port), SDL_VIDEODRIVER="kmsdrm", SDL_AUDIODRIVER="dummy")
    p = subprocess.Popen([sys.executable, str(tmp_path / "chess_clock.py")], env=env, cwd=tmp_path,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(50):
            try:
                st = json.loads(call(port, "/api/state")); break
            except Exception:
                time.sleep(0.2)
        assert st["boards"] and "moves_w" in st["boards"][0]                 # the clock is running
        assert st["recorders"] == [] and st["selection"]["recorder"] == "auto"
        assert st["features"] == {"out_of_turn": True, "relook": True, "alarm": True, "voice": False, "clocks_screen": False}
        page = call(port, "/")
        assert "Recording" in page and "clock only" in page
        call(port, "/api/features", {"voice": True, "voice_board": 2})
        call(port, "/api/recorder", {"id": "dp-mac", "name": "Mac dp", "status": "recording 2 boards",
                                     "cameras": [{"index": 0, "label": "Camera 0 (in use)"}, {"index": 1, "label": "Camera 1"}]})
        call(port, "/api/select", {"recorder": "dp-mac"}); call(port, "/api/select", {"camera": 1})
        st = json.loads(call(port, "/api/state"))
        assert st["features"]["voice"] and st["voice_board"] == 2
        assert st["recorders"][0]["name"] == "Mac dp" and st["selection"] == {"recorder": "dp-mac", "camera": 1}
        saved = json.load(open(tmp_path / "features.json"))
        assert saved["features"]["voice"] is True and saved["camera"] == 1   # kept for the next start
        try:
            call(port, "/api/features", {"nonsense": True}); assert False
        except urllib.error.HTTPError as e:
            assert e.code == 400
    finally:
        p.terminate()
        out = p.communicate(timeout=5)[0]
    assert "No display" in out                       # it noticed there was no screen and carried on
