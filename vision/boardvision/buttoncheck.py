"""Button check: press each bottle-cap button and see on screen which wire the Pi clock received.

Run on the Mac, from the board-vision 3 folder, with the Pi clock running:
    python3 -m boardvision.buttoncheck --clock http://PI-NUMBER:8080

A window shows your table photo with the four bottle caps circled. The cap to press glows yellow, and the
panel says which wire it should use (core colour, GPIO number and the Pi's pin number). Each cap turns green
when the clock receives it, or red with what to fix.

Why it works the way it does: the clock's web page reports moves and whose clock is running, not raw button
presses, and the clock ignores a press on the side that isn't to move (chess_clock.py, Game.press). So the
check follows the clock's own rules for each board: reset it, Black presses (starts White's clock), White
presses, Black presses. A press that changes nothing tells us that cap is wired to the other side, or not at
all; a press that changes the other board tells us the boards' cables are crossed.

Keys in the window: SPACE skips a step, Q quits.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request

import numpy as np

# Where each cap sits in David's photo h100-001.jpg (1920x1080, taken 29 Dec from about 1 m up).
# Read off the photo by eye and checked with crops (GENERATED). --click lets you place them on another photo.
PHOTO_CAPS = {
    (0, "top"): (1543, 515),     # Dark Star (red caps, right board): top cap is on White's side
    (0, "bottom"): (1540, 683),  # (that board is turned round: rank 1 is at the top of the photo)
    (1, "top"): (338, 430),      # Non Filtrato (blue caps, left board): top cap is on Black's side
    (1, "bottom"): (333, 595),
}
# Which cap we expect each side to use, from where White and Black sit in the photo (GENERATED: the check
# below finds out whether the wiring agrees).
EXPECTED_SIDE = {(0, "top"): "W", (0, "bottom"): "B", (1, "top"): "B", (1, "bottom"): "W"}

# The wiring from the 29 Dec wiring diagram: one ex-Lightning cable per board,
# white core = White's button, green core = Black's button, thick black core = ground.
WIRING = {
    0: {"name": "Dark Star", "colour": (40, 40, 198),
        "W": ("white core", 17, 11), "B": ("green core", 27, 13), "ground": 9},
    1: {"name": "Non Filtrato", "colour": (192, 101, 21),
        "W": ("white core", 22, 15), "B": ("green core", 23, 16), "ground": 14},
}
SIDE_WORD = {"W": "White", "B": "Black"}


# ---------------------------------------------------------------------------------------------------------
# Talking to the clock
# ---------------------------------------------------------------------------------------------------------
class ClockAPI:
    """The Pi clock's web page: read its state, reset a board."""

    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def state(self) -> dict:
        with urllib.request.urlopen(self.base + "/api/state", timeout=2) as r:
            return json.loads(r.read().decode())

    def reset(self, i: int) -> None:
        req = urllib.request.Request(self.base + f"/api/reset/{i}", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=2).read()


def what_changed(before: dict, after: dict) -> list:
    """Which (board, side) presses explain the change between two clock states.

    Why these three signs: an idle board that starts running means Black pressed (the clock's rule); a
    rise in moves_w or moves_b means that side pressed. A reset (both buttons held) shows as counts falling,
    which is not a press, so it is ignored.
    """
    out = []
    for i, (b, a) in enumerate(zip(before.get("boards", []), after.get("boards", []))):
        if b.get("state") == "idle" and a.get("state") == "running":
            out.append((i, "B"))
        if a.get("moves_w", 0) > b.get("moves_w", 0):
            out.append((i, "W"))
        if a.get("moves_b", 0) > b.get("moves_b", 0):
            out.append((i, "B"))
    return out


