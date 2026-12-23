"""Live recorder: the Pi chess clock says when a move is finished, the Mac reads that board from the camera.

Run on the Mac, from the vision folder:
    python3 -m boardvision.live --list-cameras                     # find the iPhone's camera number
    python3 -m boardvision.live --camera 1 --boards 3              # click corners, then play
    python3 -m boardvision.live --camera 1 --boards 3 --corners session/corners.json   # reuse corners
    python3 -m boardvision.live --clock none --camera 1 --boards 1 # no Pi: keyboard stands in for the clock

How it works (GENERATED design, 22 Dec):
- The Pi clock (chess_clock.py, 21 Oct chat) already publishes its state at /api/state, including how many
  moves each side has pressed. This program asks for it ten times a second. When a count goes up, that
  player has just pressed: their move is finished. Nothing on the Pi needs changing.
- A moment after the press it straightens that board's picture and reads which move was played
  (BoardTracker.press, the change reader tested on drawn video).
- If no legal move fits, or two fit equally, it stops all clocks (/api/pause), sounds an alarm and shows
  the likely moves, so a referee can fix it while the players are still there (D85).
- Every move is saved with the clock time left, as PGN ([%clk] comments), plus a picture of the board at
  each press (the straightened board only, so no faces: D84).

Keys in the window:
  1-4   choose which board the keys below act on (a flag chooses it for you)
  j k l pick suggestion 1, 2 or 3 as the move played
  g     look at the board again now (after a player has put a piece right)
  x     it was an illegal move: give that player a strike (two strikes and they are out, D85)
  z     take back the last move on that board
  p     pause or restart all clocks
  s     try again to find the starting position on boards not yet started
  f     full screen on or off (drag the window onto the projector first)
  v     switch between the referee view and big clocks for the room (in place of the Pi's own screen)
  Esc   save and quit
  With --clock none:  q/w e/r t/y u/i are White/Black presses for boards 1-4 (the clock's own keyboard map).
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import date

import chess
import chess.pgn
import cv2
import numpy as np

from .detect import BoardQuad, order_corners
from .tracker import SIZE, BoardTracker, TrackerConfig

POLL_S = 0.1
ALARM = "/System/Library/Sounds/Sosumi.aiff"   # ships with macOS
PRESS_KEYS = {ord("q"): (0, True), ord("w"): (0, False), ord("e"): (1, True), ord("r"): (1, False),
              ord("t"): (2, True), ord("y"): (2, False), ord("u"): (3, True), ord("i"): (3, False)}
PANEL_W = 440
# colour words for --colours, matched to bottle caps; any #rrggbb also works
COLOUR_WORDS = {"red": "#c62828", "blue": "#1565c0", "green": "#2e7d32", "yellow": "#f9a825", "orange": "#ef6c00",
                "purple": "#6a1b9a", "pink": "#d81b60", "teal": "#00897b", "white": "#e0e0e0", "black": "#424242",
                "gold": "#c9a227", "silver": "#9e9e9e"}


def colour_hex(word: str) -> str | None:
    w = word.strip().lower()
    if w in COLOUR_WORDS:
        return COLOUR_WORDS[w]
    if len(w) == 7 and w.startswith("#"):
        return w
    return None


# ---------------------------------------------------------------------------------------------------------
# The clock
# ---------------------------------------------------------------------------------------------------------
class ClockWatcher(threading.Thread):
    """Asks the Pi clock for its state and turns changes in the move counts into press events."""

    def __init__(self, base: str, events: queue.Queue):
        super().__init__(daemon=True)
        self.base = base.rstrip("/")
        self.events = events
        self.stop = threading.Event()
        self.latest: dict | None = None
        self.ok = False
        self.error = "not connected yet"
        self._last: list | None = None

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                with urllib.request.urlopen(self.base + "/api/state", timeout=1.5) as r:
                    state = json.load(r)
                self.latest, self.ok = state, True
                self._compare(state.get("boards", []))
            except Exception as e:   # the Pi rebooting or WiFi dropping must not stop the recording
                self.ok, self.error = False, str(e)[:80]
            time.sleep(POLL_S)

    def _compare(self, boards: list) -> None:
        now = time.monotonic()
        last, self._last = self._last, boards
        if last is None:
            return
        for i, (a, b) in enumerate(zip(last, boards)):
            times = {"white": b.get("white"), "black": b.get("black")}
            if "moves_w" in b:
                dw = b["moves_w"] - a.get("moves_w", 0)
                db = b["moves_b"] - a.get("moves_b", 0)
                if dw < 0 or db < 0 or (b.get("state") == "idle" and a.get("state") != "idle"):
                    self.events.put(("reset", i, now))
                    continue
                presses = [True] * dw + [False] * db
                if dw and db and b.get("active") == "B":
                    presses.reverse()     # Black's clock is running, so White pressed last
            else:
                # an older clock without move counts: a change of whose clock runs means a press
                presses = []
                if a.get("state") == "running" and b.get("state") == "running" and a.get("active") != b.get("active"):
                    presses = [a.get("active") == "W"]
            for white in presses:
                self.events.put(("press", i, white, now, times, b.get("name")))

    def running(self) -> bool:
        return bool(self.latest) and any(b.get("state") == "running" for b in self.latest.get("boards", []))

    def toggle_pause(self) -> bool:
        try:
            req = urllib.request.Request(self.base + "/api/pause", data=b"{}", method="POST",
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=1.5).read()
            return True
        except Exception as e:
            self.error = f"pause failed: {e}"[:80]
            return False


def clk(text) -> str | None:
    """The clock's display time ('4:12', '0:04:12', '9.8') as PGN's H:MM:SS."""
    if not text:
        return None
    try:
        parts = [float(p) for p in str(text).split(":")]
    except ValueError:
        return None
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return f"{int(sec // 3600)}:{int(sec % 3600 // 60):02d}:{int(sec % 60):02d}"


# ---------------------------------------------------------------------------------------------------------
# Sound and speech (Mac only; elsewhere they stay quiet)
# ---------------------------------------------------------------------------------------------------------
def alarm() -> None:
    if sys.platform == "darwin" and os.path.exists(ALARM):
        for _ in range(3):
            subprocess.Popen(["afplay", ALARM])
            time.sleep(0.25)
    else:
        print("\a", end="", flush=True)


def say(text: str, on: bool) -> None:
    if on and sys.platform == "darwin":
        subprocess.Popen(["say", text])


# ---------------------------------------------------------------------------------------------------------
# One board
# ---------------------------------------------------------------------------------------------------------
class Board:
    def __init__(self, n: int, quad: BoardQuad):
        self.n = n
        self.quad = quad
        self.label = f"Board {n + 1}"
        self.tr: BoardTracker | None = None
        self.problem = ""
        self.clocks: dict[int, str] = {}      # ply -> clock time left for the side that moved
        self.strikes = {True: 0, False: 0}    # White, Black
        self.flag = ""
        self.flag_white: bool | None = None
        self.pending_clock = None             # clock time at a flagged press, kept for the referee's chosen move
        self.game_no = 1
        self.presses = 0
        self.fixed_name = False               # True when named on the Mac (--names): the clock's name doesn't replace it
        self.colour = None                    # board colour from --colours, e.g. its bottle cap

    def start(self, frame: np.ndarray, t: float) -> None:
        tr = BoardTracker(cfg=TrackerConfig(mode="change"))
        try:
            tr.start(self.quad.warp(frame, SIZE), t)
        except ValueError as e:
            self.problem = f"can't see the starting position ({e})"[:90]
            return
        self.tr, self.problem = tr, ""

    def pgn(self, event: str) -> str:
        game = chess.pgn.Game()
        game.headers.update({"Event": event, "Date": date.today().strftime("%Y.%m.%d"), "Round": str(self.game_no),
                             "White": f"{self.label} White", "Black": f"{self.label} Black"})
        node = game
        tr = self.tr
        for ev in (tr.moves if tr else []):
            node = node.add_variation(chess.Move.from_uci(ev.uci))
            bits = []
            if self.clocks.get(ev.ply):
                bits.append(f"[%clk {self.clocks[ev.ply]}]")
            if ev.flags:
                bits.append("; ".join(ev.flags))
            node.comment = " ".join(bits)
        game.headers["Result"] = tr.board.result() if tr and tr.board.is_game_over() else "*"
        return str(game)


# ---------------------------------------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------------------------------------
def text(img, s, xy, scale=0.55, colour=(235, 235, 235), thick=1, backing=True):
    """Text on a dark box, so it reads over the camera picture (an outline renders unevenly in some OpenCV builds)."""
    (tw, th), base = cv2.getTextSize(s, cv2.FONT_HERSHEY_SIMPLEX, scale, thick)
    x, y = xy
    if backing:
        cv2.rectangle(img, (x - 4, y - th - 5), (x + tw + 4, y + base + 3), (0, 0, 0), -1)
    cv2.putText(img, s, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, colour, thick, cv2.LINE_AA)


def wrap(s: str, width: int, scale: float) -> list[str]:
    lines, cur = [], ""
    for word in s.split():
        trial = (cur + " " + word).strip()
        if cur and cv2.getTextSize(trial, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)[0][0] > width:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    return lines + ([cur] if cur else [])


def mini_board(board: chess.Board, size: int) -> np.ndarray:
    """What the program believes is on the board, White at the bottom, so a referee can compare at a glance."""
    sq = size // 8
    img = np.zeros((sq * 8, sq * 8, 3), np.uint8)
    for r in range(8):
        for f in range(8):
            light = (r + f) % 2 == 0
            img[r * sq:(r + 1) * sq, f * sq:(f + 1) * sq] = (200, 225, 235) if light else (90, 130, 165)
            p = board.piece_at(chess.square(f, 7 - r))
            if p:
                c = (sq * f + sq // 2, sq * r + sq // 2)
                cv2.circle(img, c, int(sq * 0.4), (250, 250, 250) if p.color else (25, 25, 25), -1, cv2.LINE_AA)
                cv2.circle(img, c, int(sq * 0.4), (60, 60, 60), 1, cv2.LINE_AA)
                letter = p.symbol().upper()
                (tw, th), _ = cv2.getTextSize(letter, cv2.FONT_HERSHEY_SIMPLEX, sq / 50, 1)
                cv2.putText(img, letter, (c[0] - tw // 2, c[1] + th // 2), cv2.FONT_HERSHEY_SIMPLEX, sq / 50,
                            (20, 20, 20) if p.color else (240, 240, 240), 1, cv2.LINE_AA)
    return img


def side_colour(cb: dict | None, side: str):
    """Colour for one side's time, as the Pi's screen shows it: green running, amber paused, red out of time."""
    if not cb:
        return (170, 170, 170)
    if cb.get("state") == "flagged" and cb.get("loser") == side:
        return (60, 60, 235)
    if cb.get("active") == side and cb.get("state") == "running":
        return (90, 210, 90)
    if cb.get("active") == side and cb.get("state") == "paused":
        return (40, 170, 240)
    return (215, 215, 215)


def flag_bar(width: int, banner: str) -> np.ndarray:
    # a strip above the picture for flags: red with instructions when a board needs a referee
    bar = np.full((64, width, 3), (0, 0, 170) if banner else (24, 24, 24), np.uint8)
    for k, line in enumerate(wrap(banner or "Recording. Flags appear here.", width - 24, 0.6)[:2]):
        text(bar, line, (12, 26 + 26 * k), 0.6, (255, 255, 255) if banner else (150, 150, 150), backing=False)
    return bar


def clock_view(boards: list[Board], clock: dict | None, banner: str, size=(1920, 1080)) -> np.ndarray:
    """The players' clock screen (key v), in place of the Pi's own screen: drawn like the Pi's (clockface.py)."""
    if clock and clock.get("boards"):
        # names and colours set on the Mac (--names, --colours) win over the clock's own
        clock = dict(clock, boards=[dict(cb) for cb in clock["boards"]])
        for b, cb in zip(boards, clock["boards"]):
            if b.fixed_name:
                cb["name"] = b.label
            if b.colour:
                cb["color"] = b.colour
    extras = []
    for b in boards:
        last = ""
        if b.tr and b.tr.moves:
            ev = b.tr.moves[-1]
            last = f"{(ev.ply + 1) // 2}{'.' if ev.ply % 2 else '...'} {ev.san}"
        extras.append({"last": last, "check": bool(b.flag)})
    try:
        from .clockface import draw_clocks
        return draw_clocks(clock, extras, banner, size)
    except ImportError:            # Pillow not installed: a plainer version, with a note
        return plain_clock_view(boards, clock, banner or "Install Pillow for the full clock design: "
                                "python3 -m pip install --user --only-binary=:all: pillow", (size[0], size[1] - 64))


