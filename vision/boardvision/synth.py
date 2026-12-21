"""Make test videos of known games, so the tracker can be checked against the right answer.

Draws one or more boards (with a wooden border) in perspective on a table,
with flat round pieces, uneven light, camera noise and a hand that reaches
in, lifts a piece and puts it down. This is a stand-in for real footage: it
tests the logic, not how well the vision copes with real 3D pieces
(GENERATED test design).
"""
from __future__ import annotations

from dataclasses import dataclass

import chess
import cv2
import numpy as np

LIGHT = (176, 214, 232)   # BGR
DARK = (88, 132, 178)
BORDER = (40, 70, 110)
SQ = 80
BORD = 40
SIDE = 8 * SQ + 2 * BORD
RADIUS = {chess.PAWN: 22, chess.KNIGHT: 27, chess.BISHOP: 27, chess.ROOK: 28, chess.QUEEN: 31, chess.KING: 32}
SKIN = (120, 160, 210)


# Piece heights in metres for a standard tournament set (king about 95 mm), and the square size they go with.
# Used only to draw "lean": a camera overhead sees the top of a tall piece shifted away from the point straight
# below it, so a board far from that point shows pieces spilling into the next square (COMPUTED geometry).
HEIGHT_M = {chess.PAWN: 0.050, chess.KNIGHT: 0.065, chess.BISHOP: 0.070, chess.ROOK: 0.055, chess.QUEEN: 0.085, chess.KING: 0.095}
SQUARE_M = 0.055


@dataclass
class Lean:
    """Where this board sits under the camera: board centre offset from the point straight below the lens
    (metres, in the board's own top-view axes: x to the right, y down the picture) and the lens height."""
    off_x: float
    off_y: float
    height: float

    def shift_px(self, sq: int, p: chess.Piece) -> tuple[float, float]:
        cx, cy = square_centre_top(sq)
        mx = self.off_x + (cx - SIDE / 2) * SQUARE_M / SQ   # square position relative to the lens, metres
        my = self.off_y + (cy - SIDE / 2) * SQUARE_M / SQ
        k = HEIGHT_M[p.piece_type] / self.height * SQ / SQUARE_M  # metres of lean per metre of offset, in pixels
        return mx * k, my * k


def _mosaic(img, x, y, seed):
    """An inlaid star tile like the 16 Dec real board: a framed square with a rotated square and a pinwheel,
    different on every square (fixed by seed, so it never changes during a game)."""
    rng = np.random.default_rng(seed)
    light, dark = (205, 225, 238), (60, 70, 90)
    m, h = 12, SQ // 2
    cv2.rectangle(img, (x + m, y + m), (x + SQ - m, y + SQ - m), dark, 3)
    cx, cy = x + h, y + h
    rad = h - m - 4
    diamond = np.int32([[cx, cy - rad], [cx + rad, cy], [cx, cy + rad], [cx - rad, cy]])
    cv2.fillPoly(img, [diamond], light if rng.random() < .5 else (150, 175, 200))
    turn = rng.integers(0, 4)
    for i in range(4):
        a = (i + turn) * np.pi / 2
        p1 = (int(cx + rad * .9 * np.cos(a)), int(cy + rad * .9 * np.sin(a)))
        p2 = (int(cx + rad * .5 * np.cos(a + .9)), int(cy + rad * .5 * np.sin(a + .9)))
        cv2.fillPoly(img, [np.int32([[cx, cy], p1, p2])], dark if i % 2 == 0 else (110, 120, 140))