# ---------------------------------------------------------------------------------------------------------
# The check itself (no window code here, so it can be tested with a stand-in clock)
# ---------------------------------------------------------------------------------------------------------
class Check:
    def __init__(self, api, boards=(0, 1), wait=25.0, poll=0.1, show=None, sleep=time.sleep):
        self.api, self.boards, self.wait, self.poll = api, list(boards), wait, poll
        self.show = show or (lambda *a, **k: None)   # draws the window; returns a key or None
        self.sleep = sleep
        self.side_of = dict(EXPECTED_SIDE)            # updated if a board's caps turn out to be the other way round
        self.status = {cap: "waiting" for cap in PHOTO_CAPS if cap[0] in self.boards}
        self.notes: list[str] = []

    def cap_for(self, board: int, side: str):
        return next(c for c, s in self.side_of.items() if c[0] == board and s == side)

    def listen(self, prompt: str, cap) -> list:
        """Wait for any press to reach the clock; return what changed ([] after the wait, None if skipped)."""
        before = self.api.state()
        start = time.monotonic()
        while time.monotonic() - start < self.wait:
            key = self.show(prompt, cap, self.wait - (time.monotonic() - start))
            if key == "skip":
                return None
            if key == "quit":
                raise KeyboardInterrupt
            self.sleep(self.poll)
            after = self.api.state()
            changed = what_changed(before, after)
            if changed:
                return changed
            before = after
        return []

    def fix_for(self, board: int, side: str) -> str:
        w = WIRING[board]
        core, gpio, pin = w[side]
        return (f"check the {core} on Pi pin {pin} (GPIO{gpio}) and the thick black core on pin {w['ground']}, "
                f"and the Wago at the board end")

    def run_board(self, b: int) -> None:
        name = WIRING[b]["name"]
        self.api.reset(b)                              # a clean idle board, so Black's press is the one that counts

        # 1. Black starts White's clock
        cap = self.cap_for(b, "B")
        got = self.listen(f"{name}: press BLACK's button (the glowing cap)", cap)
        if got is None:
            self.status[cap] = "skipped"
            return
        if got == [(b, "B")]:
            self.status[cap] = "ok"
        elif got and got[0][0] != b:
            other = WIRING[got[0][0]]["name"]
            self.status[cap] = "crossed"
            self.notes.append(f"{name} Black's cap reached {other}'s clock: the two boards' cables are swapped at the Pi")
            return
        else:
            # Nothing: the clock ignores White's button on an idle board, so try the other cap.
            other_cap = (b, "bottom" if cap[1] == "top" else "top")
            got2 = self.listen(f"{name}: nothing arrived. Now press the OTHER cap on this board", other_cap)
            if got2 == [(b, "B")]:
                self.side_of[cap], self.side_of[other_cap] = "W", "B"
                self.status[other_cap] = "ok"
                self.notes.append(f"{name}: Black's button is the {other_cap[1]} cap, not the {cap[1]} one. Either "
                                  f"turn the button stick round, or swap the white and green cores at Pi pins "
                                  f"{WIRING[b]['W'][2]} and {WIRING[b]['B'][2]}")
                cap = other_cap
            else:
                self.status[cap] = "silent"
                self.notes.append(f"{name}: no Black press reached the clock from either cap: " + self.fix_for(b, "B"))
                return

        # 2. White presses
        wcap = self.cap_for(b, "W")
        got = self.listen(f"{name}: press WHITE's button", wcap)
        if got is None:
            self.status[wcap] = "skipped"
        elif got == [(b, "W")]:
            self.status[wcap] = "ok"
        else:
            self.status[wcap] = "silent" if not got else "crossed"
            self.notes.append(f"{name} White: " + (self.fix_for(b, "W") if not got else
                              f"the press reached {WIRING[got[0][0]]['name']} {SIDE_WORD[got[0][1]]}"))
            return

        # 3. Black again, now that a game is running
        got = self.listen(f"{name}: press BLACK's button once more", cap)
        if got and got != [(b, "B")]:
            self.status[cap] = "crossed"
            self.notes.append(f"{name} Black's second press arrived as {got}")
        elif not got and got is not None:
            self.status[cap] = "silent"
            self.notes.append(f"{name} Black worked to start the clock but not mid-game: " + self.fix_for(b, "B"))
        self.api.reset(b)                              # leave the board idle and at full time

    def run(self) -> bool:
        st = self.api.state()
        if st.get("count", 0) < max(self.boards) + 1:
            self.notes.append(f"The clock has Games in play = {st.get('count')}: set it to "
                              f"{max(self.boards) + 1} on the clock page (boards not in play ignore their buttons)")
            return False
        for b in self.boards:
            self.run_board(b)
        return all(s == "ok" for s in self.status.values())


