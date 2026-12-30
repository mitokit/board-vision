#!/usr/bin/env python3
"""
Chess clock for a Raspberry Pi: 1 to 4 games at once on one HDMI screen.

Buttons wire GPIO pin -> button -> GND (internal pull-ups, no resistors):
    Board 1: White GPIO17, Black GPIO27
    Board 2: White GPIO22, Black GPIO23
    Board 3: White GPIO24, Black GPIO25
    Board 4: White GPIO5,  Black GPIO6
    Pause / reset-all:     GPIO16
Shutdown on GPIO3 is handled by the OS, not this script: add
    dtoverlay=gpio-shutdown
to /boot/firmware/config.txt (GPIO3 also wakes a halted Pi).

How it plays:
  - Idle board: BLACK presses to start White's clock.
  - After you move, press YOUR OWN button. Presses on the wrong side are ignored.
  - Both buttons of one board (David, 30 Dec 2026):
      hold 1.5 s  = pause that board (the screen shows whose move is next)
      quick press of both, under 1 s, while paused = resume
      hold 4 s    = reset that board
    The first of the two buttons to go down would count as a move; if the second follows within 0.4 s,
    that press is undone, so pressing both never changes whose turn it is.
  - Pause button: tap = pause/resume everything, hold 2 s = reset all boards.

Timing rules (set per board):
  fischer    Increment: you gain N seconds after every move.
  bronstein  Delay with add-back: after each move you get back the time you
             used, up to N seconds. Your clock never goes up.
  delay      Simple (US) delay: the clock waits N seconds before it starts
             counting down each turn.
  hourglass  Time you use is added to your opponent's clock; total is constant.
  Any mode can also give extra minutes after move N (e.g. classical:
  90 min + 30 s, plus 30 min after move 40).

Games in play: 1 to 4. One game fills the screen, two sit side by side,
three or four use a grid. Boards that aren't in play ignore their buttons.

Recording (optional): the web page also sets the camera recorder's feature switches and which recorder
and camera to use. The clock never depends on a recorder, or on a screen: with no screen plugged in it
still runs its buttons and web page.

Board names and colours: set per board from the web page; they change the
header and the panel's background tint instantly, without resetting the game.
The footer shows the current move number while a game is running.

WiFi control: a small web page runs on port 8080 (override with CLOCK_PORT).
Open http://<pi-hostname>.local:8080 from any phone on the same network to
choose how many games, set each board's timing rule, reset boards, or pause
everything. Settings are saved to clock_config.json. There is no login, so only
use it on a network you trust.

Keyboard stand-in for testing on a laptop (no GPIO needed):
    Board 1 Q/W, Board 2 E/R, Board 3 T/Y, Board 4 U/I, Space = pause, Esc = quit

Run:  python3 chess_clock.py            (fullscreen)
      python3 chess_clock.py --windowed (testing)
"""
import json
import math
import os
import queue
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pygame

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "clock_config.json")
MODES = ("fischer", "bronstein", "delay", "hourglass")
DEFAULT_BOARD = dict(minutes=10, increment=5, mode="fischer", bonus_moves=0, bonus_minutes=0, black_top=False)
DEFAULT_COLORS = ["#3b82f6", "#a855f7", "#14b8a6", "#ec4899"]
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
FEATURES_FILE = os.path.join(HERE, "features.json")

# Feature switches for the camera recorder (a Mac, or later another device). The clock itself never needs them:
# it runs on its own with or without a recorder. They live here so the clock's web page is the one place to set
# them. Names match the project's modules list; each is (key, what it does, starts on?). (Set 30 Dec 2026.)
FEATURES = [
    ("out_of_turn", "Flag a player who moves twice", True),
    ("relook", "Look again for up to 2 s when a hand or shadow is in the way", True),
    ("alarm", "Alarm and stop the clocks when the camera flags a move", True),
    ("voice", "Call your move: hear the move called and check it against the camera", False),
    ("clocks_screen", "Big clocks on the recorder's HDMI screen", False),
]
RECORDER_TIMEOUT = 10    # seconds without a check-in before a recorder counts as gone

PINS = {
    (0, "W"): 17, (0, "B"): 27,
    (1, "W"): 22, (1, "B"): 23,
    (2, "W"): 24, (2, "B"): 25,
    (3, "W"): 5,  (3, "B"): 6,
}
PAUSE_PIN = 16

KEYS = {
    pygame.K_q: (0, "W"), pygame.K_w: (0, "B"),
    pygame.K_e: (1, "W"), pygame.K_r: (1, "B"),
    pygame.K_t: (2, "W"), pygame.K_y: (2, "B"),
    pygame.K_u: (3, "W"), pygame.K_i: (3, "B"),
    pygame.K_SPACE: "pause",
}

BOARD_PAUSE_HOLD = 1.5   # seconds holding both buttons of a board: pause it
BOARD_RESUME_TAP = 1.0   # both buttons pressed and let go within this while paused: resume
BOARD_RESET_HOLD = 4.0   # seconds holding both buttons of a board: reset it
DUAL_WINDOW = 0.4        # second button within this of the first: the first press was not a move
ALL_RESET_HOLD = 2.0     # seconds, pause button
FPS = 20

BG = (12, 12, 16)
PANEL = (28, 28, 36)
ROW = (52, 52, 64)
GREEN = (28, 120, 62)
ORANGE = (190, 100, 20)
AMBER = (120, 105, 30)
RED = (160, 32, 32)
TEXT = (245, 245, 245)
MUTED = (150, 150, 165)


