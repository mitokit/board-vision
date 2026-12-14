"""Read the 64 squares of a top-down board image: empty, white piece or black piece.

The classifier learns from the board itself: at the start of a game every
square's contents are known (pieces on ranks 1, 2, 7 and 8), so we take one
look at the starting position and store what "empty", "white piece" and
"black piece" look like on light and on dark squares. That copes with
different boards, pieces and lighting without any training data (GENERATED
design; it cannot tell a knight from a bishop, only colours; see docs/plan.md).
"""
from __future__ import annotations

from dataclasses import dataclass

import chess
import cv2
import numpy as np

EMPTY, WHITE, BLACK = 0, 1, 2
SYMBOL = {EMPTY: ".", WHITE: "W", BLACK: "B"}

# canonical layout: row 0 is rank 8, column 0 is file a (white at the bottom)
CANON = np.array([[chess.square(c, 7 - r) for c in range(8)] for r in range(8)])
PARITY = (np.add.outer(np.arange(8), np.arange(8)) % 2).astype(int)  # same for every rotation


def square_map(k: int) -> np.ndarray:
    """For orientation k, the chess square shown at each (row, col) of the top-down image."""
    return np.rot90(CANON, k)


def features(top: np.ndarray) -> np.ndarray:
    """64 x 7 features per square: centre brightness, its spread, two colour channels, edge density,
    darkest-tenth brightness, and share of very dark pixels."""
    n = top.shape[0]
    cell = n / 8.0
    lab = cv2.cvtColor(top, cv2.COLOR_BGR2LAB).astype(np.float32)
    edges = cv2.Canny(cv2.cvtColor(top, cv2.COLOR_BGR2GRAY), 60, 160)
    out = np.zeros((64, 7), np.float32)
    for r in range(8):
        for c in range(8):
            y0, x0 = int(r * cell + cell * .22), int(c * cell + cell * .22)
            y1, x1 = int(r * cell + cell * .78), int(c * cell + cell * .78)
            p = lab[y0:y1, x0:x1]
            L = p[..., 0]
            out[r * 8 + c] = (L.mean(), L.std(), p[..., 1].mean(), p[..., 2].mean(),
                              (edges[y0:y1, x0:x1] > 0).mean() * 100,
                              np.percentile(L, 10), (L < 80).mean() * 100)
    return out


def labels_for(board: chess.Board, k: int) -> np.ndarray:
    """What the 8x8 top-down grid should show for `board` seen in orientation k."""
    m = square_map(k)
    g = np.zeros((8, 8), int)
    for r in range(8):
        for c in range(8):
            p = board.piece_at(int(m[r, c]))
            g[r, c] = EMPTY if p is None else (WHITE if p.color == chess.WHITE else BLACK)
    return g


@dataclass
class Calibration:
    orientation: int          # 0..3, how the board is turned in the image
    centroids: np.ndarray     # [parity, label, feature]
    scale: np.ndarray         # feature scale for distances
    fit: float                # how cleanly the start position separated (lower is better)

    def distances(self, top: np.ndarray) -> np.ndarray:
        f = features(top) / self.scale
        par = PARITY.reshape(-1)
        d = np.linalg.norm(f[:, None, :] - self.centroids[par] / self.scale, axis=2)  # 64 x 3
        return d.reshape(8, 8, 3)

    def separation(self) -> np.ndarray:
        """For light and dark squares, the distance between the two most alike learned looks."""
        out = np.zeros(2, np.float32)
        for p in (0, 1):
            c = self.centroids[p] / self.scale
            out[p] = min(np.linalg.norm(c[i] - c[j]) for i in range(3) for j in range(i + 1, 3))
        return out

    def classify(self, top: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Return (labels 8x8, confidence 8x8). Confidence is the gap to the runner-up label."""
        d = self.distances(top)
        lab = d.argmin(axis=2)
        srt = np.sort(d, axis=2)
        return lab, srt[..., 1] - srt[..., 0]

    def update(self, top: np.ndarray, labels: np.ndarray, rate: float = 0.1) -> None:
        """Nudge the stored looks towards a confirmed position (copes with light changing)."""
        f = features(top)
        for p in (0, 1):
            for lab in (EMPTY, WHITE, BLACK):
                sel = (PARITY.reshape(-1) == p) & (labels.reshape(-1) == lab)
                if sel.any():
                    self.centroids[p, lab] = (1 - rate) * self.centroids[p, lab] + rate * f[sel].mean(axis=0)


def calibrate(top: np.ndarray, board: chess.Board | None = None) -> Calibration:
    """Learn from a board in a known position (the starting position by default)."""
    board = board or chess.Board()
    f = features(top)
    scale = f.std(axis=0) + 1e-3
    best: Calibration | None = None
    for k in range(4):
        lab = labels_for(board, k).reshape(-1)
        par = PARITY.reshape(-1)
        cents = np.zeros((2, 3, f.shape[1]), np.float32)
        spread = 0.0
        ok = True
        for p in (0, 1):
            for l in (EMPTY, WHITE, BLACK):
                sel = (par == p) & (lab == l)
                if not sel.any():
                    ok = False
                    continue
                cents[p, l] = f[sel].mean(axis=0)
                spread += (((f[sel] - cents[p, l]) / scale) ** 2).sum()
        if not ok:
            continue
        # white pieces must look lighter than black pieces, otherwise this is the board turned round
        if cents[:, WHITE, 0].mean() <= cents[:, BLACK, 0].mean():
            continue
        cal = Calibration(k, cents, scale, spread / 64)
        if best is None or cal.fit < best.fit:
            best = cal
    if best is None:
        raise ValueError("Could not match the starting position: check the board is set up and fully visible.")
    return best


def snapshot_labels(top: np.ndarray) -> np.ndarray:
    """Best guess with no calibration: empty / light piece / dark piece for one still image.

    For light and for dark squares separately: squares with far more very dark
    pixels than usual are black pieces; of the rest, the commonest look is taken
    as "bare square" (true for most real positions, which have more empty
    squares than pieces) and Otsu's threshold splits bare squares from white
    pieces by how different they look. Rougher than the calibrated tracker
    (GENERATED heuristic).
    """
    f = features(top)
    scale = f.std(axis=0) + 1e-3
    par = PARITY.reshape(-1)
    lab = np.zeros(64, int)
    for p in (0, 1):
        idx = np.where(par == p)[0]
        base = np.median(f[idx], axis=0)
        # 1) black pieces: much more very-dark area than the bare square
        black = f[idx, 6] - base[6] > 20
        lab[idx[black]] = BLACK
        # 2) among the rest, split bare squares from white pieces by distance from the bare look
        rest = idx[~black]
        if len(rest) < 4:
            continue
        base = np.median(f[rest], axis=0)
        dist = np.linalg.norm((f[rest] - base) / scale, axis=1)
        d8 = np.clip(dist / max(dist.max(), 1e-3) * 255, 0, 255).astype(np.uint8)
        t, _ = cv2.threshold(d8, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        if dist.max() > 1.0:  # otherwise everything left is bare board
            lab[rest[d8 > t]] = WHITE
    return lab.reshape(8, 8)


def grid_text(labels: np.ndarray) -> str:
    return "\n".join("".join(SYMBOL[int(v)] for v in row) for row in labels)