# ---------------------------------------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------------------------------------
def draw(photo, check: Check, prompt: str, cap, left: float, flash: bool):
    import cv2
    H, W = photo.shape[:2]
    scale = 1280 / W
    view = cv2.resize(photo, (1280, int(H * scale)))
    colours = {"ok": (60, 200, 60), "silent": (40, 40, 230), "crossed": (40, 40, 230),
               "skipped": (150, 150, 150), "waiting": (200, 200, 200)}
    for c, (x, y) in PHOTO_CAPS.items():
        if c not in check.status:
            continue
        x, y = int(x * scale), int(y * scale)
        b, side = c[0], check.side_of[c]
        core, gpio, pin = WIRING[b][side]
        col = (0, 230, 255) if (c == cap and flash) else colours[check.status[c]]
        cv2.circle(view, (x, y), 34, col, 4 if c != cap else 7)
        label = f"{WIRING[b]['name']} {SIDE_WORD[side]}: {core}, GPIO{gpio}, pin {pin}"
        tw = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)[0][0]
        tx = x + 45 if x < 640 else x - 45 - tw                # labels point away from the edge of the picture
        cv2.rectangle(view, (tx - 4, y - 18), (tx + tw + 4, y + 7), (0, 0, 0), -1)
        cv2.putText(view, label, (tx, y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 1, cv2.LINE_AA)

    # Panel: the instruction, then the Pi header with this step's two pins marked
    panel = np.full((230, 1280, 3), 24, np.uint8)
    cv2.putText(panel, prompt, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 230, 255), 2, cv2.LINE_AA)
    if cap is not None:
        b, side = cap[0], check.side_of[cap]
        core, gpio, pin = WIRING[b][side]
        lines = [f"This cap should use the {core} -> Pi pin {pin} (GPIO{gpio}); ground: thick black core -> pin {WIRING[b]['ground']}",
                 f"{int(left)} s left.  SPACE skips this step, Q quits."]
        for k, t in enumerate(lines):
            cv2.putText(panel, t, (20, 80 + 30 * k), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (230, 230, 230), 1, cv2.LINE_AA)
        hot = {pin: (0, 230, 255), WIRING[b]["ground"]: (180, 180, 180)}
    else:
        hot = {}
    for k, t in enumerate(check.notes[-2:]):
        cv2.putText(panel, t[:150], (20, 150 + 28 * k), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (90, 90, 255), 1, cv2.LINE_AA)
    # Pi header: 2 rows of 20 pins, pin 1 (square pad) at the left of the inner row, as on the Pi Zero at the SD-card end
    x0, y0 = 760, 110
    cv2.putText(panel, "Pi header (pin 1 = square pad, SD-card end)", (x0, y0 - 14), cv2.FONT_HERSHEY_SIMPLEX,
                0.45, (200, 200, 200), 1, cv2.LINE_AA)
    for p in range(1, 41):
        col_i, row_i = (p - 1) // 2, (p - 1) % 2          # odd pins on the inner row, even on the outer
        cx, cy = x0 + 12 + col_i * 24, y0 + 12 + row_i * 24
        c = hot.get(p, (90, 90, 90))
        if p == 1:
            cv2.rectangle(panel, (cx - 7, cy - 7), (cx + 7, cy + 7), c, -1 if p in hot else 1)
        else:
            cv2.circle(panel, (cx, cy), 7, c, -1 if p in hot else 1)
        if p in hot or p in (1, 2, 39, 40):
            cv2.putText(panel, str(p), (cx - 8, cy + (30 if row_i else -12)), cv2.FONT_HERSHEY_SIMPLEX, 0.4,
                        (230, 230, 230), 1, cv2.LINE_AA)
    return np.vstack([view, panel])


