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


def draw_top(board: chess.Board, lifted: int | None = None, held_at: tuple | None = None, held=None) -> np.ndarray:
    img = np.zeros((SIDE, SIDE, 3), np.uint8)
    img[:] = BORDER
    for r in range(8):
        for c in range(8):
            col = LIGHT if (r + c) % 2 == 0 else DARK
            x, y = BORD + c * SQ, BORD + r * SQ
            img[y:y + SQ, x:x + SQ] = col
    for sq, p in board.piece_map().items():
        if sq == lifted:
            continue
        c, r = chess.square_file(sq), 7 - chess.square_rank(sq)
        _piece(img, (BORD + c * SQ + SQ // 2, BORD + r * SQ + SQ // 2), p)
    return img


def _piece(img, centre, p: chess.Piece) -> None:
    rad = RADIUS[p.piece_type]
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


def compose(bg: np.ndarray, tops: list[np.ndarray], places: list[Placement], hands: list, rng, light) -> np.ndarray:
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
        cv2.line(frame, (int(ex), int(ey)), (int(hx), int(hy)), SKIN, 46, cv2.LINE_AA)  # arm
        cv2.ellipse(frame, (int(hx), int(hy)), (44, 34), 0, 0, 360, SKIN, -1, cv2.LINE_AA)  # hand
        if carried is not None:
            col = (236, 240, 242) if carried.color == chess.WHITE else (32, 30, 34)
            cv2.circle(frame, (int(hx), int(hy) + 10), 16, col, -1, cv2.LINE_AA)
    frame = np.clip(frame.astype(np.float32) * light + rng.normal(0, 3.0, frame.shape), 0, 255).astype(np.uint8)
    return frame


def render_games(path: str, games: list[list[str]], fps: int = 10, size=(1280, 720),
                 places: list[Placement] | None = None, seed: int = 3, hold: int = 0,
                 light_drift: float = 0.0) -> dict:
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
    truths = [[] for _ in games]
    vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))

    def still(n):
        tops = [draw_top(b) for b in boards]
        drift = 1.0 + light_drift * ply / max(longest, 1)
        for _ in range(n):
            vw.write(compose(bg, tops, places, [], rng, light * drift))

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
        _animate(vw, bg, boards, places, plans, rng, light * drift, fps, hold)
        still(int(1.0 * fps))
        ply += 1
    vw.release()
    return {"fps": fps, "games": truths}


def _animate(vw, bg, boards, places, plans, rng, light, fps, hold=0):
    """Hand comes in from the near edge, picks up, carries, puts down, leaves."""
    steps = int(1.2 * fps)
    pushed: set[int] = set()
    for f in range(steps + 1):
        s = f / steps
        tops, hands = [], []
        for i, b in enumerate(boards):
            plan = next((p for p in plans if p[0] == i), None)
            if plan is None:
                tops.append(draw_top(b))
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
            tops.append(draw_top(b, lifted=lifted))
            hp = pl.to_frame(pos)
            ep = pl.to_frame(edge + np.array([0, 300.0]))
            hands.append((hp, ep, carried))
        vw.write(compose(bg, tops, places, hands, rng, light))
        if hold and f == int(0.5 * steps):
            for _ in range(hold):  # hand frozen mid-move: same picture, fresh camera noise
                vw.write(compose(bg, tops, places, hands, rng, light))


def default_places(n: int, size) -> list[Placement]:
    w, h = size
    if n == 1:
        return [Placement(np.float32([[420, 120], [900, 140], [980, 640], [330, 620]]))]
    return [Placement(np.float32([[90, 150], [570, 135], [610, 610], [50, 630]])),
            Placement(np.float32([[690, 140], [1170, 160], [1230, 625], [660, 610]]))][:n]