# --------------------------------------------------------------------------
# Game logic (pure, no I/O, easy to test)
# --------------------------------------------------------------------------
class Game:
    def __init__(self, minutes=10, increment=5, mode="fischer", bonus_moves=0, bonus_minutes=0,
                 name="Board", color="#3b82f6", black_top=False):
        self.name = name
        self.color = color
        self.black_top = bool(black_top)   # show Black's time on top, to match where the players sit (30 Dec)
        self.resets = -1          # counts resets, so a recorder can tell a reset from an undone press
        self.players = {"W": "", "B": ""}   # names from the Squeeze Clock's round (30 Dec); blank = none
        self.event = ""           # e.g. "Round 2 of 5 · Quick · Match 1 board A"
        self.squeeze = None       # [inc moves 1-15, inc 16-30, inc 31 on] when the Squeeze Clock set this board
        self.base_b = None        # Black's own starting time in seconds (Armageddon), else same as White
        self.configure(minutes, increment, mode, bonus_moves, bonus_minutes)

    def configure(self, minutes, increment, mode="fischer", bonus_moves=0, bonus_minutes=0):
        self.squeeze, self.base_b = None, None    # set by hand on the web page: the Squeeze bands no longer apply
        self.base = float(minutes) * 60
        self.inc = int(increment)          # increment or delay seconds, depending on mode
        self.mode = mode if mode in MODES else "fischer"
        self.bonus_moves = int(bonus_moves)
        self.bonus_min = float(bonus_minutes)
        self.reset()

    def settings(self):
        return {"mode": self.mode, "minutes": round(self.base / 60, 4),
                "increment": self.inc, "bonus_moves": self.bonus_moves,
                "bonus_minutes": round(self.bonus_min, 4),
                "name": self.name, "color": self.color, "black_top": self.black_top,
                "white_player": self.players["W"], "black_player": self.players["B"], "event": self.event,
                "squeeze": self.squeeze,
                "black_minutes": None if self.base_b is None else round(self.base_b / 60, 4)}

    def apply_round(self, white, black, white_minutes, black_minutes, inc, event):
        """Set this board for one Squeeze Clock game: names, times, the three increment bands. Resets it."""
        self.players = {"W": white, "B": black}
        self.event = event
        self.base = float(white_minutes) * 60
        self.base_b = float(black_minutes) * 60 if float(black_minutes) != float(white_minutes) else None
        self.mode, self.inc, self.bonus_moves, self.bonus_min = "fischer", int(inc[0]), 0, 0.0
        self.squeeze = [int(x) for x in inc]
        self.reset()

    def clear_round(self):
        self.players, self.event, self.squeeze, self.base_b = {"W": "", "B": ""}, "", None, None
        self.reset()

    def reset(self):
        self.resets += 1
        self.remaining = {"W": self.base, "B": self.base if self.base_b is None else self.base_b}
        self.moves = {"W": 0, "B": 0}
        self.active = None        # side whose clock is (or was) running
        self.state = "idle"       # idle | running | paused | flagged
        self.started_at = 0.0
        self.loser = None

    def capture(self):
        """Everything a press changes, so a press can be undone (see DUAL_WINDOW)."""
        return (self.state, self.active, self.started_at, dict(self.remaining), dict(self.moves), self.loser)

    def restore(self, snap):
        self.state, self.active, self.started_at, rem, mv, self.loser = snap
        self.remaining, self.moves = dict(rem), dict(mv)

    @staticmethod
    def other(side):
        return "B" if side == "W" else "W"

    def move_number(self):
        """Chess move number: White's Nth move and Black's reply are both move N."""
        return self.moves["W"] + (1 if self.active == "W" else 0)

    def label(self):
        base = f"{self.base / 60:g}"
        if self.base_b is not None:
            base = f"{self.base / 60:g}/{self.base_b / 60:g}"
        if self.squeeze:
            a, b, c = self.squeeze
            return f"{base} +{a}/{b}/{c}s" if (a, b, c) != (a, a, a) else f"{base}+{a}"
        text = {
            "fischer": f"{base}+{self.inc}",
            "bronstein": f"{base} Bronstein {self.inc}s",
            "delay": f"{base} delay {self.inc}s",
            "hourglass": f"{base} hourglass",
        }[self.mode]
        if self.bonus_moves:
            text += f", +{self.bonus_min:g}m after move {self.bonus_moves}"
        return text

    def _used(self, now):
        """Seconds that count against the active player's clock this turn."""
        used = max(0.0, now - self.started_at)
        if self.mode == "delay":
            used = max(0.0, used - self.inc)
        elif self.mode == "hourglass":
            used = min(used, self.remaining[self.active])
        return used

    def _bank(self, now):
        """Write the running turn's elapsed time into the stored clocks."""
        used = self._used(now)
        mine, theirs = self.active, self.other(self.active)
        self.remaining[mine] = max(0.0, self.remaining[mine] - used)
        if self.mode == "hourglass":
            self.remaining[theirs] += used

    def time_left(self, side, now):
        if self.state != "running":
            return self.remaining[side]
        used = self._used(now)
        if side == self.active:
            return max(0.0, self.remaining[side] - used)
        if self.mode == "hourglass":
            return self.remaining[side] + used
        return self.remaining[side]

    def press(self, side, now):
        if self.state == "idle":
            if side == "B":                      # Black starts White's clock
                self.active, self.started_at, self.state = "W", now, "running"
            return
        if self.state != "running" or side != self.active:
            return
        if self.time_left(side, now) <= 0:
            return
        raw = max(0.0, now - self.started_at)
        self._bank(now)
        if self.mode == "fischer":
            n = self.moves[side] + 1           # this player's move number, as the Squeeze Clock counts it
            sq = self.squeeze
            self.remaining[side] += (sq[0] if n <= 15 else sq[1] if n <= 30 else sq[2]) if sq else self.inc
        elif self.mode == "bronstein":
            self.remaining[side] += min(raw, self.inc)
        self.moves[side] += 1
        if self.bonus_moves and self.moves[side] == self.bonus_moves:
            self.remaining[side] += self.bonus_min * 60
        self.active = self.other(side)
        self.started_at = now

    def update(self, now):
        if self.state == "running" and self.time_left(self.active, now) <= 0:
            self._bank(now)
            self.remaining[self.active] = 0.0
            self.state, self.loser = "flagged", self.active

    def pause(self, now):
        if self.state == "running":
            self._bank(now)
            self.state = "paused"

    def resume(self, now):
        if self.state == "paused":
            self.started_at, self.state = now, "running"