def click_caps(photo) -> dict:
    """Place the four caps on another photo: click Dark Star top, Dark Star bottom, Non Filtrato top, bottom."""
    import cv2
    order = [(0, "top"), (0, "bottom"), (1, "top"), (1, "bottom")]
    pts, win = [], "Click the caps: Dark Star top, Dark Star bottom, Non Filtrato top, Non Filtrato bottom"
    scale = 1280 / photo.shape[1]
    small = cv2.resize(photo, None, fx=scale, fy=scale)
    cv2.namedWindow(win)
    cv2.setMouseCallback(win, lambda e, x, y, *_: e == cv2.EVENT_LBUTTONDOWN and pts.append((x / scale, y / scale)))
    while len(pts) < 4:
        v = small.copy()
        for p in pts:
            cv2.circle(v, (int(p[0] * scale), int(p[1] * scale)), 30, (0, 230, 255), 3)
        cv2.imshow(win, v)
        if cv2.waitKey(30) & 0xFF in (ord("q"), 27):
            sys.exit("Stopped.")
    cv2.destroyWindow(win)
    return dict(zip(order, pts))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Press each bottle-cap button and see which wire the clock got.")
    ap.add_argument("--clock", default="http://chessclock.local:8080", help="the Pi clock's address")
    ap.add_argument("--photo", default="photos/h100-001.jpg", help="a photo of the table with the caps in view")
    ap.add_argument("--click", action="store_true", help="click the four caps yourself (for a different photo)")
    ap.add_argument("--boards", default="1,2", help="which clock boards to check, e.g. 1 or 1,2")
    ap.add_argument("--wait", type=float, default=25, help="seconds to wait for each press")
    ap.add_argument("--out", default="session")
    a = ap.parse_args(argv)

    import cv2
    photo = cv2.imread(a.photo)
    if photo is None:
        sys.exit(f"Can't open {a.photo}. Use --photo with one of your table photos (and --click to place the caps).")
    if a.click:
        PHOTO_CAPS.update(click_caps(photo))
    api = ClockAPI(a.clock)
    try:
        api.state()
    except Exception as e:
        sys.exit(f"Can't reach the clock at {a.clock} ({e}). Open that address in a browser first; if it fails, "
                 "use the Pi's number from the router page: --clock http://192.168.x.x:8080")

    win = "Button check"
    cv2.namedWindow(win, cv2.WINDOW_NORMAL)
    t0 = time.monotonic()

    def show(prompt, cap, left):
        flash = int((time.monotonic() - t0) * 3) % 2 == 0
        cv2.imshow(win, draw(photo, check, prompt, cap, left, flash))
        k = cv2.waitKey(1) & 0xFF
        return "skip" if k == ord(" ") else "quit" if k in (ord("q"), 27) else None

    boards = [int(x) - 1 for x in a.boards.split(",")]
    check = Check(api, boards=boards, wait=a.wait, show=show)
    try:
        passed = check.run()
    except KeyboardInterrupt:
        passed = False
        check.notes.append("Stopped before the end.")
    summary = "ALL BUTTONS OK" if passed else "Some buttons need fixing (see the notes)"
    final = draw(photo, check, summary, None, 0, False)
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, "button-check.jpg")
    cv2.imwrite(path, final)
    print(summary)
    for c, s in check.status.items():
        print(f"  {WIRING[c[0]]['name']} {c[1]} cap ({SIDE_WORD[check.side_of[c]]}): {s}")
    for n in check.notes:
        print("  -", n)
    print(f"Picture saved: {path}.  Press any key in the window to close it.")
    cv2.imshow(win, final)
    cv2.waitKey(0)


if __name__ == "__main__":
    main()
