"""A Squeeze Clock round sent from the page served by the Pi shows on the Pi's boards (David, 30 Dec: "I want
the squeezebox tournament setup to affect the displays / projector output")."""
import json, os, shutil, socket, subprocess, sys, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
import chess_clock as cc
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def find(name):
    """On David's Mac both files sit in ChessClock; in the repo the Squeeze page lives in clock/."""
    for d in (HERE, os.path.join(os.path.dirname(HERE), "clock")):
        if os.path.exists(os.path.join(d, name)):
            return os.path.join(d, name)
    raise FileNotFoundError(name)


def test_squeeze_bands_and_armageddon_times():
    g = cc.Game(10, 5)
    g.apply_round("Sam", "Jo", 5, 5, [3, 2, 1], "Round 1 of 3 · Quick · match 1 · board A")
    assert g.label() == "5 +3/2/1s" and g.remaining == {"W": 300, "B": 300}
    t = 0.0
    g.press("B", t)                                   # Black starts White's clock
    for n in range(1, 32):                             # 31 moves each, one second apiece
        t += 1; g.press("W", t)
        added = g.remaining["W"] - (300 - n + sum(3 if k <= 15 else 2 if k <= 30 else 1 for k in range(1, n)))
        assert added == (3 if n <= 15 else 2 if n <= 30 else 1)
        t += 1; g.press("B", t)
    a = cc.Game(10, 5); a.apply_round("Sam", "Jo", 4, 3, [0, 0, 0], "Armageddon")
    assert a.remaining == {"W": 240, "B": 180} and a.label() == "4/3+0"
    a.configure(10, 5)                                 # set by hand again: the round's special times go
    assert a.remaining == {"W": 600, "B": 600} and a.squeeze is None


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def start_clock(tmp_path, port):
    env = dict(os.environ, CLOCK_PORT=str(port), SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
    p = subprocess.Popen([sys.executable, str(tmp_path / "chess_clock.py")], env=env, cwd=tmp_path,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=1); return p
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("clock did not start")


def state(port):
    return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2).read())


def test_page_on_the_pi_sends_a_round_to_the_boards(tmp_path):
    from playwright.sync_api import sync_playwright
    for f in ("chess_clock.py", "squeeze-clock.html"):
        shutil.copy(find(f), tmp_path)
    port = free_port()
    clock = start_clock(tmp_path, port)
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(); pg = b.new_page(viewport={"width": 390, "height": 844})
            errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto(f"http://127.0.0.1:{port}/squeeze")
            pg.click("#hNew")
            while pg.locator("#plist .prow").count() > 2: pg.locator("#plist .prow .x").last.click()
            while pg.locator("#plist .prow").count() < 2: pg.click("#addp")
            rows = pg.locator("#plist .prow")
            rows.nth(0).locator("input").fill("Sam R"); rows.nth(1).locator("input").fill("Jo T")
            pg.click("#tstart")
            pg.locator("#rMatches button", has_text="Send to the clock").first.click()
            pg.wait_for_function("document.querySelector('#rMatches .hint').textContent.startsWith('On the clock')")
            note = pg.inner_text("#rMatches .hint")
            b.close()
        assert not errs, errs
        st = state(port)
        b0, b1 = st["boards"][0], st["boards"][1]
        assert {b0["white_player"], b0["black_player"]} == {"Sam R", "Jo T"}
        assert b1["white_player"] == b0["black_player"] and b1["black_player"] == b0["white_player"]   # colours swap
        assert b0["squeeze"] and b0["event"].startswith("Round 1 of 3") and b0["event"].endswith("board A")
        assert st["count"] >= 2 and "Black presses to start" in note
        clock.terminate(); clock.wait(5)
        clock = start_clock(tmp_path, port)            # the round survives the Pi restarting
        assert state(port)["boards"][0]["white_player"] in ("Sam R", "Jo T")
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/round", data=b'{"clear": true}',
                               method="POST", headers={"Content-Type": "application/json"}), timeout=2)
        time.sleep(0.3)
        assert state(port)["boards"][0]["white_player"] == ""
    finally:
        clock.terminate()


def test_the_page_elsewhere_has_no_clock_buttons(tmp_path):
    from playwright.sync_api import sync_playwright
    html = open(find("squeeze-clock.html")).read()
    (tmp_path / "sq.html").write_text("<!doctype html><html><body>" + html + "</body></html>")
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_page()
        pg.goto(f"file://{tmp_path}/sq.html")
        pg.click("#hNew"); pg.click("#tstart") if pg.locator("#plist .prow").count() >= 2 else None
        rows = pg.locator("#plist .prow")
        rows.nth(0).locator("input").fill("A"); rows.nth(1).locator("input").fill("B")
        pg.click("#tstart")
        assert pg.locator("#rMatches button", has_text="Send to the clock").count() == 0
        b.close()