def load_config():
    count, boards = 4, []
    try:
        with open(CONFIG_FILE) as f:
            data = json.load(f)
        count = min(4, max(1, int(data.get("games", 4))))
        for i, b in enumerate(data["boards"][:4]):
            color = b.get("color", "")
            boards.append(dict(
                minutes=float(b["minutes"]),
                increment=int(b.get("increment", 0)),
                mode=b.get("mode", "fischer"),
                bonus_moves=int(b.get("bonus_moves", 0)),
                bonus_minutes=float(b.get("bonus_minutes", 0)),
                name=str(b.get("name", "")).strip()[:24] or f"Board {i + 1}",
                color=color if isinstance(color, str) and HEX_RE.match(color) else DEFAULT_COLORS[i],
                black_top=bool(b.get("black_top", False)),
                round=b if b.get("squeeze") or b.get("white_player") else None,
            ))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"Config problem ({e}); using defaults")
        boards = []
    while len(boards) < 4:
        n = len(boards)
        boards.append(dict(DEFAULT_BOARD, name=f"Board {n + 1}", color=DEFAULT_COLORS[n]))
    return count, boards


def save_config(games, count):
    data = {"games": count, "boards": [g.settings() for g in games]}
    tmp = CONFIG_FILE + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, CONFIG_FILE)
    except OSError as e:
        print(f"Could not save config ({e})")


class Buttons:
    """What the buttons mean, kept apart from the screen and GPIO so it can be tested.

    One button: your move is done (Game.press). Both buttons of a board: hold 1.5 s to pause that board,
    a quick press of both (under 1 s) to resume it, hold 4 s to reset it. The pause button: tap to pause or
    resume everything, hold 2 s to reset everything.
    """

    def __init__(self, games, toggle_pause):
        self.games, self.toggle_pause = games, toggle_pause
        self.down_since = {}
        self.last_press = {}   # board -> (button, time, game before the press): undone if the other follows fast
        self.dual = {}         # board -> {"start", "paused", "reset"} while both its buttons are down

    def event(self, kind, ident, t, count):
        if kind == "down":
            self.down_since[ident] = t
            if ident == "pause" or ident[0] >= count:
                return
            i, side = ident
            other = (i, Game.other(side))
            if other in self.down_since:
                # Both buttons down: a pause, resume or reset, never a move. If the first button's press
                # only just changed the clock, it was the start of this, so undo it.
                lp = self.last_press.pop(i, None)
                if lp and lp[0] == other and t - lp[1] <= DUAL_WINDOW:
                    self.games[i].restore(lp[2])
                self.dual[i] = {"start": t, "paused": False, "reset": False}
            else:
                before = self.games[i].capture()
                self.games[i].press(side, t)
                if self.games[i].capture() != before:
                    self.last_press[i] = (ident, t, before)
        else:
            t0 = self.down_since.pop(ident, None)
            if ident == "pause":
                if t0 is not None and t - t0 < ALL_RESET_HOLD:
                    self.toggle_pause(t)
            elif ident[0] in self.dual:
                d = self.dual.pop(ident[0])          # the first of the two buttons let go ends the gesture
                g = self.games[ident[0]]
                if t - d["start"] <= BOARD_RESUME_TAP and not d["paused"] and not d["reset"] and g.state == "paused":
                    g.resume(t)

    def tick(self, now, count):
        for i, d in list(self.dual.items()):
            if i >= count:
                continue
            held, g = now - d["start"], self.games[i]
            if held >= BOARD_RESET_HOLD and not d["reset"]:
                g.reset()
                d["reset"] = True
            elif held >= BOARD_PAUSE_HOLD and not d["paused"] and not d["reset"]:
                if g.state == "running":
                    g.pause(now)
                d["paused"] = True
        p = self.down_since.get("pause")
        if p is not None and now - p >= ALL_RESET_HOLD:
            for g in self.games:
                g.reset()
            self.down_since.pop("pause", None)


def load_features():
    """Feature switches and recorder choice, from features.json (defaults if missing or damaged)."""
    data = {"features": {k: on for k, _, on in FEATURES}, "voice_board": 1, "recorder": "auto", "camera": None}
    try:
        with open(FEATURES_FILE) as f:
            saved = json.load(f)
        for k, _, _ in FEATURES:
            if isinstance(saved.get("features", {}).get(k), bool):
                data["features"][k] = saved["features"][k]
        if saved.get("voice_board") in (1, 2, 3, 4):
            data["voice_board"] = saved["voice_board"]
        if isinstance(saved.get("recorder"), str):
            data["recorder"] = saved["recorder"][:64]
        if saved.get("camera") is None or isinstance(saved.get("camera"), int):
            data["camera"] = saved.get("camera")
    except (OSError, ValueError, AttributeError):
        pass
    return data


def save_features(data):
    tmp = FEATURES_FILE + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, FEATURES_FILE)
    except OSError as e:
        print(f"Could not save features ({e})")


# --------------------------------------------------------------------------
# Input
# --------------------------------------------------------------------------
def setup_gpio(q):
    """Hook up the real buttons. Returns the Button objects (keep them alive)."""
    try:
        from gpiozero import Button
    except ImportError:
        print("gpiozero not installed; keyboard only")
        return []
    buttons = []

    def hook(pin, ident):
        b = Button(pin, pull_up=True, bounce_time=0.025)
        b.when_pressed = lambda: q.put(("down", ident, time.monotonic()))
        b.when_released = lambda: q.put(("up", ident, time.monotonic()))
        buttons.append(b)

    try:
        for ident, pin in PINS.items():
            hook(pin, ident)
        hook(PAUSE_PIN, "pause")
    except Exception as e:  # no GPIO on this machine
        print(f"GPIO unavailable ({e}); keyboard only")
    return buttons