def draw_top(board: chess.Board, lifted: int | None = None, held_at: tuple | None = None, held=None,
             lean: Lean | None = None, pattern: bool = False) -> np.ndarray:
    img = np.zeros((SIDE, SIDE, 3), np.uint8)
    img[:] = BORDER
    for r in range(8):
        for c in range(8):
            col = LIGHT if (r + c) % 2 == 0 else DARK
            x, y = BORD + c * SQ, BORD + r * SQ
            img[y:y + SQ, x:x + SQ] = (176, 200, 222) if pattern else col
            if pattern:
                cv2.rectangle(img, (x, y), (x + SQ - 1, y + SQ - 1), (40, 45, 55), 4)   # inlaid frame round every square
                if (r + c) % 2:
                    _mosaic(img, x, y, r * 8 + c)
    items = [(sq, p) for sq, p in board.piece_map().items() if sq != lifted]
    if lean is None:
        for sq, p in items:
            c, r = chess.square_file(sq), 7 - chess.square_rank(sq)
            _piece(img, (BORD + c * SQ + SQ // 2, BORD + r * SQ + SQ // 2), p)
        return img
    # pieces further from the lens first: a nearer piece's top hides the base of the one behind it
    def dist(item):
        dx, dy = lean.shift_px(*item)
        return -(dx * dx + dy * dy)
    for sq, p in sorted(items, key=dist):
        cx, cy = square_centre_top(sq)
        dx, dy = lean.shift_px(sq, p)
        body = (236, 240, 242) if p.color == chess.WHITE else (32, 30, 34)
        for t in np.linspace(0, 1, 9)[:-1]:   # the body, from base to top, a little narrower towards the top
            rad = int(RADIUS[p.piece_type] * (1 - 0.3 * t))
            cv2.circle(img, (int(cx + t * dx), int(cy + t * dy)), rad, body, -1, cv2.LINE_AA)
        _piece(img, (int(cx + dx), int(cy + dy)), p, int(RADIUS[p.piece_type] * 0.7))  # the top, outlined
    return img


def _piece(img, centre, p: chess.Piece, rad: int | None = None) -> None:
    rad = rad or RADIUS[p.piece_type]
    if p.color == chess.WHITE:
        cv2.circle(img, centre, rad, (236, 240, 242), -1, cv2.LINE_AA)
        cv2.circle(img, centre, rad, (60, 60, 60), 2, cv2.LINE_AA)
        cv2.circle(img, centre, rad // 3, (200, 205, 210), -1, cv2.LINE_AA)
    else:
        cv2.circle(img, centre, rad, (32, 30, 34), -1, cv2.LINE_AA)
        cv2.circle(img, centre, rad, (150, 150, 150), 2, cv2.LINE_AA)
        cv2.circle(img, centre, rad // 3, (70, 68, 72), -1, cv2.LINE_AA)


def square_centre_top(sq: int) -> tuple[float, float]:
    c, r = chess.square_file(sq), 7 - chess.square_rank(sq)
    return BORD + c * SQ + SQ / 2, BORD + r * SQ + SQ / 2


@dataclass
class Placement:
    corners: np.ndarray   # where the board's outer corners land in the frame (4x2, clockwise from top-left of the top view)

    def H(self) -> np.ndarray:
        src = np.float32([[0, 0], [SIDE, 0], [SIDE, SIDE], [0, SIDE]])
        return cv2.getPerspectiveTransform(src, self.corners.astype(np.float32))

    def to_frame(self, pt) -> tuple[int, int]:
        p = cv2.perspectiveTransform(np.float32([[pt]]), self.H())[0, 0]
        return int(p[0]), int(p[1])


def table(w: int, h: int, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    base = np.full((h, w, 3), (70, 90, 105), np.float32)
    grain = cv2.GaussianBlur(rng.normal(0, 18, (h, w)).astype(np.float32), (0, 0), sigmaX=25, sigmaY=2)
    return np.clip(base + grain[..., None], 0, 255).astype(np.uint8)


def compose(bg: np.ndarray, tops: list[np.ndarray], places: list[Placement], hands: list, rng, light,
            hand_scale: float = 1.0) -> np.ndarray:
    frame = bg.copy()
    h, w = frame.shape[:2]
    for top, pl in zip(tops, places):
        warped = cv2.warpPerspective(top, pl.H(), (w, h))
        mask = cv2.warpPerspective(np.full(top.shape[:2], 255, np.uint8), pl.H(), (w, h))
        frame[mask > 0] = warped[mask > 0]
    for hand in hands:
        if hand is None:
            continue
        (hx, hy), (ex, ey), carried = hand
        s = hand_scale  # a hand is about 1.6 squares wide whatever the board's size in the picture
        cv2.line(frame, (int(ex), int(ey)), (int(hx), int(hy)), SKIN, max(2, int(46 * s)), cv2.LINE_AA)  # arm
        cv2.ellipse(frame, (int(hx), int(hy)), (int(44 * s), int(34 * s)), 0, 0, 360, SKIN, -1, cv2.LINE_AA)  # hand
        if carried is not None:
            col = (236, 240, 242) if carried.color == chess.WHITE else (32, 30, 34)
            cv2.circle(frame, (int(hx), int(hy + 10 * s)), max(2, int(16 * s)), col, -1, cv2.LINE_AA)
    frame = np.clip(frame.astype(np.float32) * light + rng.normal(0, 3.0, frame.shape), 0, 255).astype(np.uint8)
    return frame


def render_games(path: str, games: list[list[str]], fps: int = 10, size=(1280, 720),
                 places: list[Placement] | None = None, seed: int = 3, hold: int = 0,
                 light_drift: float = 0.0, leans: list[Lean] | None = None, hand_scale: float = 1.0,
                 pattern: bool = False) -> dict:
    """Write a video of one or more games played move by move. Returns the true moves.

    hold: frames the hand stays completely still over the board mid-move (a hard case).
    light_drift: how much the room light changes from start to end (0.2 = 20 percent).
    """
    w, h = size
    rng = np.random.default_rng(seed)
    if places is None:
        places = default_places(len(games), size)
    bg = table(w, h, seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    light = (0.85 + 0.25 * (xx / w) - 0.1 * (yy / h))[..., None]
    boards = [chess.Board() for _ in games]
    lns = leans or [None] * len(games)
    truths = [[] for _ in games]
    done_at = []      # frame number when each ply's hands have left the boards (when a player would press)
    count = [0]
    vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))

    def still(n):
        tops = [draw_top(b, lean=ln, pattern=pattern) for b, ln in zip(boards, lns)]
        drift = 1.0 + light_drift * ply / max(longest, 1)
        for _ in range(n):
            vw.write(compose(bg, tops, places, [], rng, light * drift, hand_scale))
            count[0] += 1

    ply = 0
    longest = max(len(g) for g in games)
    still(int(1.5 * fps))
    while ply < longest:
        # every board with a move at this ply moves at the same time (tournament style)
        plans = []
        for i, g in enumerate(games):
            if ply < len(g):
                mv = boards[i].parse_san(g[ply])
                truths[i].append(boards[i].san(mv))
                plans.append((i, mv))
        drift = 1.0 + light_drift * ply / max(longest, 1)
        count[0] += _animate(vw, bg, boards, places, plans, rng, light * drift, fps, hold, lns, hand_scale, pattern)
        done_at.append(count[0])
        still(int(1.0 * fps))
        ply += 1
    vw.release()
    return {"fps": fps, "games": truths, "done_at": done_at}


def _animate(vw, bg, boards, places, plans, rng, light, fps, hold=0, lns=None, hand_scale=1.0, pattern=False):
    """Hand comes in from the near edge, picks up, carries, puts down, leaves."""
    steps = int(1.2 * fps)
    pushed: set[int] = set()
    written = 0
    for f in range(steps + 1):
        s = f / steps
        tops, hands = [], []
        for i, b in enumerate(boards):
            plan = next((p for p in plans if p[0] == i), None)
            if plan is None:
                tops.append(draw_top(b, lean=lns[i] if lns else None, pattern=pattern))
                hands.append(None)
                continue
            mv = plan[1]
            pl = places[i]
            a = np.array(square_centre_top(mv.from_square))
            z = np.array(square_centre_top(mv.to_square))
            edge = np.array([SIDE / 2, SIDE + 260.0])  # player's side, off the board
            if s < 0.3:
                pos, lifted, carried = edge + (a - edge) * (s / 0.3), None, None
            elif s < 0.7:
                pos, lifted, carried = a + (z - a) * ((s - 0.3) / 0.4), mv.from_square, b.piece_at(mv.from_square)
            else:
                pos, lifted, carried = z + (edge - z) * ((s - 0.7) / 0.3), None, None
                if i not in pushed:
                    b.push(mv)
                    pushed.add(i)
            # the rook moves too when castling: draw the board as after the move once the king is down
            tops.append(draw_top(b, lifted=lifted, lean=lns[i] if lns else None, pattern=pattern))
            hp = pl.to_frame(pos)
            ep = pl.to_frame(edge + np.array([0, 300.0]))
            hands.append((hp, ep, carried))
        vw.write(compose(bg, tops, places, hands, rng, light, hand_scale))
        written += 1
        if hold and f == int(0.5 * steps):
            for _ in range(hold):  # hand frozen mid-move: same picture, fresh camera noise
                vw.write(compose(bg, tops, places, hands, rng, light, hand_scale))
                written += 1
    return written


def default_places(n: int, size) -> list[Placement]:
    w, h = size
    if n == 1:
        return [Placement(np.float32([[420, 120], [900, 140], [980, 640], [330, 620]]))]
    return [Placement(np.float32([[90, 150], [570, 135], [610, 610], [50, 630]])),
            Placement(np.float32([[690, 140], [1170, 160], [1230, 625], [660, 610]]))][:n]
