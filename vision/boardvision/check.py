"""Configuration test: are the Pi clock, the Mac and the iPhone camera ready to work together?

Run on the Mac, from the board-vision folder, with everything on the same WiFi:
    python3 -m boardvision.check --boards 3 --camera 1

It checks, in order, and prints PASS / FAIL / SKIP for each:
  1. the Mac's address on the local network
  2. the Pi clock is found by name, and on the same network as the Mac
  3. the clock's web page answers, and how fast (the recorder asks ten times a second)
  4. the clock reports per-side move counts (moves_w / moves_b), which the recorder watches
  5. every button: you press them, it watches the counts go up
  6. "stop the clocks": pauses and restarts a running board through the web page, as a flag would
  7. the iPhone on the same network: you open the clock page in Safari on the phone
  8. the camera: takes a picture to check it's the iPhone looking down at the boards
  9. the alarm sound
 10. the screen or projector on the Mac's HDMI adapter
A report is saved in the session folder. Nothing on the Pi is changed, except the pause and restart in step 6.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import statistics
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime

from .receiver import local_addresses

ALARM = "/System/Library/Sounds/Sosumi.aiff"


class Report:
    def __init__(self):
        self.lines: list[str] = []
        self.results: list[tuple[str, str]] = []

    def say(self, text: str = "") -> None:
        print(text, flush=True)
        self.lines.append(text)

    def result(self, name: str, status: str, detail: str = "") -> None:
        self.results.append((name, status))
        self.say(f"  {status:4s}  {detail}")


def get_state(base: str, timeout: float = 1.5) -> dict:
    with urllib.request.urlopen(base + "/api/state", timeout=timeout) as r:
        return json.load(r)


def post_pause(base: str) -> None:
    req = urllib.request.Request(base + "/api/pause", data=b"{}", method="POST",
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=1.5).read()


def same_network(a: str, b: str) -> bool:
    # home and travel routers almost always use a /24 network: the first three numbers match
    return a.split(".")[:3] == b.split(".")[:3]


def ask(question: str, auto: bool) -> bool:
    if auto:
        print(f"{question} [y/n] y (automatic)")
        return True
    try:
        return input(f"{question} [y/n] ").strip().lower().startswith("y")
    except EOFError:
        return False


def wait_for(cond, seconds: float, base: str, every: float = 0.1):
    """Poll the clock until cond(state) is true; returns the state, or None on timeout."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            s = get_state(base)
            if cond(s):
                return s
        except Exception:
            pass
        time.sleep(every)
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check the Pi clock, Mac and iPhone camera work together.")
    ap.add_argument("--clock", default="http://chessclock.local:8080")
    ap.add_argument("--boards", type=int, default=0, help="boards to test buttons on (default: the clock's games in play)")
    ap.add_argument("--camera", type=int, default=None, help="camera number to test (see boardvision.live --list-cameras)")
    ap.add_argument("--skip-buttons", action="store_true")
    ap.add_argument("--skip-camera", action="store_true")
    ap.add_argument("--wait", type=float, default=45, help="seconds to wait for each board's presses")
    ap.add_argument("--out", default="session")
    ap.add_argument("--yes", action="store_true", help="answer yes to the questions (for tests)")
    a = ap.parse_args(argv)
    base = a.clock.rstrip("/")
    os.makedirs(a.out, exist_ok=True)
    rep = Report()
    rep.say(f"Board vision configuration test, {datetime.now():%Y-%m-%d %H:%M}")

    # 1 -------------------------------------------------------------------------------------------------
    rep.say("\n1. This Mac on the local network")
    macs = local_addresses()
    if macs:
        rep.result("mac network", "PASS", "Mac address(es): " + ", ".join(macs))
    else:
        rep.result("mac network", "FAIL", "no network address: join the WiFi (home network or the travel router)")

    # 2 -------------------------------------------------------------------------------------------------
    rep.say("\n2. Finding the Pi clock")
    host = urllib.parse.urlparse(base).hostname or ""
    pi_ip = None
    t0 = time.monotonic()
    try:
        pi_ip = socket.getaddrinfo(host, None, socket.AF_INET)[0][4][0]
        took = (time.monotonic() - t0) * 1000
        near = any(same_network(pi_ip, m) for m in macs) or pi_ip.startswith("127.")
        rep.result("pi found", "PASS" if near else "FAIL",
                   f"{host} is {pi_ip} (found in {took:.0f} ms)"
                   + ("" if near else ": a different network from the Mac. Put both on the same WiFi"))
    except OSError:
        rep.result("pi found", "FAIL", f"can't find {host}. Is the Pi on and on this WiFi? "
                   "If the name never works, use its number: --clock http://192.168.x.x:8080 (the router's page lists it)")

    # 3 -------------------------------------------------------------------------------------------------
    rep.say("\n3. The clock's web page")
    state, times = None, []
    for _ in range(20):
        t0 = time.monotonic()
        try:
            state = get_state(base)
            times.append((time.monotonic() - t0) * 1000)
        except Exception as e:
            err = str(e)[:80]
        time.sleep(0.05)
    if times:
        med, worst = statistics.median(times), max(times)
        good = med < 100 and len(times) == 20
        rep.result("clock answers", "PASS" if good else "FAIL",
                   f"{len(times)}/20 answers, typical {med:.0f} ms, slowest {worst:.0f} ms"
                   + ("" if good else ": slow or patchy; move the router nearer the Pi"))
    else:
        rep.result("clock answers", "FAIL", f"no answer from {base}/api/state ({err}). Is the clock running on the Pi?")

    # 4 -------------------------------------------------------------------------------------------------
    rep.say("\n4. Move counts")
    boards = (state or {}).get("boards", [])
    count = int((state or {}).get("count", len(boards)))
    if not boards:
        rep.result("move counts", "SKIP", "no clock state to look at")
    elif "moves_w" in boards[0]:
        labels = ", ".join(f"{i + 1}: {b.get('label', '?')} ({b.get('state')})" for i, b in enumerate(boards[:count]))
        rep.result("move counts", "PASS", f"games in play {count}. {labels}")
    else:
        rep.result("move counts", "FAIL", "the clock doesn't report moves_w/moves_b: copy the latest chess_clock.py to the Pi "
                   "(bash deploy.sh from your 21 Oct folder). The recorder can manage without, less reliably")

    # 5 and 6 -------------------------------------------------------------------------------------------
    rep.say("\n5. Buttons, and 6. stopping the clocks")
    n = a.boards or count
    paused_ok = None
    if a.skip_buttons or not boards or "moves_w" not in boards[0]:
        rep.result("buttons", "SKIP", "skipped" if a.skip_buttons else "needs the move counts from step 4")
    else:
        if n > count:
            rep.say(f"  The clock has {count} games in play; set it to {n} on the clock page first, or some boards won't respond.")
        for i in range(n):
            s0 = get_state(base)["boards"][i]
            w0, b0 = s0["moves_w"], s0["moves_b"]
            rep.say(f"\n  Board {i + 1} ({s0.get('label', '')}): press BLACK, then WHITE, then BLACK (Black's first press starts "
                    f"the clock). Waiting up to {a.wait:.0f} s...")
            seen = {"W": False, "B": False}
            end = time.monotonic() + a.wait
            last = None
            while time.monotonic() < end and not all(seen.values()):
                try:
                    last = get_state(base)["boards"][i]
                except Exception:
                    time.sleep(0.2)
                    continue
                if not seen["W"] and last["moves_w"] > w0:
                    seen["W"] = True
                    rep.say("    White button: seen")
                if not seen["B"] and last["moves_b"] > b0:
                    seen["B"] = True
                    rep.say("    Black button: seen")
                time.sleep(0.1)
            for side, name in (("W", "White"), ("B", "Black")):
                rep.result(f"board {i + 1} {name.lower()}", "PASS" if seen[side] else "FAIL",
                           f"board {i + 1} {name} button" + ("" if seen[side] else
                           ": no press seen. Check that cable's core and its Wago, then button_test.py on the Pi"))
            # 6: the pause the recorder sends on a flag, then the restart the referee sends
            if paused_ok is None and last and last.get("state") == "running":
                try:
                    post_pause(base)
                    p = wait_for(lambda s: s["boards"][i]["state"] == "paused", 3, base)
                    post_pause(base)
                    r = wait_for(lambda s: s["boards"][i]["state"] == "running", 3, base)
                    paused_ok = bool(p and r)
                    rep.result("stop clocks", "PASS" if paused_ok else "FAIL",
                               "paused and restarted all clocks from the Mac" if paused_ok else
                               "the pause or restart didn't show up on the clock")
                except Exception as e:
                    paused_ok = False
                    rep.result("stop clocks", "FAIL", f"pause failed: {str(e)[:60]}")
            rep.say(f"  Now hold both of board {i + 1}'s buttons for 4 s to reset it (or wait 10 s to leave it).")
            wait_for(lambda s: s["boards"][i]["state"] == "idle", 10, base)
        if paused_ok is None:
            rep.result("stop clocks", "SKIP", "no board was running to try it on")

    # 7 -------------------------------------------------------------------------------------------------
    rep.say("\n7. The iPhone on the same network")
    if pi_ip:
        port = urllib.parse.urlparse(base).port or 80
        rep.say(f"  On the iPhone, open Safari and go to http://{pi_ip}:{port} (or {base}).")
        seen = ask("  Does the clock's page appear on the phone?", a.yes)
        rep.result("iphone network", "PASS" if seen else "FAIL",
                   "the phone reaches the clock" if seen else "join the phone to the same WiFi as the Pi and Mac")
    else:
        rep.result("iphone network", "SKIP", "the Pi wasn't found in step 2")

    # 8 -------------------------------------------------------------------------------------------------
    rep.say("\n8. The camera")
    if a.skip_camera:
        rep.result("camera", "SKIP", "skipped")
    else:
        try:
            import cv2
            api = cv2.CAP_AVFOUNDATION if sys.platform == "darwin" else cv2.CAP_ANY
            idx = a.camera if a.camera is not None else 0
            cap = cv2.VideoCapture(idx, api)
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
            from .live import first_frame
            rep.say(f"  Waiting for camera {idx} to send a picture (up to 15 s)...")
            frame = first_frame(cap, 15.0)       # the iPhone can take several seconds to start sending
            ok = frame is not None
            for _ in range(10 if ok else 0):         # the first frames from a phone camera can be dark while it adjusts
                ok2, f2 = cap.read()
                if ok2:
                    ok, frame = ok2, f2
            cap.release()
            if ok:
                path = os.path.join(a.out, f"check-camera{idx}.jpg")
                cv2.imwrite(path, frame)
                rep.say(f"  Picture saved: {path}  ({frame.shape[1]}x{frame.shape[0]}). Type: open {path}")
                right = ask("  Is it the iPhone's view, looking down at the boards?", a.yes)
                rep.result("camera", "PASS" if right else "FAIL",
                           f"camera {idx}" if right else "wrong camera: try boardvision.live --list-cameras, and check "
                           "Continuity Camera (phone locked, landscape, same Apple ID, Center Stage off)")
            else:
                rep.result("camera", "FAIL", f"no picture from camera {idx}: allow Terminal in Privacy & Security > Camera")
        except ImportError:
            rep.result("camera", "FAIL", "OpenCV isn't installed: python3 -m pip install --user -r requirements.txt")

    # 9 -------------------------------------------------------------------------------------------------
    rep.say("\n9. The alarm")
    if sys.platform == "darwin" and os.path.exists(ALARM):
        os.system(f"afplay {ALARM}")
        heard = ask("  Did you hear the alarm?", a.yes)
        rep.result("alarm", "PASS" if heard else "FAIL", "alarm sound" if heard else "turn the Mac's volume up, or plug in the speaker")
    else:
        rep.result("alarm", "SKIP", "not on a Mac")

    # 10 ------------------------------------------------------------------------------------------------
    rep.say("\n10. Screen or projector on the HDMI adapter")
    if sys.platform == "darwin":
        try:
            import subprocess
            info = subprocess.run(["system_profiler", "SPDisplaysDataType"], capture_output=True, text=True, timeout=20).stdout
            found = [l.strip() for l in info.splitlines() if l.strip().startswith("Resolution:")]
            if len(found) >= 2:
                rep.result("display", "PASS", f"{len(found)} displays: " + "; ".join(found))
                rep.say("  For the recorder: drag its window onto the projector and press f for full screen, "
                        "or mirror the displays (System Settings > Displays).")
            else:
                rep.result("display", "FAIL", "only the Mac's own screen found: check the HDMI adapter, the lead, "
                           "and that the screen or projector is on and set to HDMI")
        except Exception as e:
            rep.result("display", "FAIL", f"couldn't ask macOS about displays ({str(e)[:50]})")
    else:
        rep.result("display", "SKIP", "not on a Mac")

    # summary -------------------------------------------------------------------------------------------
    fails = [nm for nm, st in rep.results if st == "FAIL"]
    rep.say("\nSummary: " + ("everything checked is ready." if not fails else f"{len(fails)} to fix: " + ", ".join(fails)))
    path = os.path.join(a.out, f"check-{datetime.now():%Y%m%d-%H%M}.txt")
    with open(path, "w") as f:
        f.write("\n".join(rep.lines) + "\n")
    print(f"Report saved: {path}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