def plain_clock_view(boards: list[Board], clock: dict | None, banner: str, size=(1920, 1016)) -> np.ndarray:
    """Big clocks drawn with OpenCV alone, one row per board."""
    w, h = size
    img = np.full((h, w, 3), 18, np.uint8)
    cbs = (clock or {}).get("boards", [])
    if not cbs:
        text(img, "No clock connected", (40, h // 2), 1.6, (60, 60, 235), 3, backing=False)
        return np.vstack([flag_bar(w, banner), img])
    row = h // max(1, len(boards))
    big = min(4.0, row / 48)
    for k, b in enumerate(boards):
        cb = cbs[k] if k < len(cbs) else None
        y0 = k * row
        cv2.line(img, (0, y0), (w, y0), (60, 60, 60), 1)
        name = (cb or {}).get("label") or b.label
        text(img, f"{b.n + 1}. {name}", (40, y0 + int(row * 0.30)), min(1.4, big / 2.6), (0, 220, 255), 2, backing=False)
        last = b.tr.moves[-1].san if b.tr and b.tr.moves else ""
        if last:
            num = (b.tr.moves[-1].ply + 1) // 2
            text(img, f"last move {num}{'.' if b.tr.moves[-1].ply % 2 else '...'} {last}",
                 (40, y0 + int(row * 0.62)), min(1.0, big / 3.6), (190, 190, 190), 1, backing=False)
        if b.flag:
            text(img, "CHECK THE MOVE", (40, y0 + int(row * 0.85)), min(1.0, big / 3.6), (60, 60, 235), 2, backing=False)
        for j, (side, word) in enumerate((("W", "White"), ("B", "Black"))):
            t = (cb or {}).get("white" if side == "W" else "black", "--:--")
            x = int(w * (0.42 + 0.30 * j))
            col = side_colour(cb, side)
            text(img, word, (x, y0 + int(row * 0.22)), min(1.0, big / 3.6), (150, 150, 150), 1, backing=False)
            text(img, str(t), (x, y0 + int(row * 0.78)), big, col, max(2, int(big * 2)), backing=False)
    return np.vstack([flag_bar(w, banner), img])


def render(frame, boards: list[Board], focus: int, status: str, banner: str, clock: dict | None = None) -> np.ndarray:
    h, w = frame.shape[:2]
    scale = 1280 / w
    view = frame.copy()
    for b in boards:
        pts = b.quad.corners.astype(int).reshape(-1, 1, 2)
        colour = (0, 0, 255) if b.flag else ((0, 220, 0) if b.tr else (0, 200, 255))
        cv2.polylines(view, [pts], True, colour, max(2, int(3 / scale)), cv2.LINE_AA)
        x, y = b.quad.corners[0].astype(int)
        last = b.tr.moves[-1].san if b.tr and b.tr.moves else ""
        text(view, f"{b.n + 1}  {last}", (x, max(y - 12, 30)), 1.0 / scale, (0, 255, 255), max(2, int(2 / scale)))
    view = cv2.resize(view, (1280, int(h * scale)))
    vh = view.shape[0]
    panel = np.full((vh, PANEL_W, 3), 32, np.uint8)
    row = max(150, min(240, vh // max(1, len(boards))))
    for k, b in enumerate(boards):
        y0 = k * row
        if y0 + row > vh:
            break
        if k == focus:
            cv2.rectangle(panel, (2, y0 + 2), (PANEL_W - 3, y0 + row - 3), (0, 200, 255), 2)
        mb = mini_board(b.tr.board if b.tr else chess.Board(), row - 24)
        panel[y0 + 12:y0 + 12 + mb.shape[0], 10:10 + mb.shape[1]] = mb
        x = 22 + mb.shape[1]
        name_colour = (0, 220, 255)
        if b.colour:      # the board's own colour (its bottle cap), lightened a little to read on the dark panel
            r, g, bl = (int(b.colour[j:j + 2], 16) for j in (1, 3, 5))
            name_colour = (min(255, bl + 60), min(255, g + 60), min(255, r + 60))
        text(panel, f"{b.n + 1}. {b.label}", (x, y0 + 30), 0.6, name_colour)
        if b.problem:
            text(panel, b.problem[:34], (x, y0 + 56), 0.45, (80, 80, 255))
            text(panel, b.problem[34:68], (x, y0 + 76), 0.45, (80, 80, 255))
            continue
        cbs = (clock or {}).get("boards", [])
        cb = cbs[k] if k < len(cbs) else None
        if cb:
            text(panel, f"W {cb.get('white', '')}", (x, y0 + 56), 0.6, side_colour(cb, "W"))
            text(panel, f"B {cb.get('black', '')}", (x + 100, y0 + 56), 0.6, side_colour(cb, "B"))
        moves = b.tr.moves if b.tr else []
        tail = moves[-5:] if cb else moves[-6:]
        top_y = y0 + (82 if cb else 56)
        for j, ev in enumerate(tail):
            num = (ev.ply + 1) // 2
            s = f"{num}{'.' if ev.ply % 2 else '...'} {ev.san}"
            if b.clocks.get(ev.ply):
                s += f"  {b.clocks[ev.ply]}"
            text(panel, s, (x, top_y + 20 * j), 0.5)
        sw, sb = b.strikes[True], b.strikes[False]
        if sw or sb:
            text(panel, f"strikes W {sw}  B {sb}", (x, y0 + row - 14), 0.5, (80, 160, 255))
    out = np.hstack([view, panel])
    text(out, status, (12, out.shape[0] - 14), 0.55)
    return np.vstack([flag_bar(out.shape[1], banner), out])


# ---------------------------------------------------------------------------------------------------------
# Corners
# ---------------------------------------------------------------------------------------------------------
def click_corners(frame: np.ndarray, n: int) -> list:
    """Click the four corners of each board's 8x8 squares (inside the border), in any order."""
    win = "Click 4 corners of each board's squares - z undo, Enter when done"
    pts: list = []
    cv2.namedWindow(win, cv2.WINDOW_NORMAL)
    scale = min(1.0, 1400 / frame.shape[1])
    cv2.resizeWindow(win, int(frame.shape[1] * scale), int(frame.shape[0] * scale))

    def on_mouse(event, x, y, flags, param):
        if event == cv2.EVENT_LBUTTONDOWN and len(pts) < 4 * n:
            pts.append((x, y))
    cv2.setMouseCallback(win, on_mouse)
    while True:
        img = frame.copy()
        for k, p in enumerate(pts):
            cv2.circle(img, p, 8, (0, 255, 255), -1)
            text(img, str(k // 4 + 1), (p[0] + 10, p[1] - 10), 1.0, (0, 255, 255), 2)
        for k in range(len(pts) // 4):
            q = order_corners(np.float32(pts[4 * k:4 * k + 4])).astype(int).reshape(-1, 1, 2)
            cv2.polylines(img, [q], True, (0, 220, 0), 3)
        left = 4 * n - len(pts)
        text(img, f"Board {len(pts) // 4 + 1}: click corner {len(pts) % 4 + 1} of 4" if left else "Done: press Enter",
             (20, 50), 1.2, (0, 255, 255), 2)
        cv2.imshow(win, img)
        key = cv2.waitKey(30) & 0xFF
        if key == ord("z") and pts:
            pts.pop()
        elif key in (13, 10) and not left:
            break
        elif key == 27:
            sys.exit("Stopped before the corners were set.")
    cv2.destroyWindow(win)
    return [[list(map(float, p)) for p in pts[4 * k:4 * k + 4]] for k in range(n)]


def list_cameras(out: str) -> None:
    os.makedirs(out, exist_ok=True)
    api = cv2.CAP_AVFOUNDATION if sys.platform == "darwin" else cv2.CAP_ANY
    for i in range(5):
        cap = cv2.VideoCapture(i, api)
        ok, frame = cap.read() if cap.isOpened() else (False, None)
        if ok:
            path = os.path.join(out, f"camera{i}.jpg")
            cv2.imwrite(path, frame)
            print(f"camera {i}: {frame.shape[1]}x{frame.shape[0]}  picture saved as {path}")
        else:
            print(f"camera {i}: nothing")
        cap.release()


# ---------------------------------------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Record games: the Pi clock says when, the camera says what.")
    ap.add_argument("--clock", default="http://chessclock.local:8080", help="the Pi clock's address, or 'none'")
    ap.add_argument("--camera", type=int, default=0, help="camera number (see --list-cameras)")
    ap.add_argument("--video", help="read a video file instead of a camera (for testing)")
    ap.add_argument("--boards", type=int, default=1, help="how many boards the camera sees (1-4)")
    ap.add_argument("--corners", help="corners.json from an earlier session")
    ap.add_argument("--out", default="session", help="folder for PGN files, press log and board pictures")
    ap.add_argument("--delay", type=float, default=0.3, help="seconds after a press before reading the board")
    ap.add_argument("--no-alarm", action="store_true", help="flag quietly: don't stop the clocks or sound the alarm")
    ap.add_argument("--speak", action="store_true", help="say each move out loud (Mac)")
    ap.add_argument("--event", default="Board vision run-through")
    ap.add_argument("--names", help='board names in clock order, e.g. "Dark Star,Non Filtrato"')
    ap.add_argument("--colours", help='board colours in clock order, words or #rrggbb, e.g. "red,blue"')
    ap.add_argument("--headless", action="store_true", help="no window (for tests)")
    ap.add_argument("--realtime", action="store_true", help="play a --video at its real speed")
    ap.add_argument("--max-seconds", type=float, default=0)
    ap.add_argument("--list-cameras", action="store_true")
    a = ap.parse_args(argv)

    if a.list_cameras:
        list_cameras(a.out)
        return
    os.makedirs(os.path.join(a.out, "snaps"), exist_ok=True)

    if a.video:
        cap = cv2.VideoCapture(a.video)
    else:
        cap = cv2.VideoCapture(a.camera, cv2.CAP_AVFOUNDATION if sys.platform == "darwin" else cv2.CAP_ANY)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    ok, frame = cap.read()
    if not ok:
        sys.exit("No picture from the camera. Try --list-cameras, and allow Terminal to use the camera "
                 "(System Settings > Privacy & Security > Camera).")
    print(f"Camera picture {frame.shape[1]}x{frame.shape[0]}")

    if a.corners:
        corners = json.load(open(a.corners))[: a.boards]
    elif a.headless:
        sys.exit("--headless needs --corners")
    else:
        corners = click_corners(frame, a.boards)
    json.dump(corners, open(os.path.join(a.out, "corners.json"), "w"))
    boards = [Board(i, BoardQuad(order_corners(np.float32(c)), 0.0)) for i, c in enumerate(corners)]
    for b, name in zip(boards, (a.names or "").split(",") if a.names else []):
        if name.strip():
            b.label, b.fixed_name = name.strip()[:24], True
    for b, word in zip(boards, (a.colours or "").split(",") if a.colours else []):
        b.colour = colour_hex(word)
        if word.strip() and not b.colour:
            print(f"Colour '{word.strip()}' not recognised: use a word like red or blue, or #rrggbb")
    for b in boards:
        b.start(frame, 0.0)
        print(f"Board {b.n + 1}: " + (b.problem or f"starting position found (fit {b.tr.cal.fit:.2f})"))

    events: queue.Queue = queue.Queue()
    watcher = None
    if a.clock.lower() != "none":
        watcher = ClockWatcher(a.clock, events)
        watcher.start()
    log = open(os.path.join(a.out, "presses.jsonl"), "a")
    pending: list = []         # (due time, event)
    focus, banner = 0, ""
    big_clocks = False      # v: big clocks for the room, in place of the Pi's own screen
    paused_by_us = False
    t_start = time.monotonic()
    n = 0
    win = "Board vision - referee"
    if not a.headless:
        cv2.namedWindow(win, cv2.WINDOW_NORMAL)

    def now() -> float:
        return n / fps if a.video else time.monotonic() - t_start

    def save() -> None:
        for b in boards:
            if b.tr:
                with open(os.path.join(a.out, f"board{b.n + 1}-game{b.game_no}.pgn"), "w") as f:
                    f.write(b.pgn(a.event) + "\n")

    def raise_flag(b: Board, msg: str, white: bool | None) -> None:
        nonlocal focus, banner, paused_by_us
        b.flag, b.flag_white, focus = msg, white, b.n
        sugg = "  ".join(f"{k}: {' '.join(b.tr.board.san(m) if i == 0 else '+' + m.uci() for i, m in enumerate(mv))}"
                         for k, (_, mv) in zip("jkl", b.tr.candidates)) if b.tr and b.tr.candidates else ""
        banner = f"Board {b.n + 1}: {msg}.  {sugg}  |  g look again  x illegal (strike)  z undo  p restart clocks"
        print("FLAG", banner)
        if not a.no_alarm:
            if watcher and watcher.running() and watcher.toggle_pause():
                paused_by_us = True
            alarm()
        say(f"Board {b.n + 1}, check the move", a.speak)

    def clear_flag(b: Board) -> None:
        nonlocal banner
        b.flag, b.flag_white = "", None
        if not any(x.flag for x in boards):
            banner = ""

    def handle_press(ev, frame) -> None:
        _, i, white, t_mac, times, label = ev
        if i >= len(boards):
            return
        b = boards[i]
        if label and not b.fixed_name:
            b.label = label
        rec = {"t": round(now(), 2), "board": i + 1, "side": "white" if white else "black",
               "clock": times.get("white" if white else "black")}
        if not b.tr:
            rec["result"] = "board not started"
        else:
            top = b.quad.warp(frame, SIZE)
            notes_before = len(b.tr.notes)
            mv = b.tr.press(top, now(), white)
            new_notes = b.tr.notes[notes_before:]
            b.presses += 1
            snap = f"b{i + 1}-g{b.game_no}-press{b.presses:03d}.jpg"
            cv2.imwrite(os.path.join(a.out, "snaps", snap), top)
            rec["picture"] = snap
            if mv:
                if clk(rec["clock"]):
                    b.clocks[mv.ply] = clk(rec["clock"])
                rec["move"] = mv.san
                if b.flag:
                    clear_flag(b)
                say(mv.san.replace("x", " takes ").replace("+", " check"), a.speak)
                print(f"board {i + 1}  {(mv.ply + 1) // 2}{'.' if mv.ply % 2 else '...'} {mv.san}  [{rec['clock']}]")
            flags = [x.split("FLAG ", 1)[1] for x in new_notes if "FLAG" in x]
            if flags:
                rec["flags"] = flags
                if not mv:
                    raise_flag(b, flags[-1].split(":")[0], white)
                    b.pending_clock = rec["clock"]
        log.write(json.dumps(rec) + "\n")
        log.flush()

    try:
        while True:
            if n > 0:
                ok, frame = cap.read()
                if not ok:
                    break
            n += 1
            if a.video and a.realtime:
                lag = t_start + n / fps - time.monotonic()
                if lag > 0:
                    time.sleep(lag)
            t = now()
            if a.max_seconds and t > a.max_seconds:
                break
            while not events.empty():
                ev = events.get()
                if ev[0] == "reset":
                    b = boards[ev[1]] if ev[1] < len(boards) else None
                    if b and (not b.tr or b.tr.moves):
                        if b.tr:
                            save()
                            b.game_no += 1
                        b.clocks, b.strikes, b.presses = {}, {True: 0, False: 0}, 0
                        clear_flag(b)
                        b.start(frame, t)     # the reset board should now hold a fresh starting position
                        print(f"board {b.n + 1}: clock reset, game {b.game_no}: " + (b.problem or "starting position found"))
                    continue
                pending.append((t + a.delay, ev))
            for item in [p for p in pending if p[0] <= t]:
                pending.remove(item)
                handle_press(item[1], frame)
                save()

            key = -1
            if not a.headless:
                ok_clock = "no clock (keyboard presses)" if not watcher else (
                    "clock connected" if watcher.ok else f"clock NOT connected: {watcher.error}")
                latest = watcher.latest if watcher else None
                if big_clocks:
                    cv2.imshow(win, clock_view(boards, latest, banner))
                else:
                    cv2.imshow(win, render(frame, boards, focus, f"{ok_clock}   |   {a.out}", banner, latest))
                key = cv2.waitKey(1) & 0xFF
            if key == 255 or key == -1:
                continue
            if key == 27:
                break
            if not watcher and key in PRESS_KEYS:
                i, white = PRESS_KEYS[key]
                events.put(("press", i, white, time.monotonic(), {}, None))
            elif ord("1") <= key <= ord("4") and key - ord("1") < len(boards):
                focus = key - ord("1")
            elif key == ord("p") and watcher:
                watcher.toggle_pause()
                paused_by_us = False
            elif key == ord("v"):
                big_clocks = not big_clocks
            elif key == ord("f"):
                full = cv2.getWindowProperty(win, cv2.WND_PROP_FULLSCREEN) == cv2.WINDOW_FULLSCREEN
                cv2.setWindowProperty(win, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_NORMAL if full else cv2.WINDOW_FULLSCREEN)
            elif key == ord("s"):
                for b in boards:
                    if not b.tr:
                        b.start(frame, t)
            else:
                b = boards[focus]
                if not b.tr:
                    continue
                if key in (ord("j"), ord("k"), ord("l")) and b.tr.candidates:
                    k = "jkl".index(chr(key))
                    if k < len(b.tr.candidates):
                        mv = b.tr.accept(b.tr.candidates[k][1], b.quad.warp(frame, SIZE), t)
                        if mv and clk(b.pending_clock):
                            b.clocks[mv.ply] = clk(b.pending_clock)
                        clear_flag(b)
                        save()
                elif key == ord("g"):
                    white = b.tr.board.turn == chess.WHITE
                    handle_press(("press", b.n, white, time.monotonic(), {}, b.label), frame)
                    save()
                elif key == ord("x") and b.flag_white is not None:
                    b.strikes[b.flag_white] += 1
                    who = "White" if b.flag_white else "Black"
                    if b.strikes[b.flag_white] >= 2:
                        banner = f"Board {b.n + 1}: {who} has made two illegal moves and is OUT (D85)"
                        alarm()
                        say(f"Board {b.n + 1}, {who} is out", a.speak)
                    else:
                        banner = (f"Board {b.n + 1}: strike 1 for {who}. Put the move right, then press g. "
                                  f"p restarts the clocks.")
                    b.tr.notes.append(f"{t:.1f}s strike {b.strikes[b.flag_white]} for {who} (illegal move)")
                elif key == ord("z"):
                    took = b.tr.undo(t)
                    if took:
                        print(f"board {b.n + 1}: took back {took}")
                        save()
    finally:
        save()
        log.close()
        cap.release()
        if watcher:
            watcher.stop.set()
        if not a.headless:
            cv2.destroyAllWindows()
        for b in boards:
            if b.tr:
                print(f"Board {b.n + 1}: {len(b.tr.moves)} moves saved to {a.out}/board{b.n + 1}-game{b.game_no}.pgn")


if __name__ == "__main__":
    main()
