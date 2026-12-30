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
import socket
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
from . import photovote

RESULT_PAUSE = 8.0     # seconds a finished game's result stays on its board before the next game is set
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

    def __init__(self, base: str, events: queue.Queue, offset: int = 0):
        super().__init__(daemon=True)
        self.base = base.rstrip("/")
        self.events = events
        self.offset = offset          # this Pi's first board number among all the Pis (0, 4, 8)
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
                if "resets" in b:
                    # A newer clock counts its resets, so a count going down without a reset is a press the
                    # clock undid (both buttons pressed: the first one wasn't a move), not a new game.
                    if b["resets"] != a.get("resets"):
                        self.events.put(("reset", i + self.offset, now))
                        continue
                    if dw < 0 or db < 0:
                        self.events.put(("unpress", i + self.offset, now))
                        continue
                elif dw < 0 or db < 0 or (b.get("state") == "idle" and a.get("state") != "idle"):
                    self.events.put(("reset", i + self.offset, now))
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
                self.events.put(("press", i + self.offset, white, now, times, b.get("name")))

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


class _StopAll:
    def __init__(self, parts):
        self.parts = parts

    def set(self):
        for p in self.parts:
            p.stop.set()


class MultiClock:
    """Several Pi clocks seen as one (David, 30 Dec: "a Pi and clocks for 4 boards, maybe 2 or 3 times, that all
    feed centrally into the Mac"). Board k of the second Pi is board 4 + k here, of the third 8 + k."""

    def __init__(self, bases: list[str], events: queue.Queue):
        self.parts = [ClockWatcher(b, events, offset=4 * k) for k, b in enumerate(bases)]
        self.base = self.parts[0].base
        self.stop = _StopAll(self.parts)

    def start(self) -> None:
        for p in self.parts:
            p.start()

    @property
    def latest(self) -> dict | None:
        if not any(p.latest for p in self.parts):
            return None
        first = next(p.latest for p in self.parts if p.latest)
        merged = {k: v for k, v in first.items() if k not in ("boards", "count")}
        boards, count = [], 0
        for k, p in enumerate(self.parts):
            got = list((p.latest or {}).get("boards", []))[:4]
            got += [{"name": f"Board {4 * k + j + 1}", "state": "absent"} for j in range(len(got), 4)]
            boards += got
            if p.latest:
                count = 4 * k + int(p.latest.get("count", 0))
        if len(self.parts) == 1:
            boards = boards[:len(first.get("boards", []))]
        merged.update(boards=boards, count=count)
        return merged

    @property
    def ok(self) -> bool:
        return all(p.ok for p in self.parts)

    @property
    def error(self) -> str:
        return "; ".join(f"clock {k + 1}: {p.error}" for k, p in enumerate(self.parts) if not p.ok)

    def running(self, board: int | None = None) -> bool:
        parts = self.parts if board is None else [self.parts[board // 4]] if board // 4 < len(self.parts) else []
        return any(p.running() for p in parts)

    def toggle_pause(self, board: int | None = None) -> bool:
        """Pause or restart one Pi (the one with this board), or all of them."""
        if board is not None:
            return board // 4 < len(self.parts) and self.parts[board // 4].toggle_pause()
        return all([p.toggle_pause() for p in self.parts])

    def post_round(self, board: int, white: str, black: str, wm: float, bm: float, inc: int, event: str) -> bool:
        """Put a game's names and time control on one board of the right Pi (its /api/round), which resets it."""
        if board // 4 >= len(self.parts):
            return False
        body = {"boards": [{"board": board % 4, "white": white, "black": black, "white_minutes": wm,
                            "black_minutes": bm, "inc": [int(inc)] * 3, "event": event}]}
        try:
            req = urllib.request.Request(self.parts[board // 4].base + "/api/round", data=json.dumps(body).encode(),
                                         method="POST", headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=2).read()
            return True
        except Exception as e:
            self.parts[board // 4].error = f"couldn't set the next game: {e}"[:80]
            return False


class Checkin(threading.Thread):
    """Tells the clock every few seconds that this recorder is here, which cameras it has and what it is doing,
    so the clock's web page can show it and offer its cameras. An older clock without this simply says 404."""

    def __init__(self, base: str, info):
        super().__init__(daemon=True)
        self.base, self.info, self.stop = base.rstrip("/"), info, threading.Event()

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                req = urllib.request.Request(self.base + "/api/recorder", data=json.dumps(self.info()).encode(),
                                             method="POST", headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=1.5).read()
            except Exception:
                pass                # the clock rebooting, or an older clock: carry on recording regardless
            self.stop.wait(3.0)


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
        self.challenge = None                 # the "call your move" challenge (voice.py), on the --voice board only
        self.out_of_turn = True               # --out-of-turn: flag a player who moves twice
        self.players = ("", "")               # White and Black names when the Squeeze Clock sent a round
        self.round_event = ""
        self.voice_since = time.monotonic()   # calls heard after this moment belong to the next press
        self.collecting: list = []            # presses whose photos are still being taken
        self.backlog: list = []               # presses with photos, waiting their turn to be read
        self.referee = None                   # the press (or worry) waiting for the referee, if any
        self.game_id = None                   # the tournament game on this board
        self.result_text = ""
        self.final_result = None              # the tournament's result for this game, written into its PGN

    def start(self, frame: np.ndarray, t: float) -> None:
        tr = BoardTracker(cfg=TrackerConfig(mode="change", out_of_turn=self.out_of_turn))
        try:
            tr.start(self.quad.warp(frame, SIZE), t)
        except ValueError as e:
            self.problem = f"can't see the starting position ({e})"[:90]
            return
        self.tr, self.problem = tr, ""

    def pgn(self, event: str) -> str:
        game = chess.pgn.Game()
        game.headers.update({"Event": event, "Date": date.today().strftime("%Y.%m.%d"), "Round": str(self.game_no),
                             "White": self.players[0] or f"{self.label} White",
                             "Black": self.players[1] or f"{self.label} Black"})
        if self.round_event:
            game.headers["Event"] = f"{event} · {self.round_event}"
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
        game.headers["Result"] = self.final_result or (tr.board.result() if tr and tr.board.is_game_over() else "*")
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
        if b.challenge:
            ch = b.challenge
            colour = (80, 220, 80) if "RIGHT" in ch.line else (80, 80, 255) if "WRONG" in ch.line else (230, 230, 230)
            text(panel, f"calls  {ch.hearts()}", (x, y0 + row - 58), 0.5, (0, 220, 255))
            for j, part in enumerate(wrap(ch.line, PANEL_W - x - 12, 0.45)[:2]):
                text(panel, part, (x, y0 + row - 38 + 18 * j), 0.45, colour)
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


def first_frame(cap, seconds: float = 15.0):
    """Wait for the camera's first picture and return it (or None).

    Why: the iPhone (Continuity Camera) can take several seconds after the camera opens before it sends
    anything, so a single read() says "no picture" even though the camera is fine. snap.py showed this on
    David's Mac on 29 Dec: one read failed, waiting up to 15 s worked.
    """
    if not cap.isOpened():
        return None
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        ok, frame = cap.read()
        if ok and frame is not None:
            return frame
        time.sleep(0.2)
    return None


def list_cameras(out: str) -> None:
    os.makedirs(out, exist_ok=True)
    api = cv2.CAP_AVFOUNDATION if sys.platform == "darwin" else cv2.CAP_ANY
    for i in range(5):
        cap = cv2.VideoCapture(i, api)
        frame = first_frame(cap, 8.0)      # the iPhone can be slow to send its first picture
        if frame is not None:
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
    ap.add_argument("--photos", type=int, default=6,
                    help="photos taken after each press and voted on (1 = the old single photo)")
    ap.add_argument("--photo-gap", type=float, default=0.15, help="seconds between those photos")
    ap.add_argument("--tournament", default=None, metavar="NAME",
                    help="run a tournament (players, rounds, results) saved in tournaments/NAME; opens the hub")
    ap.add_argument("--hub", type=int, default=None, metavar="PORT",
                    help="serve the projector page (/) and the referee page (/referee) on this port (8090 with --tournament)")
    ap.add_argument("--out-of-turn", choices=["on", "off"], default=None,
                    help="flag a player who moves twice; if left out, the clock page's switch decides (on by default)")
    ap.add_argument("--busy-retries", type=int, default=None,
                    help="if no move can be read at a press (a hand or shadow in the way), look again this many times, 0.25 s "
                         "apart (8 if left out and the clock page's 'look again' switch is on, 0 if it is off)")
    ap.add_argument("--no-alarm", action="store_true", help="flag quietly: don't stop the clocks or sound the alarm")
    ap.add_argument("--speak", action="store_true", help="say each move out loud (Mac)")
    ap.add_argument("--event", default="Board vision run-through")
    ap.add_argument("--names", help='board names in clock order, e.g. "Dark Star,Non Filtrato"')
    ap.add_argument("--colours", help='board colours in clock order, words or #rrggbb, e.g. "red,blue"')
    ap.add_argument("--headless", action="store_true", help="no window (for tests)")
    ap.add_argument("--realtime", action="store_true", help="play a --video at its real speed")
    ap.add_argument("--max-seconds", type=float, default=0)
    ap.add_argument("--list-cameras", action="store_true")
    ap.add_argument("--voice", type=int, default=0, help="'call your move' challenge on this board number (needs --voice-model)")
    ap.add_argument("--voice-model", default="vosk-model-small-en-us-0.15", help="the unzipped Vosk speech model folder")
    ap.add_argument("--mic", default=None, help="microphone number (see python3 -m boardvision.voice --list-mics)")
    ap.add_argument("--lives", type=int, default=3, help="wrong calls allowed in the challenge")
    ap.add_argument("--clocks-screen", nargs="?", const=1440, type=int, default=None, metavar="X",
                    help="show the big clocks in their own full-screen window on the HDMI screen, which starts X "
                         "points to the right of the Mac's own screen (default 1440, a MacBook Air's width)")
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
    if a.video:
        ok, frame = cap.read()
        frame = frame if ok else None
    else:
        print(f"Waiting for camera {a.camera} to send a picture (up to 15 s)...")
        frame = first_frame(cap, 15.0)
    if frame is None:
        sys.exit("No picture from the camera. Try --list-cameras, and allow Terminal to use the camera "
                 "(System Settings > Privacy & Security > Camera). For the iPhone: unlocked then locked, "
                 "landscape, and showing in QuickTime > New Movie Recording.")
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
        b.out_of_turn = a.out_of_turn != "off"
        b.start(frame, 0.0)
        print(f"Board {b.n + 1}: " + (b.problem or f"starting position found (fit {b.tr.cal.fit:.2f})"))

    listener, voice_board, voice_fen = None, None, None
    voice_failed = ""

    def start_voice(board_no: int, must: bool) -> None:
        """Turn the 'call your move' check on for one board (from --voice, or the clock page's switch)."""
        nonlocal listener, voice_board, voice_failed
        if not 1 <= board_no <= len(boards):
            if must:
                sys.exit(f"--voice {board_no}: there are only {len(boards)} boards")
            voice_failed = f"voice: there is no board {board_no}"
            return
        from .voice import Challenge, Listener
        if listener is None:
            try:
                listener = Listener(a.voice_model, int(a.mic) if a.mic and a.mic.isdigit() else a.mic)
            except Exception as e:
                msg = (f"Couldn't load the speech model from {a.voice_model} ({e}). Download and unzip "
                       "vosk-model-small-en-us-0.15 into this folder, or give its path with --voice-model.")
                if must:
                    sys.exit(msg)
                print(msg)
                voice_failed = "voice: speech model not found"
                return
            listener.start()
        if voice_board is not boards[board_no - 1]:
            if voice_board:
                voice_board.challenge = None
            voice_board = boards[board_no - 1]
            voice_board.challenge = Challenge(a.lives)
            print(f"Voice check on board {board_no}: call each move out loud, then press the clock.")

    def stop_voice() -> None:
        nonlocal voice_board
        if voice_board:
            voice_board.challenge = None      # the microphone keeps listening but nothing is judged
            voice_board = None
            print("Voice check off")

    if a.voice:
        start_voice(a.voice, True)

    events: queue.Queue = queue.Queue()
    watcher = None
    if a.clock.lower() != "none":
        watcher = MultiClock([c.strip() for c in a.clock.split(",") if c.strip()], events)
        watcher.start()
    log = open(os.path.join(a.out, "presses.jsonl"), "a")
    pending: list = []         # (due time, event)
    last_watch = -1.0          # when the boards were last watched for a move out of turn
    focus, banner = 0, ""
    big_clocks = False      # v: big clocks for the room, in place of the Pi's own screen
    paused_by_us = False
    t_start = time.monotonic()
    n = 0
    win = "Board vision - referee"
    if not a.headless:
        cv2.namedWindow(win, cv2.WINDOW_NORMAL)
    cwin = "Clocks"
    last_clocks = -1.0
    clocks_open = False

    def open_clocks(x: int) -> None:
        # A second window for the players: moved onto the HDMI screen (macOS puts an extended screen to the
        # right of the Mac's own by default) and made full screen there, so the referee window stays on the Mac.
        nonlocal clocks_open
        if clocks_open or a.headless:
            return
        cv2.namedWindow(cwin, cv2.WINDOW_NORMAL)
        cv2.moveWindow(cwin, x + 40, 40)
        cv2.imshow(cwin, np.zeros((360, 640, 3), np.uint8))
        cv2.waitKey(1)
        cv2.setWindowProperty(cwin, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
        clocks_open = True

    def close_clocks() -> None:
        nonlocal clocks_open
        if clocks_open:
            cv2.destroyWindow(cwin)
            clocks_open = False

    if a.clocks_screen is not None:
        open_clocks(a.clocks_screen)

    # What is switched on right now. A word in the start command wins; otherwise the clock page's switches
    # decide (read from the Pi every second), so a referee can change them from a phone mid-session.
    on = {"out_of_turn": a.out_of_turn != "off", "retries": 8 if a.busy_retries is None else a.busy_retries,
          "alarm": not a.no_alarm, "record": True}
    rid = socket.gethostname().split(".")[0][:40] or "recorder"
    cur_cam = None if a.video else a.camera
    cameras = []
    if not a.video:
        cameras.append({"index": a.camera, "label": f"Camera {a.camera} (in use, {frame.shape[1]}x{frame.shape[0]})"})
        api = cv2.CAP_AVFOUNDATION if sys.platform == "darwin" else cv2.CAP_ANY
        for i in range(4):          # the others that open, so the clock page can offer them
            if i != a.camera:
                c = cv2.VideoCapture(i, api)
                if c.isOpened():
                    cameras.append({"index": i, "label": f"Camera {i}"})
                c.release()
    last_settings = -1.0

    def status_text() -> str:
        if not on["record"]:
            return "paused: the clock page chose another recorder"
        bits = [f"recording {len(boards)} board{'s' if len(boards) > 1 else ''}"]
        if cur_cam is not None:
            bits.append(f"camera {cur_cam}")
        if voice_board:
            bits.append(f"voice on board {voice_board.n + 1}")
        if voice_failed:
            bits.append(voice_failed)
        return ", ".join(bits)

    def switch_camera(c: int) -> None:
        """The clock page chose another camera: open it, have the corners clicked again, re-learn the boards."""
        nonlocal cap, cur_cam, frame
        print(f"The clock page chose camera {c}: opening it...")
        new = cv2.VideoCapture(c, cv2.CAP_AVFOUNDATION if sys.platform == "darwin" else cv2.CAP_ANY)
        f = first_frame(new, 15.0)
        if f is None:
            print(f"Camera {c} sent no picture: staying with camera {cur_cam}")
            new.release()
            cur_cam = c          # don't keep retrying; choose it again on the page to retry
            return
        cap.release()
        cap, cur_cam, frame = new, c, f
        corners = click_corners(frame, len(boards))
        json.dump(corners, open(os.path.join(a.out, "corners.json"), "w"))
        for b, cc in zip(boards, corners):
            b.quad = BoardQuad(order_corners(np.float32(cc)), 0.0)
            if b.tr:
                b.tr.start(b.quad.warp(frame, SIZE), now())      # same position, new view
            else:
                b.start(frame, now())
        for k, cam in enumerate(cameras):
            cam["label"] = f"Camera {cam['index']}" + (f" (in use, {f.shape[1]}x{f.shape[0]})" if cam["index"] == c else "")

    def apply_settings(state: dict) -> None:
        feats, sel = state.get("features"), state.get("selection") or {}
        for b, cb in zip(boards, state.get("boards", [])):     # player names from the Squeeze Clock, for the games
            b.players = (str(cb.get("white_player") or ""), str(cb.get("black_player") or ""))
            b.round_event = str(cb.get("event") or "")
        if feats:
            if a.out_of_turn is None:
                on["out_of_turn"] = bool(feats.get("out_of_turn", True))
                for b in boards:
                    b.out_of_turn = on["out_of_turn"]
                    if b.tr:
                        b.tr.cfg.out_of_turn = on["out_of_turn"]
            if a.busy_retries is None:
                on["retries"] = 8 if feats.get("relook", True) else 0
            if not a.no_alarm:
                on["alarm"] = bool(feats.get("alarm", True))
            if a.clocks_screen is None:
                if feats.get("clocks_screen"):
                    open_clocks(1440)
                else:
                    close_clocks()
            if not a.voice:
                if feats.get("voice") and not voice_failed:
                    start_voice(int(state.get("voice_board", 1)), False)
                elif not feats.get("voice"):
                    stop_voice()
        on["record"] = sel.get("recorder", "auto") in ("auto", rid)
        c = sel.get("camera")
        if isinstance(c, int) and c != cur_cam and not a.video and not a.headless and on["record"]:
            switch_camera(c)

    checkin = None
    if watcher:
        name = ("Mac " if sys.platform == "darwin" else "") + rid
        checkins = [Checkin(p.base, lambda: {"id": rid, "name": name, "cameras": cameras, "camera": cur_cam,
                                             "boards": len(boards), "status": status_text()}) for p in watcher.parts]
        for c in checkins:
            c.start()
        checkin = _StopAll(checkins)

    # ---------------- tournament hub (David, 30 Dec) ----------------
    tour, hub = None, None
    if a.tournament:
        from .tournament import Tournament
        tour = Tournament(a.tournament if os.sep in a.tournament else os.path.join("tournaments", a.tournament))
        os.makedirs(os.path.join(tour.folder, "games"), exist_ok=True)
        if a.hub is None:
            a.hub = 8090
    if a.hub:
        from .hub import Hub
        hub = Hub(a.hub)
        hub.start()
        print(f"Projector page: http://localhost:{a.hub}/   Referee page: http://localhost:{a.hub}/referee")
    ref_ids = [0]
    free_at: dict[int, float] = {}       # board -> when it may take the next game (the result stays up a moment)
    last_hub = last_tour = last_retry = -1.0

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
        if on["alarm"]:
            if watcher and watcher.running(b.n) and watcher.toggle_pause(b.n):
                paused_by_us = True
            alarm()
        say(f"Board {b.n + 1}, check the move", a.speak)

    def clear_flag(b: Board) -> None:
        nonlocal banner
        b.flag, b.flag_white = "", None
        if not any(x.flag for x in boards):
            banner = ""

    # ---------------- several photos per press, and the referee's queue (30 Dec) ----------------
    def slots() -> int:
        """How many boards the tournament can use: the camera's boards, or more if the clocks have more in play."""
        return max(len(boards), int(((watcher.latest or {}) if watcher else {}).get("count", 0) or 0))

    def jpeg(img) -> bytes:
        ok, buf = cv2.imencode(".jpg", cv2.resize(img, (320, 320)), [cv2.IMWRITE_JPEG_QUALITY, 80])
        return buf.tobytes() if ok else b""

    def collect(b: Board, frame, t: float) -> None:
        for it in list(b.collecting):
            if t < it["next"]:
                continue
            it["tops"].append(b.quad.warp(frame, SIZE))
            it["next"] = t + a.photo_gap
            if len(it["tops"]) < it["need"]:
                continue
            busy = sum(1 for top in it["tops"][-it["need"]:] if photovote.assess(b.tr, top)["kind"] == "busy")
            if busy * 2 >= it["need"] and len(it["tops"]) < it["limit"]:
                it["need"] += 2            # a hand still in the way in most photos: take a couple more
                continue
            b.collecting.remove(it)
            it["tops"] = it["tops"][-a.photos:]
            b.backlog.append(it)
            process_board(b, t)

    def process_board(b: Board, t: float) -> None:
        """Read waiting presses in order. One the photos can't settle goes to the referee and the rest wait,
        because each move is read against the position after the one before."""
        while b.backlog and b.referee is None and b.tr:
            it = b.backlog[0]
            d = photovote.decide(b.tr, it["tops"], it["white"])
            if "accept" in d:
                fen_before, plies_before = b.tr.board.fen(), len(b.tr.board.move_stack)
                mv = b.tr.accept([chess.Move.from_uci(u) for u in d["accept"]], it["tops"][d["frame"]], t, note="")
                it["rec"]["photos_agree"] = f"{d['agree']}/{d['of']}"
                b.backlog.pop(0)
                finish_item(b, it, mv, fen_before, plies_before)
            else:
                b.backlog.pop(0)
                to_referee(b, it, d["refer"], d["candidates"])

    def to_referee(b: Board, it: dict, reason: str, candidates: list) -> None:
        nonlocal banner, focus
        ref_ids[0] += 1
        it.update(id=f"r{ref_ids[0]}", reason=reason, candidates=candidates, since=time.strftime("%H:%M:%S"))
        b.referee = it
        if hub:
            hub.photos[it["id"]] = [jpeg(x) for x in it["tops"]]
            for old in list(hub.photos)[:-60]:
                hub.photos.pop(old, None)
        keys = "  ".join(f"{k}: {c['san']}" for k, c in zip("jkl", candidates))
        b.flag, b.flag_white, focus = "referee: " + reason, it["white"], b.n
        banner = (f"Board {b.n + 1}: {reason}. Clocks still running.  {keys}  |  n no move  x illegal (strike)"
                  + (f"  |  or the referee page" if hub else ""))
        print("REFEREE", banner)
        say(f"Board {b.n + 1}, referee please", a.speak)

    def finish_item(b: Board, it: dict, mv, fen_before: str, plies_before: int) -> None:
        """Everything that follows a move being recorded: the log, the photo, the voice check, the clock time,
        and the end of the game if it was mate."""
        rec, white, i = it["rec"], it["white"], b.n
        if b.challenge and listener and it.get("kind") == "press":
            heard, called = listener.take_call(b.voice_since, fen_before)
            b.voice_since = time.monotonic()
            one = mv is not None and len(b.tr.board.move_stack) == plies_before + 1
            rec["call"] = b.challenge.judge(white, heard, called, mv.uci if one else None, mv.san if one else None)
        b.presses += 1
        snap = f"b{i + 1}-g{b.game_no}-press{b.presses:03d}.jpg"
        cv2.imwrite(os.path.join(a.out, "snaps", snap), it["tops"][-1])
        rec["picture"] = snap
        if mv:
            if clk(rec.get("clock")):
                b.clocks[mv.ply] = clk(rec["clock"])
            rec["move"] = mv.san
            say(mv.san.replace("x", " takes ").replace("+", " check"), a.speak)
            print(f"board {i + 1}  {(mv.ply + 1) // 2}{'.' if mv.ply % 2 else '...'} {mv.san}  [{rec.get('clock')}]"
                  + (f"  ({rec['photos_agree']} photos)" if rec.get("photos_agree") else ""))
        log.write(json.dumps(rec) + "\n")
        log.flush()
        if tour and b.game_id and mv:
            bd = b.tr.board
            if bd.is_checkmate():
                record_result(b.game_id, "0-1" if bd.turn == chess.WHITE else "1-0", "checkmate", now())
            elif bd.is_stalemate():
                record_result(b.game_id, "1/2-1/2", "stalemate", now())
        save()

    def strike(b: Board, white: bool, t: float) -> None:
        nonlocal banner
        b.strikes[white] += 1
        who = "White" if white else "Black"
        b.tr.notes.append(f"{t:.1f}s strike {b.strikes[white]} for {who} (illegal move, confirmed by the referee)")
        if b.strikes[white] >= 2:
            banner = f"Board {b.n + 1}: {who} has made two illegal moves and loses the game (D85)"
            alarm()
            if tour and b.game_id:
                record_result(b.game_id, "0-1" if white else "1-0", "illegal moves", t)
        else:
            banner = (f"Board {b.n + 1}: strike 1 for {who}. Put the move right, play a legal move, press the clock "
                      f"or g, then p (or the clock) restarts the clocks.")

    def resolve(b: Board, choice: dict, t: float, frame) -> str:
        """The referee's answer for the press waiting on this board."""
        it = b.referee
        if it is None:
            return "Nothing waiting on that board"
        white = it["white"]
        if choice.get("illegal"):
            b.referee = None
            clear_flag(b)
            raise_flag(b, "illegal move confirmed by the referee", white)   # stops the clocks (D85)
            strike(b, white, t)
            b.backlog.clear()
            return f"Strike for {'White' if white else 'Black'}; clocks stopped"
        if choice.get("none"):
            b.referee = None
            clear_flag(b)
            it["rec"]["result"] = "no move: press ignored by the referee"
            log.write(json.dumps(it["rec"]) + "\n")
            log.flush()
            process_board(b, t)
            return "Press ignored"
        if it.get("kind") == "watch":
            b.referee = None
            clear_flag(b)
            return "Carry on"
        try:
            if choice.get("san"):
                moves = [b.tr.board.parse_san(choice["san"])]
            else:
                moves = [chess.Move.from_uci(u) for u in choice["moves"]]
                bd = b.tr.board.copy()
                for m in moves:
                    if m not in bd.legal_moves:
                        raise ValueError(m.uci())
                    bd.push(m)
        except (ValueError, KeyError) as e:
            return f"Not a legal move here ({e})"
        # record it against the photo that fits it best, so the next press is compared with a clean picture
        exp = b.tr._expected(moves)
        best = min(it["tops"], key=lambda top: b.tr._change_cost(b.tr._z(top, b.tr._ref), exp))
        fen_before, plies_before = b.tr.board.fen(), len(b.tr.board.move_stack)
        mv = b.tr.accept(moves, best, t, "confirmed by referee")
        b.referee = None
        clear_flag(b)
        finish_item(b, it, mv, fen_before, plies_before)
        process_board(b, t)
        return f"Board {b.n + 1}: {mv.san} recorded"

    def record_result(gid: int, result: str, how: str, t: float) -> str:
        g = tour.game(gid)
        if g["status"] == "done":
            return "That game already has a result"
        k = g["board"]
        b = boards[k] if k is not None and k < len(boards) else None
        moves, path = [], None
        wn, bn = tour.name(g["white"]), tour.name(g["black"])
        if b and b.game_id == gid:
            b.final_result = result
            b.players = (wn, bn)
            b.round_event = g["title"]
            moves = [ev.san for ev in b.tr.moves] if b.tr else []
            safe = lambda x: "".join(c for c in x if c.isalnum()) or "player"
            path = os.path.join(tour.folder, "games", f"{gid:03d}-{safe(wn)}-v-{safe(bn)}.pgn")
            with open(path, "w") as f:
                f.write(b.pgn(tour.data["name"]) + "\n")       # round_event adds the game's title
            b.result_text = {"1-0": f"{wn} won", "0-1": f"{bn} won"}.get(result, "Draw") + f" ({how})"
            b.game_id = None
        tour.record(gid, result, how, moves, path)
        if k is not None:
            free_at[k] = time.monotonic() + RESULT_PAUSE   # the result stays on the projector for a moment
        print(f"RESULT {wn} v {bn}: {result} ({how})")
        return f"{wn} v {bn}: {result} ({how}) saved"

    def tour_tick(t: float) -> None:
        if not tour or tour.data["stage"] in ("setup", "done"):
            return
        st = (watcher.latest or {}) if watcher else {}
        cbs = st.get("boards", [])
        for g in tour.playing():               # a flag on the clock ends the game
            cb = cbs[g["board"]] if g["board"] is not None and g["board"] < len(cbs) else {}
            if cb.get("state") == "flagged" and cb.get("loser") in ("W", "B"):
                record_result(g["id"], "0-1" if cb["loser"] == "W" else "1-0", "time", t)
        used = {g["board"] for g in tour.playing()}
        free = [k for k in range(slots()) if k not in used and time.monotonic() >= free_at.get(k, 0)]
        for g in tour.next_waiting():
            if not free:
                break
            k = free.pop(0)
            tour.assign(g["id"], k)
            if k < len(boards):
                bb = boards[k]
                bb.game_id, bb.result_text, bb.final_result = g["id"], "", None
                bb.players, bb.round_event = (tour.name(g["white"]), tour.name(g["black"])), g["title"]
            if watcher:      # the Pi shows the names and resets the board's clock for this game
                watcher.post_round(k, tour.name(g["white"]), tour.name(g["black"]), g["white_minutes"],
                                   g["black_minutes"], g["increment"], g["title"])
            print(f"Board {k + 1}: {tour.name(g['white'])} (White) v {tour.name(g['black'])} (Black), {g['title']}")

    def hub_state() -> None:
        st = (watcher.latest or {}) if watcher else {}
        cbs = st.get("boards", [])
        playing = {g["board"]: g for g in tour.playing()} if tour else {}
        out = []
        for k in range(slots()):
            b = boards[k] if k < len(boards) else None
            cb = cbs[k] if k < len(cbs) else {}
            g = playing.get(k)
            tr = b.tr if b else None
            last = None
            if tr and tr.board.move_stack:
                m = tr.board.peek()
                last = [chess.square_name(m.from_square), chess.square_name(m.to_square)]
            wn = (g and tour.name(g["white"])) or cb.get("white_player") or (b.players[0] if b else "")
            bn = (g and tour.name(g["black"])) or cb.get("black_player") or (b.players[1] if b else "")
            out.append({
                "n": k, "name": cb.get("name") or (b.label if b else f"Board {k + 1}"), "colour": cb.get("color"),
                "camera": bool(tr), "fen": tr.board.fen() if tr else None,
                "moves": [ev.san for ev in tr.moves] if tr else [],
                "first_ply": (tr.board.ply() - len(tr.board.move_stack)) if tr else 0, "last": last,
                "waiting": (len(b.collecting) + len(b.backlog) + (1 if b.referee and b.referee.get("kind") == "press" else 0)) if b else 0,
                "white_name": wn, "black_name": bn, "white_time": cb.get("white"), "black_time": cb.get("black"),
                "state": cb.get("state"), "active": cb.get("active"),
                "title": (g and g["title"]) or cb.get("event") or "", "game_id": g["id"] if g else None,
                "result": b.result_text if b else "", "problem": b.problem if b else ""})
        refs = []
        for b in boards:
            it = b.referee
            if not it:
                continue
            refs.append({"id": it["id"], "board": b.n, "board_name": out[b.n]["name"] if b.n < len(out) else b.label,
                         "kind": it.get("kind"), "side": "White" if it["white"] else "Black", "reason": it["reason"],
                         "candidates": it["candidates"], "since": it["since"],
                         "photos": [f"/photo/{it['id']}/{j}.jpg" for j in range(len(it["tops"]))],
                         "move_no": (len(b.tr.board.move_stack) // 2) + 1 if b.tr else "",
                         "white_name": out[b.n]["white_name"] if b.n < len(out) else "",
                         "black_name": out[b.n]["black_name"] if b.n < len(out) else ""})
        hub.state = {"boards": out, "referee": refs, "tournament": tour.summary() if tour else None}

    def handle_cmd(body: dict, t: float, frame) -> tuple[bool, str]:
        act = body.get("action")
        if act == "referee":
            b = next((x for x in boards if x.referee and x.referee["id"] == body.get("item")), None)
            if not b:
                return False, "That one has already been answered"
            msg = resolve(b, body, t, frame)
            return not msg.startswith("Not a legal"), msg
        if act in ("takeback", "look"):
            k = int(body.get("board", -1))
            if not 0 <= k < len(boards) or not boards[k].tr:
                return False, "No camera reading on that board"
            b = boards[k]
            if act == "takeback":
                took = b.tr.undo(t)
                save()
                return bool(took), f"Took back {took}" if took else "No move to take back"
            handle_press(("press", k, b.tr.board.turn == chess.WHITE, time.monotonic(), {}, b.label), frame)
            return True, "Looking again"
        if not tour:
            return False, "No tournament: start the recorder with --tournament NAME"
        if act == "setup":
            if str(body.get("name", "")).strip():
                tour.set_name(body["name"])
            tour.set_players(body.get("players", []))
            tour.set_times(body.get("times", {}), body.get("blindfold_final"))
            return True, f"{len(tour.data['players'])} players"
        if act == "start":
            tour.start()
            return True, f"Started: {len(tour.data['games'])} league games"
        if act == "result":
            return True, record_result(int(body["game"]), body["result"], body.get("how", "referee"), t)
        if act == "undo":
            msg = tour.undo()
            playing = {g["board"]: g["id"] for g in tour.playing()}
            for b in boards:
                b.game_id = playing.get(b.n)
            return True, msg
        return False, f"Unknown action {act}"

    def handle_press(ev, frame) -> None:
        _, i, white, t_mac, times, label = ev[:6]
        tries = ev[6] if len(ev) > 6 else 0
        if i >= len(boards):
            return
        b = boards[i]
        if not on["record"]:
            return                         # the clock page has another recorder (or none) doing the recording
        if label and not b.fixed_name:
            b.label = label
        rec = {"t": round(now(), 2), "board": i + 1, "side": "white" if white else "black",
               "clock": times.get("white" if white else "black")}
        if not b.tr:
            rec["result"] = "board not started"
        elif a.photos > 1:
            # Take several photos over the next second or so; they are voted on in the main loop (collect()).
            b.collecting.append({"ev": ev, "white": white, "rec": rec, "tops": [], "next": now(),
                                 "need": a.photos, "limit": 2 * a.photos, "kind": "press"})
            return
        else:
            top = b.quad.warp(frame, SIZE)
            notes_before = len(b.tr.notes)
            fen_before, plies_before = b.tr.board.fen(), len(b.tr.board.move_stack)
            mv = b.tr.press(top, now(), white)
            out_of_turn = any("out of turn" in x for x in b.tr.notes[notes_before:])
            if (mv is None and not out_of_turn and tries < on["retries"]
                    and len(b.tr.board.move_stack) == plies_before):
                # Nothing read yet. On 30 Dec a real press caught an arm, and its shadow, still over the board,
                # so look again shortly (busy_retries x 0.25 s, 2 s by default) before calling the referee.
                del b.tr.notes[notes_before:]
                pending.append((now() + 0.25, tuple(ev[:6]) + (tries + 1,)))
                return
            new_notes = b.tr.notes[notes_before:]
            if b.challenge and listener:
                # the call was made for the position before this move; the camera counts only if it read
                # exactly one move (a flag, or two moves read at once, goes to the referee)
                heard, called = listener.take_call(b.voice_since, fen_before)
                b.voice_since = time.monotonic()
                one = mv is not None and len(b.tr.board.move_stack) == plies_before + 1
                res = b.challenge.judge(white, heard, called, mv.uci if one else None, mv.san if one else None)
                rec["call"] = res
                print(f"board {i + 1}  call: {b.challenge.line}")
                if res["verdict"] in ("right", "wrong"):
                    say(res["verdict"], a.speak)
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
                    raise_flag(b, flags[-1] if "out of turn" in flags[-1] else flags[-1].split(":")[0],
                               (not white) if "out of turn" in flags[-1] else white)
                    b.pending_clock = rec["clock"]
        log.write(json.dumps(rec) + "\n")
        log.flush()

    misses = 0
    try:
        while True:
            if n > 0:
                ok, f = cap.read()
                if not ok or f is None:
                    if a.video:
                        break                    # end of the test video
                    misses += 1                  # a dropped frame now and then is normal over the iPhone's wireless link
                    if misses > 100:             # about 3 seconds with nothing: the camera has really stopped
                        print("The camera stopped sending pictures. Games so far are saved; restart to carry on.")
                        break
                    time.sleep(0.03)
                    continue
                misses, frame = 0, f
            n += 1
            if a.video and a.realtime:
                lag = t_start + n / fps - time.monotonic()
                if lag > 0:
                    time.sleep(lag)
            t = now()
            if a.max_seconds and t > a.max_seconds:
                break
            if listener and voice_board and voice_board.tr and voice_board.tr.board.fen() != voice_fen:
                voice_fen = voice_board.tr.board.fen()
                listener.set_position(voice_board.tr.board)   # listen only for the legal moves of the side to move
            if watcher and watcher.latest and time.monotonic() - last_settings >= 1.0:
                last_settings = time.monotonic()
                apply_settings(watcher.latest)
            if on["out_of_turn"] and on["record"] and t - last_watch >= 0.25:
                last_watch = t
                busy = {item[1][1] for item in pending}
                for b in boards:
                    if not b.tr or b.n in busy or b.collecting or b.backlog or b.referee:
                        continue
                    top = b.quad.warp(frame, SIZE)
                    if b.flag.startswith("out of turn"):
                        if b.tr.back_to_reference(top):       # the extra move has been taken back
                            clear_flag(b)
                            print(f"board {b.n + 1}: out-of-turn move taken back; press p to restart the clocks")
                        continue
                    if b.flag:
                        continue
                    note = b.tr.watch(top, t)
                    if note:
                        who_white = "White moved again" in note
                        msg = note.split("FLAG ", 1)[1]
                        log.write(json.dumps({"t": round(t, 2), "board": b.n + 1, "flags": [msg]}) + "\n")
                        log.flush()
                        if a.photos > 1:
                            # ask the referee, clocks running: only a confirmed illegal move stops them
                            to_referee(b, {"kind": "watch", "white": who_white, "tops": [top] * 3,
                                           "rec": {"t": round(t, 2), "board": b.n + 1}},
                                       msg.replace("out of turn: ", ""), [])
                        else:
                            raise_flag(b, msg, who_white)
            while not events.empty():
                ev = events.get()
                if ev[0] == "unpress":
                    # the clock undid that board's last press, so don't read the board for it
                    pending[:] = [p_ for p_ in pending if p_[1][1] != ev[1]]
                    continue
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
                # with several photos, start at once: photos with the hand still there are simply outvoted,
                # and waiting risks the opponent's reply already being on the board
                pending.append((t + (0.0 if a.photos > 1 else a.delay), ev))
            for item in [p for p in pending if p[0] <= t]:
                pending.remove(item)
                handle_press(item[1], frame)
                save()
            for b in boards:
                if b.collecting and b.tr:
                    collect(b, frame, t)
            if tour and time.monotonic() - last_tour >= 1.0:
                last_tour = time.monotonic()
                tour_tick(t)
            if time.monotonic() - last_retry >= 2.0:
                last_retry = time.monotonic()
                for b in boards:              # a board reset for the next game: wait for its pieces to be set up
                    if not b.tr and b.problem:
                        b.start(frame, t)
                        if b.tr:
                            print(f"board {b.n + 1}: starting position found")
            if hub:
                while not hub.cmds.empty():
                    body, reply = hub.cmds.get()
                    try:
                        reply.put(handle_cmd(body, t, frame))
                    except Exception as e:      # a bad request must never stop the recording
                        reply.put((False, f"{type(e).__name__}: {e}"))
                if time.monotonic() - last_hub >= 0.3:
                    last_hub = time.monotonic()
                    hub_state()

            key = -1
            if not a.headless:
                ok_clock = "no clock (keyboard presses)" if not watcher else (
                    "clock connected" if watcher.ok else f"clock NOT connected: {watcher.error}")
                latest = watcher.latest if watcher else None
                if clocks_open and time.monotonic() - last_clocks >= 0.25:
                    last_clocks = time.monotonic()          # 4 times a second is plenty for a clock face
                    cv2.imshow(cwin, clock_view(boards, latest, banner))
                if big_clocks:
                    cv2.imshow(win, clock_view(boards, latest, banner))
                else:
                    heard = "" if on["record"] else "   |   RECORDING PAUSED: the clock page chose another recorder"
                    if listener and voice_board:      # what the microphone is hearing right now, so a player can see it works
                        heard = f"   |   mic: {listener.error or listener.partial or 'listening'}"
                    cv2.imshow(win, render(frame, boards, focus, f"{ok_clock}{heard}   |   {a.out}", banner, latest))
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
                if b.referee and key in (ord("j"), ord("k"), ord("l"), ord("n"), ord("x")):
                    if key == ord("n"):
                        print(resolve(b, {"none": True}, t, frame))
                    elif key == ord("x"):
                        print(resolve(b, {"illegal": True}, t, frame))
                    else:
                        k = "jkl".index(chr(key))
                        if k < len(b.referee["candidates"]):
                            print(resolve(b, {"moves": b.referee["candidates"][k]["moves"]}, t, frame))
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
        # The video (or the session) ended while presses were still waiting for a re-look: settle each one
        # now with the last picture, as a last try, so it is logged (and flagged if nothing was read).
        for _, ev in sorted(pending, key=lambda p: p[0]):
            if frame is not None:
                handle_press(tuple(ev[:6]) + (10 ** 6,), frame)
        pending.clear()
        for b in boards:            # the video (or the session) ended mid-photos: read with what was taken
            for it in list(b.collecting):
                if len(it["tops"]) >= 2 and b.tr:
                    b.collecting.remove(it)
                    b.backlog.append(it)
                    process_board(b, now())
        save()
        log.close()
        cap.release()
        if watcher:
            watcher.stop.set()
        if checkin:
            checkin.set()
        if not a.headless:
            cv2.destroyAllWindows()
        for b in boards:
            if b.tr:
                print(f"Board {b.n + 1}: {len(b.tr.moves)} moves saved to {a.out}/board{b.n + 1}-game{b.game_no}.pgn")


if __name__ == "__main__":
    main()
