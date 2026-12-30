"""The players' clock screen, drawn on the Mac the way the Pi clock draws its own (chess_clock.py draw(), 21 Oct chat).

Same layout and colours, so the room sees the clock it already knows:
- one game fills the screen, two sit side by side, three or four share a 2 x 2 grid
- each board's panel is a dark tint of its colour, with an outline in that colour; its name and time control on top
- a White row and a Black row: grey waiting, green running (orange under 20 s), amber paused, red out of time
- a footer: "Black presses to start White's clock", "PAUSED", who ran out of time, or the move number
Added for the Mac: the last move read by the camera, and "check the move" when the referee is needed.
Everything it shows comes from the clock's /api/state (the Pi stays the official timekeeper) and the recorder.
"""
from __future__ import annotations

import os

import numpy as np
from PIL import Image, ImageDraw, ImageFont

# the Pi clock's own colours (chess_clock.py)
BG = (12, 12, 16)
ROW = (52, 52, 64)
GREEN = (28, 120, 62)
ORANGE = (190, 100, 20)
AMBER = (120, 105, 30)
RED = (160, 32, 32)
TEXT = (245, 245, 245)
MUTED = (150, 150, 165)
# only used if the clock doesn't send a board's colour (older chess_clock.py): blue, purple, teal, pink as on the Pi
FALLBACK_COLOURS = ["#3b82f6", "#8b5cf6", "#14b8a6", "#ec4899"]
# a bold sans like the Pi's (pygame's default font); the first that exists is used
FONT_FILES = ["/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/Library/Fonts/Arial Bold.ttf",
              "/System/Library/Fonts/Helvetica.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
_fonts: dict = {}


def font(size: float):
    # pygame's Font(None, n) draws at about 0.69 n of a TrueType size, so scale to look the same as the Pi
    px = max(8, int(size * 0.69))
    if px not in _fonts:
        path = next((p for p in FONT_FILES if os.path.exists(p)), None)
        try:
            _fonts[px] = ImageFont.truetype(path, px) if path else ImageFont.load_default(px)
        except Exception:
            _fonts[px] = ImageFont.load_default()
    return _fonts[px]


def hex_rgb(h: str) -> tuple:
    h = (h or "").lstrip("#")
    try:
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return (90, 90, 110)


def tint(rgb, k=0.30, base=(18, 18, 24)):
    """A dark version of the board colour, for the panel background (as on the Pi)."""
    return tuple(int(base[j] + (rgb[j] - base[j]) * k) for j in range(3))


def cells(W: int, H: int, n: int) -> list:
    if n <= 1:
        return [(0, 0, W, H)]
    if n == 2:
        return [(0, 0, W // 2, H), (W // 2, 0, W // 2, H)]
    cw, ch = W // 2, H // 2
    return [(0, 0, cw, ch), (cw, 0, cw, ch), (0, ch, cw, ch), (cw, ch, cw, ch)][:n]


def seconds(t) -> float | None:
    try:
        total = 0.0
        for part in str(t).split(":"):
            total = total * 60 + float(part)
        return total
    except ValueError:
        return None


def fit(draw: ImageDraw.ImageDraw, text: str, fnt, max_w: float) -> str:
    """Trim text with .. so it fits within max_w pixels (as the Pi does)."""
    if draw.textlength(text, font=fnt) <= max_w:
        return text
    while len(text) > 1 and draw.textlength(text + "..", font=fnt) > max_w:
        text = text[:-1]
    return text + ".."


def draw_clocks(clock: dict | None, extras: list | None = None, banner: str = "", size=(1920, 1080)) -> np.ndarray:
    """The clock screen as a BGR image for OpenCV's window.

    extras: per board, {"last": "12... Nf6", "check": True} from the recorder (optional).
    """
    W, H = size
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    boards = (clock or {}).get("boards", [])
    if not boards:
        d.text((W // 2, H // 2), "No clock connected", font=font(90), fill=RED, anchor="mm")
        return np.ascontiguousarray(np.asarray(img)[:, :, ::-1])
    count = max(1, min(int(clock.get("count", len(boards))), len(boards), 4))
    extras = extras or []
    for i, (x, y, cw, ch) in enumerate(cells(W, H, count)):
        g = boards[i]
        ex = extras[i] if i < len(extras) else {}
        head_h, foot_h = int(ch * 0.13), int(ch * 0.12)
        row_h = (ch - head_h - foot_h) // 2
        big = font(min(ch * (0.34 if count <= 2 else 0.30), (cw - 90) / 2.7))
        mid = font(min(ch * 0.07, 44))
        small = font(min(ch * 0.065, 40))
        accent = hex_rgb(g.get("color") or FALLBACK_COLOURS[i % 4])
        d.rounded_rectangle((x + 6, y + 6, x + cw - 6, y + ch - 6), radius=16, fill=tint(accent), outline=accent, width=4)
        hy = y + 6 + head_h // 2
        name = fit(d, g.get("name") or f"Board {i + 1}", mid, (cw - 48) * 0.55)
        d.text((x + 24, hy), name, font=mid, fill=TEXT, anchor="lm")
        rule_x = x + 24 + d.textlength(name, font=mid) + 20
        d.text((rule_x, hy), fit(d, str(g.get("label", "")), mid, x + cw - 24 - rule_x), font=mid, fill=MUTED, anchor="lm")
        state, active, loser = g.get("state"), g.get("active"), g.get("loser")
        for r, side in enumerate("BW" if g.get("black_top") else "WB"):   # match where the players sit
            ry = y + head_h + r * row_h
            box = (x + 18, ry, x + cw - 18, ry + row_h - 8)
            t = g.get("white" if side == "W" else "black", "")
            colour = ROW
            if state == "flagged" and loser == side:
                colour = RED
            elif state == "running" and active == side:
                left = seconds(t)
                colour = ORANGE if left is not None and left < 20 else GREEN
            elif state == "paused" and active == side:
                colour = AMBER
            nxt = state == "paused" and active == side
            d.rounded_rectangle(box, radius=12, fill=colour, outline=TEXT if nxt else None, width=4 if nxt else 0)
            who = g.get("white_player" if side == "W" else "black_player") or ""     # names from the Squeeze Clock round
            d.text((box[0] + 16, box[1] + 10), ("WHITE" if side == "W" else "BLACK") + (f"  {who}" if who else "") +
                   ("  - NEXT TO MOVE" if nxt else ""), font=small, fill=TEXT, anchor="lt")
            d.text((box[2] - 24, (box[1] + box[3]) // 2), str(t), font=big, fill=TEXT, anchor="rm")
        if ex.get("check"):
            msg, colour = "CHECK THE MOVE", (255, 120, 120)
        elif state == "idle":
            msg, colour = (f"{g['event']}: Black starts" if g.get("event") else "Black presses to start White's clock"), MUTED
        elif state == "paused":
            msg, colour = f"PAUSED: {'White' if active == 'W' else 'Black'} next. Tap both to resume", MUTED
        elif state == "flagged":
            msg, colour = f"{'White' if loser == 'W' else 'Black'} out of time - hold both buttons 4 s to reset", MUTED
        else:
            msg = f"Move {int(g.get('moves_b', 0)) + 1}" if "moves_b" in g else ""
            if ex.get("last"):
                msg = (msg + "      " if msg else "") + f"last {ex['last']}"
            colour = MUTED
        if msg:
            d.text((x + cw // 2, y + ch - foot_h // 2 - 6), fit(d, msg, small, cw - 48), font=small, fill=colour, anchor="mm")
    if banner:
        # the referee's flag, across the top, so the room knows play has stopped and why
        bar_h = 70
        d.rectangle((0, 0, W, bar_h), fill=RED)
        d.text((24, bar_h // 2), fit(d, banner, font(48), W - 48), font=font(48), fill=TEXT, anchor="lm")
    return np.ascontiguousarray(np.asarray(img)[:, :, ::-1])