# --------------------------------------------------------------------------
# Drawing
# --------------------------------------------------------------------------
def fmt(t):
    if t < 10:
        return f"{t:.1f}"
    s = math.ceil(t)
    if s >= 3600:
        return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"
    return f"{s // 60}:{s % 60:02d}"


_font_cache = {}


def font(size):
    size = max(8, int(size))
    if size not in _font_cache:
        _font_cache[size] = pygame.font.Font(None, size)
    return _font_cache[size]


def blit(screen, fnt, text, colour, pos, anchor):
    surf = fnt.render(text, True, colour)
    screen.blit(surf, surf.get_rect(**{anchor: pos}))


def cells(W, H, n):
    """Screen rectangles (x, y, w, h) for n games."""
    if n <= 1:
        return [(0, 0, W, H)]
    if n == 2:
        return [(0, 0, W // 2, H), (W // 2, 0, W // 2, H)]
    cw, ch = W // 2, H // 2
    return [(0, 0, cw, ch), (cw, 0, cw, ch), (0, ch, cw, ch), (cw, ch, cw, ch)][:n]


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def tint(rgb, k=0.30, base=(18, 18, 24)):
    """A dark version of the board colour, for the panel background."""
    return tuple(int(base[j] + (rgb[j] - base[j]) * k) for j in range(3))


def fit_text(fnt, text, max_w):
    """Trim text with .. so it fits within max_w pixels."""
    if fnt.size(text)[0] <= max_w:
        return text
    while len(text) > 1 and fnt.size(text + "..")[0] > max_w:
        text = text[:-1]
    return text + ".."


def draw(screen, games, count, now):
    W, H = screen.get_size()
    screen.fill(BG)
    for i, (x, y, cw, ch) in enumerate(cells(W, H, count)):
        g = games[i]
        head_h, foot_h = int(ch * 0.13), int(ch * 0.12)
        row_h = (ch - head_h - foot_h) // 2
        big = font(min(ch * (0.34 if count <= 2 else 0.30), (cw - 90) / 2.7))
        mid = font(min(ch * 0.07, 44))
        small = font(min(ch * 0.065, 40))
        accent = hex_rgb(g.color)
        panel = pygame.Rect(x + 6, y + 6, cw - 12, ch - 12)
        pygame.draw.rect(screen, tint(accent), panel, border_radius=16)
        pygame.draw.rect(screen, accent, panel, width=4, border_radius=16)
        hy = y + 6 + head_h // 2
        name_surf = mid.render(fit_text(mid, g.name, (cw - 48) * 0.55), True, TEXT)
        screen.blit(name_surf, name_surf.get_rect(midleft=(x + 24, hy)))
        rule_x = x + 24 + name_surf.get_width() + 20
        blit(screen, mid, fit_text(mid, g.label(), x + cw - 24 - rule_x), MUTED,
             (rule_x, hy), "midleft")
        for r, side in enumerate("BW" if g.black_top else "WB"):   # top row = the player sitting that side
            ry = y + head_h + r * row_h
            rect = pygame.Rect(x + 18, ry, cw - 36, row_h - 8)
            t = g.time_left(side, now)
            colour = ROW
            if g.state == "flagged" and g.loser == side:
                colour = RED
            elif g.state == "running" and g.active == side:
                colour = ORANGE if t < 20 else GREEN
            elif g.state == "paused" and g.active == side:
                colour = AMBER
            pygame.draw.rect(screen, colour, rect, border_radius=12)
            if g.state == "paused" and g.active == side:
                pygame.draw.rect(screen, TEXT, rect, width=4, border_radius=12)   # whose move is next, clearly
            who = g.players[side]
            blit(screen, small, fit_text(small, ("WHITE" if side == "W" else "BLACK") + (f"  {who}" if who else "") +
                 ("  - NEXT TO MOVE" if g.state == "paused" and g.active == side else ""), rect.w - 32), TEXT,
                 (rect.x + 16, rect.y + 10), "topleft")
            blit(screen, big, fmt(t), TEXT, (rect.right - 24, rect.centery), "midright")
        if g.state == "idle":
            msg = (f"{g.event}: Black starts" if g.event else "Black presses to start White's clock")
            if g.event and small.size(msg)[0] > cw - 40:
                msg = g.event          # the round's name matters more than the reminder
        elif g.state == "paused":
            nxt = "White" if g.active == "W" else "Black"
            msg = f"PAUSED: {nxt} next. Tap both to resume"
        elif g.state == "flagged":
            who = "White" if g.loser == "W" else "Black"
            msg = f"{who} out of time - hold both buttons 4 s to reset"
        else:
            msg = f"Move {g.move_number()}"
        if msg:
            blit(screen, small, fit_text(small, msg, cw - 40), MUTED, (x + cw // 2, y + ch - foot_h // 2 - 6), "center")


# --------------------------------------------------------------------------
# WiFi control: tiny web server (standard library only)
# --------------------------------------------------------------------------
WEB_PORT = int(os.environ.get("CLOCK_PORT", "8080"))

PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Chess clock</title>
<style>
 body{font:16px system-ui,sans-serif;background:#101015;color:#eee;margin:0 auto;padding:16px;max-width:680px}
 .card{background:#1c1c24;border-radius:12px;padding:14px;margin:12px 0}
 .dim{opacity:.35}
 h1{font-size:22px} h2{margin:0 0 8px;font-size:18px}
 .t{font:600 22px ui-monospace,monospace}
 .row{display:flex;gap:8px;align-items:flex-end;flex-wrap:wrap;margin-top:10px}
 label{display:flex;flex-direction:column;font-size:12px;color:#9a9ab0;gap:3px}
 input,select,button{font:16px system-ui,sans-serif;padding:8px 10px;border-radius:8px;border:0}
 input{width:6em;background:#2a2a35;color:#eee} select{background:#2a2a35;color:#eee}
 button{background:#2d7d4f;color:#fff} button.alt{background:#44445a} button.sel{background:#2d7d4f}
 small{color:#9a9ab0}
</style></head><body>
<h1>Chess clock</h1>
<div class="card"><b>Games in play</b><div class="row" id="count"></div></div>
<div class="row" style="margin-top:0"><button class="alt" id="pause">Pause / resume all</button>
<button class="alt" id="resetall">Reset all</button></div>
<div id="boards"></div>
<div class="card"><h2>Recording <small>(optional: the clock runs without it)</small></h2>
  <div><small id="recst">No recorder connected: clock only</small></div>
  <div class="row"><label>Recorder<select id="rec"></select></label>
    <label>Camera<select id="cam"></select></label></div>
  <div id="feats" style="margin-top:10px"></div>
  <div class="row"><label>Voice check on board<select id="vb"><option>1</option><option>2</option><option>3</option><option>4</option></select></label></div>
</div>
<small>Applying a timing rule resets that board. Minutes can be fractional (0.5 = 30 s).
Extra time is added to a player's clock when they complete the given move.</small>
<script>
const PRESETS=[
 ["Bullet 1+0","fischer",1,0,0,0],
 ["Blitz 3+2","fischer",3,2,0,0],
 ["Rapid 10+5","fischer",10,5,0,0],
 ["Classical 90+30, +30 min after move 40","fischer",90,30,40,30],
 ["5 min, 3 s Bronstein delay","bronstein",5,3,0,0],
 ["5 min, 5 s simple delay","delay",5,5,0,0],
 ["Hourglass 1 min","hourglass",1,0,0,0]];
const MODES=[["fischer","Fischer increment"],["bronstein","Bronstein delay"],["delay","Simple delay (US)"],["hourglass","Hourglass"]];
const SLAB={fischer:"Increment (s)",bronstein:"Add-back up to (s)",delay:"Delay each turn (s)",hourglass:"(not used)"};
const WHO={W:'White',B:'Black'};
const $=id=>document.getElementById(id);
const boards=$('boards'); let first=true;
async function post(path,body){
  try{
    const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})});
    if(!r.ok){const e=await r.json();alert(e.error||'Request failed');}
  }catch(e){alert('Could not reach the clock');}
  refresh();
}
$('pause').onclick=()=>post('/api/pause');
$('resetall').onclick=()=>{if(confirm('Reset all boards?'))post('/api/resetall');};
for(let n=1;n<=4;n++){
  const b=document.createElement('button');b.className='alt';b.id='c'+n;b.textContent=n;
  b.onclick=()=>post('/api/games',{count:n});$('count').appendChild(b);
}
function build(n){
  for(let i=0;i<n;i++){
    const d=document.createElement('div');d.className='card';d.id='card'+i;
    d.innerHTML=`<h2><span id="nmh${i}">Board ${i+1}</span> <small id="l${i}"></small></h2>
      <div>White <span class="t" id="w${i}"></span> &nbsp; Black <span class="t" id="k${i}"></span></div>
      <div><small id="s${i}"></small></div>
      <div class="row"><label>Board name<input id="nm${i}" type="text" maxlength="24" style="width:11em"></label>
        <label>Colour<input id="co${i}" type="color" style="width:3.5em;height:36px;padding:2px"></label>
        <label>Screen order<select id="bt${i}"><option value="0">White on top</option><option value="1">Black on top</option></select></label></div>
      <div class="row"><label>Preset<select id="p${i}"><option value="">Choose…</option>${PRESETS.map((p,j)=>`<option value="${j}">${p[0]}</option>`).join('')}</select></label>
        <label>Rule<select id="d${i}">${MODES.map(m=>`<option value="${m[0]}">${m[1]}</option>`).join('')}</select></label></div>
      <div class="row"><label>Minutes<input id="m${i}" type="number" step="any" min="0.1"></label>
        <label><span id="sl${i}">Increment (s)</span><input id="n${i}" type="number" min="0"></label>
        <label>Extra minutes<input id="bm${i}" type="number" step="any" min="0"></label>
        <label>At move<input id="bv${i}" type="number" min="0"></label></div>
      <div class="row"><button id="a${i}">Apply</button><button class="alt" id="r${i}">Reset board</button></div>`;
    boards.appendChild(d);
    $('p'+i).onchange=e=>{
      if(e.target.value==='')return; const p=PRESETS[+e.target.value];
      $('d'+i).value=p[1];$('m'+i).value=p[2];$('n'+i).value=p[3];$('bv'+i).value=p[4];$('bm'+i).value=p[5];
      $('sl'+i).textContent=SLAB[p[1]];
    };
    $('d'+i).onchange=e=>{$('sl'+i).textContent=SLAB[e.target.value];};
    $('a'+i).onclick=()=>post('/api/board/'+i,{mode:$('d'+i).value,minutes:+$('m'+i).value,
      increment:+($('n'+i).value||0),bonus_moves:+($('bv'+i).value||0),bonus_minutes:+($('bm'+i).value||0)});
    $('r'+i).onclick=()=>post('/api/reset/'+i);
    const sendLook=()=>post('/api/look/'+i,{name:$('nm'+i).value,color:$('co'+i).value,black_top:$('bt'+i).value==='1'});
    $('nm'+i).onchange=sendLook;$('co'+i).onchange=sendLook;$('bt'+i).onchange=sendLook;
  }
}
let featsBuilt=false;
function recording(s){
  const recs=s.recorders||[], sel=s.selection||{}, f=s.features||{};
  const rec=$('rec'), cam=$('cam');
  const opts=[['auto','First recorder to connect'],['none','None: clock only']].concat(recs.map(r=>[r.id,r.name]));
  if(rec.dataset.k!==JSON.stringify(opts)){rec.innerHTML=opts.map(o=>`<option value="${o[0]}">${o[1]}</option>`).join('');rec.dataset.k=JSON.stringify(opts);}
  if(document.activeElement!==rec)rec.value=sel.recorder||'auto';
  const active=recs.find(r=>r.id===(sel.recorder==='auto'?(recs[0]||{}).id:sel.recorder));
  const cams=active?active.cameras:[];
  const copts=[['','As the recorder started']].concat(cams.map(c=>[String(c.index),c.label]));
  if(cam.dataset.k!==JSON.stringify(copts)){cam.innerHTML=copts.map(o=>`<option value="${o[0]}">${o[1]}</option>`).join('');cam.dataset.k=JSON.stringify(copts);}
  if(document.activeElement!==cam)cam.value=sel.camera==null?'':String(sel.camera);
  $('recst').textContent=sel.recorder==='none'?'Recording switched off: clock only':
    active?`Recording with ${active.name}${active.status?' · '+active.status:''}`:'No recorder connected: clock only';
  if(!featsBuilt){
    $('feats').innerHTML=(s.feature_list||[]).map(x=>`<label style="flex-direction:row;align-items:center;gap:8px;font-size:15px;color:#eee;margin:6px 0"><input type="checkbox" id="f_${x[0]}" style="width:auto"> ${x[1]}</label>`).join('');
    (s.feature_list||[]).forEach(x=>{$('f_'+x[0]).onchange=e=>post('/api/features',{[x[0]]:e.target.checked});});
    rec.onchange=()=>post('/api/select',{recorder:rec.value});
    cam.onchange=()=>post('/api/select',{camera:cam.value===''?null:+cam.value});
    $('vb').onchange=e=>post('/api/features',{voice_board:+e.target.value});
    featsBuilt=true;
  }
  (s.feature_list||[]).forEach(x=>{const el=$('f_'+x[0]);if(el&&document.activeElement!==el)el.checked=!!f[x[0]];});
  if(document.activeElement!==$('vb'))$('vb').value=String(s.voice_board||1);
}
function status(b){
  if(b.state==='idle')return 'Waiting: Black presses to start';
  if(b.state==='running')return 'Running: '+WHO[b.active]+' to move';
  if(b.state==='paused')return 'Paused: '+WHO[b.active]+' to move next (tap both buttons to resume)';
  return 'Flag: '+WHO[b.loser]+' out of time';
}
async function refresh(){
  try{
    const s=await (await fetch('/api/state')).json();
    if(!boards.children.length)build(s.boards.length);
    for(let n=1;n<=4;n++)$('c'+n).className=(n===s.count)?'sel':'alt';
    s.boards.forEach((b,i)=>{
      $('card'+i).className='card'+(i>=s.count?' dim':'');
      $('l'+i).textContent=b.label;$('w'+i).textContent=b.white;$('k'+i).textContent=b.black;
      $('nmh'+i).textContent=b.name;$('card'+i).style.borderLeft='6px solid '+b.color;
      $('s'+i).textContent=status(b)+((b.state==='running'||b.state==='paused')?`  ·  move ${b.move}`:'');
      if(first){
        $('nm'+i).value=b.name;$('co'+i).value=b.color;$('bt'+i).value=b.black_top?'1':'0';
        $('d'+i).value=b.mode;$('m'+i).value=b.minutes;$('n'+i).value=b.increment;
        $('bv'+i).value=b.bonus_moves;$('bm'+i).value=b.bonus_minutes;$('sl'+i).textContent=SLAB[b.mode];
      }
    });
    first=false;
    recording(s);
  }catch(e){}
}
refresh();setInterval(refresh,1000);
</script></body></html>"""


def snapshot(games, count, now):
    boards = []
    for g in games:
        s = g.settings()
        s.update({
            "label": g.label(), "state": g.state, "active": g.active, "loser": g.loser,
            "white": fmt(g.time_left("W", now)), "black": fmt(g.time_left("B", now)),
            "moves_w": g.moves["W"], "moves_b": g.moves["B"], "resets": g.resets,
            "move": g.move_number() if g.state in ("running", "paused") else 0,
        })
        boards.append(s)
    return {"count": count, "boards": boards}


def parse_settings(body):
    minutes = float(body["minutes"])
    inc = int(body.get("increment", 0))
    mode = body.get("mode", "fischer")
    bonus_moves = int(body.get("bonus_moves", 0))
    bonus_minutes = float(body.get("bonus_minutes", 0))
    if mode not in MODES:
        raise ValueError("unknown timing rule")
    if not (0.1 <= minutes <= 600 and 0 <= inc <= 300):
        raise ValueError("minutes must be 0.1-600 and seconds 0-300")
    if not (0 <= bonus_moves <= 200 and 0 <= bonus_minutes <= 600):
        raise ValueError("extra time: move 0-200 and minutes 0-600")
    if bonus_moves == 0:
        bonus_minutes = 0
    return dict(minutes=minutes, increment=inc, mode=mode,
                bonus_moves=bonus_moves, bonus_minutes=bonus_minutes)


def parse_round(body):
    """A Squeeze Clock round: {"boards": [{"board": 0-3, "white", "black", "white_minutes", "black_minutes",
    "inc": [a, b, c], "event"}]}, or {"clear": true} to take the names off every board."""
    if body.get("clear"):
        return {"clear": True}
    out = []
    for b in body.get("boards", [])[:4]:
        i = int(b["board"])
        if not 0 <= i <= 3:
            raise ValueError("board must be 0-3")
        names = [str(b.get(k, "")).strip()[:24] for k in ("white", "black")]
        wm, bm = float(b["white_minutes"]), float(b.get("black_minutes", b["white_minutes"]))
        inc = [int(x) for x in b.get("inc", [0, 0, 0])][:3]
        if len(inc) != 3 or not all(0 <= x <= 300 for x in inc) or not (0.1 <= wm <= 600 and 0.1 <= bm <= 600):
            raise ValueError("times: minutes 0.1-600, three increments 0-300 s")
        out.append(dict(board=i, white=names[0], black=names[1], white_minutes=wm, black_minutes=bm, inc=inc,
                        event=str(b.get("event", "")).strip()[:60]))
    if not out:
        raise ValueError("no boards in the round")
    return {"boards": out}


def parse_look(body):
    name = str(body.get("name", "")).strip()[:24]
    color = body.get("color", "")
    if not name:
        raise ValueError("name can't be empty")
    if not (isinstance(color, str) and HEX_RE.match(color)):
        raise ValueError("colour must look like #3b82f6")
    look = dict(name=name, color=color.lower())
    if "black_top" in body:
        if not isinstance(body["black_top"], bool):
            raise ValueError("black_top must be true or false")
        look["black_top"] = body["black_top"]
    return look


class Handler(BaseHTTPRequestHandler):
    server_version = "ChessClock"

    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/":
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif self.path.split("?")[0] == "/squeeze":
            # The Squeeze Clock tournament runner, served from the Pi so it can send rounds to these clocks
            # (a page hosted elsewhere is not allowed to talk to the Pi). Works with no internet.
            try:
                with open(os.path.join(HERE, "squeeze-clock.html"), encoding="utf-8") as f:
                    page = f.read()
                if not page.lstrip().lower().startswith("<!doctype"):   # the file is written as a page body
                    page = ("<!doctype html><html><head><meta charset=utf-8><meta name=viewport "
                            "content='width=device-width,initial-scale=1,viewport-fit=cover'></head><body>"
                            + page + "</body></html>")
                self._send(200, page, "text/html; charset=utf-8")
            except OSError:
                self._send(404, json.dumps({"error": "squeeze-clock.html is not on the Pi: run deploy.sh"}))
        elif self.path == "/api/state":
            state = dict(self.server.shared["snapshot"])
            state.update(recording_state(self.server.shared))
            self._send(200, json.dumps(state))
        else:
            self._send(404, '{"error":"not found"}')

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._send(400, '{"error":"bad json"}')
        parts = self.path.strip("/").split("/")
        cmds = self.server.shared["commands"]
        count = len(self.server.shared["snapshot"]["boards"])
        try:
            if parts == ["api", "pause"]:
                cmds.put(("pause",))
            elif parts == ["api", "resetall"]:
                cmds.put(("resetall",))
            elif parts == ["api", "games"]:
                n = int(body["count"])
                if not 1 <= n <= 4:
                    raise ValueError("games must be 1-4")
                cmds.put(("games", n))
            elif len(parts) == 3 and parts[:2] == ["api", "reset"] and 0 <= int(parts[2]) < count:
                cmds.put(("reset", int(parts[2])))
            elif len(parts) == 3 and parts[:2] == ["api", "board"] and 0 <= int(parts[2]) < count:
                cmds.put(("set", int(parts[2]), parse_settings(body)))
            elif len(parts) == 3 and parts[:2] == ["api", "look"] and 0 <= int(parts[2]) < count:
                cmds.put(("look", int(parts[2]), parse_look(body)))
            elif parts == ["api", "round"]:
                cmds.put(("round", parse_round(body)))
            elif parts == ["api", "features"]:
                set_features(self.server.shared, body)
            elif parts == ["api", "select"]:
                set_selection(self.server.shared, body)
            elif parts == ["api", "recorder"]:
                recorder_checkin(self.server.shared, body)
            else:
                return self._send(404, '{"error":"not found"}')
        except (ValueError, KeyError, TypeError) as e:
            return self._send(400, json.dumps({"error": str(e)}))
        self._send(200, '{"ok":true}')


def recording_state(shared):
    """The recording part of /api/state: switches, the recorder choice and the recorders checked in lately."""
    with shared["lock"]:
        feats = shared["features"]
        now = time.monotonic()
        recs = [dict(r, id=k) for k, r in shared["recorders"].items() if now - r["seen"] < RECORDER_TIMEOUT]
        for r in recs:
            r.pop("seen", None)
        return {"features": dict(feats["features"]), "voice_board": feats["voice_board"],
                "selection": {"recorder": feats["recorder"], "camera": feats["camera"]},
                "feature_list": [[k, label] for k, label, _ in FEATURES], "recorders": recs}


def set_features(shared, body):
    known = {k for k, _, _ in FEATURES}
    with shared["lock"]:
        feats = shared["features"]
        for k, v in body.items():
            if k in known:
                if not isinstance(v, bool):
                    raise ValueError(f"{k} must be true or false")
                feats["features"][k] = v
            elif k == "voice_board":
                if v not in (1, 2, 3, 4):
                    raise ValueError("voice_board must be 1-4")
                feats["voice_board"] = v
            else:
                raise ValueError(f"unknown feature {k}")
        save_features(feats)


def set_selection(shared, body):
    with shared["lock"]:
        feats = shared["features"]
        if "recorder" in body:
            r = body["recorder"]
            if not (isinstance(r, str) and 0 < len(r) <= 64):
                raise ValueError("recorder must be auto, none or a recorder's id")
            feats["recorder"] = r
            feats["camera"] = None          # a different recorder has its own cameras
        if "camera" in body:
            c = body["camera"]
            if c is not None and not (isinstance(c, int) and 0 <= c <= 9):
                raise ValueError("camera must be 0-9")
            feats["camera"] = c
        save_features(feats)


def recorder_checkin(shared, body):
    """A recorder says it is alive, which cameras it has and what it is doing (every few seconds)."""
    rid = str(body.get("id", "")).strip()[:64]
    if not rid:
        raise ValueError("id needed")
    cams = []
    for c in body.get("cameras", [])[:10]:
        if isinstance(c, dict) and isinstance(c.get("index"), int):
            cams.append({"index": c["index"], "label": str(c.get("label", f"Camera {c['index']}"))[:60]})
    with shared["lock"]:
        shared["recorders"][rid] = {"name": str(body.get("name", rid))[:40], "cameras": cams,
                                    "camera": body.get("camera"), "status": str(body.get("status", ""))[:80],
                                    "seen": time.monotonic()}


def start_web(shared):
    try:
        srv = ThreadingHTTPServer(("0.0.0.0", WEB_PORT), Handler)
    except OSError as e:
        print(f"Web control unavailable ({e})")
        return None
    srv.shared = shared
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"Web control on port {WEB_PORT}")
    return srv


# --------------------------------------------------------------------------
# Main loop
# --------------------------------------------------------------------------
def main():
    count, cfgs = load_config()
    games = []
    for c in cfgs:
        rnd = c.pop("round", None)
        g = Game(**c)
        if rnd:   # a Squeeze Clock round survives a restart of the Pi
            try:
                g.apply_round(str(rnd.get("white_player", ""))[:24], str(rnd.get("black_player", ""))[:24],
                              float(rnd["minutes"]), float(rnd.get("black_minutes") or rnd["minutes"]),
                              rnd.get("squeeze") or [int(rnd.get("increment", 0))] * 3, str(rnd.get("event", ""))[:60])
            except (KeyError, TypeError, ValueError):
                pass
        games.append(g)
    view = {"count": count}
    q = queue.Queue()
    _buttons = setup_gpio(q)
    shared = {"commands": queue.Queue(),
              "snapshot": snapshot(games, view["count"], time.monotonic()),
              "lock": threading.Lock(), "features": load_features(), "recorders": {}}
    _web = start_web(shared)

    # Stop cleanly when systemd (or Ctrl-C) says so, even while waiting for the screen: set before pygame starts,
    # because SDL only takes these signals over when nobody else has.
    import signal
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    pygame.init()
    real_driver = os.environ.get("SDL_VIDEODRIVER")       # kmsdrm from the service file, or unset on a desktop

    def open_screen():
        """The real HDMI screen, or None if it is not there (yet)."""
        if real_driver:
            os.environ["SDL_VIDEODRIVER"] = real_driver
        else:
            os.environ.pop("SDL_VIDEODRIVER", None)
        try:
            pygame.display.quit()
            pygame.display.init()
            if "--windowed" in sys.argv:
                return pygame.display.set_mode((1280, 720))
            return pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
        except pygame.error as e:
            print(f"No display yet ({e})", flush=True)
            return None

    def invisible_screen():
        # No screen (seen 30 Dec: the clock crashed and took its web page with it). The clock, buttons and web
        # page must keep running, so draw to an invisible screen and keep trying the real one (below).
        pygame.display.quit()
        os.environ["SDL_VIDEODRIVER"] = "dummy"
        pygame.display.init()
        return pygame.display.set_mode((1280, 720))

    # At boot the service can start before the HDMI screen is ready (seen 30 Dec: the clock ran, but on an
    # invisible screen, so nothing showed). Give the screen up to 30 s before running without one.
    screen = None
    for _ in range(15):
        screen = open_screen()
        if screen is not None:
            break
        time.sleep(2)
    headless = screen is None
    if headless:
        print("Running without a screen; will keep looking for one every 10 s.", flush=True)
        screen = invisible_screen()
    next_look = time.monotonic() + 10
    pygame.mouse.set_visible(False)
    pygame.display.set_caption("Chess clock")
    tick = pygame.time.Clock()

    def toggle_pause(now):
        if any(g.state == "running" for g in games):
            for g in games:
                g.pause(now)
        else:
            for g in games:
                g.resume(now)

    buttons = Buttons(games, toggle_pause)

    running = True
    while running:
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT or (ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE):
                running = False
            elif ev.type in (pygame.KEYDOWN, pygame.KEYUP) and ev.key in KEYS:
                kind = "down" if ev.type == pygame.KEYDOWN else "up"
                q.put((kind, KEYS[ev.key], time.monotonic()))

        while True:
            try:
                kind, ident, t = q.get_nowait()
            except queue.Empty:
                break
            buttons.event(kind, ident, t, view["count"])

        now = time.monotonic()
        buttons.tick(now, view["count"])


        while True:
            try:
                cmd = shared["commands"].get_nowait()
            except queue.Empty:
                break
            if cmd[0] == "pause":
                toggle_pause(now)
            elif cmd[0] == "reset":
                games[cmd[1]].reset()
            elif cmd[0] == "resetall":
                for g in games:
                    g.reset()
            elif cmd[0] == "games":
                view["count"] = cmd[1]
                for g in games[cmd[1]:]:
                    g.reset()
                save_config(games, view["count"])
            elif cmd[0] == "set":
                games[cmd[1]].configure(**cmd[2])
                save_config(games, view["count"])
            elif cmd[0] == "round":
                if cmd[1].get("clear"):
                    for g in games:
                        g.clear_round()
                else:
                    for b in cmd[1]["boards"]:
                        games[b["board"]].apply_round(b["white"], b["black"], b["white_minutes"],
                                                      b["black_minutes"], b["inc"], b["event"])
                    view["count"] = max(view["count"], max(b["board"] for b in cmd[1]["boards"]) + 1)
                save_config(games, view["count"])
            elif cmd[0] == "look":
                games[cmd[1]].name = cmd[2]["name"]
                games[cmd[1]].color = cmd[2]["color"]
                if "black_top" in cmd[2]:
                    games[cmd[1]].black_top = cmd[2]["black_top"]
                save_config(games, view["count"])

        for g in games[:view["count"]]:
            g.update(now)
        shared["snapshot"] = snapshot(games, view["count"], now)
        if headless and now >= next_look:        # a screen plugged in (or woken) after boot: show the clock on it
            next_look = now + 10
            found = open_screen()
            if found is not None:
                screen, headless = found, False
                pygame.mouse.set_visible(False)
                print("Screen found; the clock is showing.", flush=True)
            else:
                screen = invisible_screen()
        draw(screen, games, view["count"], now)
        pygame.display.flip()
        tick.tick(FPS)

    pygame.quit()


if __name__ == "__main__":
    main()
