"""Find chessboards in a camera frame.

Approach (GENERATED design, classical computer vision, no machine learning yet):
1. Look for large four-sided outlines (contours) in the frame.
2. For each candidate, warp it to a square top-down image and search for the
   8x8 playing area inside it (boards usually have a border), scoring how well
   the cells alternate light/dark.
3. Keep the candidates that look like a chessboard, best first, without overlaps.

Works for several boards in one frame. If automatic finding fails, pass the
four corners by hand (see cli.py --corners).
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

WARP = 512  # size of the top-down image used for searching


@dataclass
class BoardQuad:
    corners: np.ndarray  # 4x2 float32, the playing area (8x8 squares), clockwise from top-left in the image
    score: float         # how chessboard-like it looked (higher is better)

    def homography(self, size: int) -> np.ndarray:
        dst = np.float32([[0, 0], [size, 0], [size, size], [0, size]])
        return cv2.getPerspectiveTransform(self.corners.astype(np.float32), dst)

    def warp(self, frame: np.ndarray, size: int = 640) -> np.ndarray:
        return cv2.warpPerspective(frame, self.homography(size), (size, size))

    def warp_with_margin(self, frame: np.ndarray, size: int = 640, margin: float = 0.15) -> np.ndarray:
        """The board plus a strip of table round it (margin as a share of the board's width), straightened.
        Used to see a hand or arm crossing the board's edge."""
        off = size * margin
        shift = np.array([[1, 0, off], [0, 1, off], [0, 0, 1]], np.float64)
        full = int(round(size + 2 * off))
        return cv2.warpPerspective(frame, shift @ self.homography(size), (full, full))


def order_corners(pts: np.ndarray) -> np.ndarray:
    """Order 4 points clockwise starting top-left (in image coordinates)."""
    pts = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    c = pts.mean(axis=0)
    ang = np.arctan2(pts[:, 1] - c[1], pts[:, 0] - c[0])
    pts = pts[np.argsort(ang)]  # clockwise in image coords (y down)
    start = np.argmin(pts.sum(axis=1))  # top-left has the smallest x+y
    return np.roll(pts, -start, axis=0)


def checker_score(top: np.ndarray, inset: float) -> float:
    """How strongly the 8x8 cells inside `top` (cut `inset` in from each edge) alternate.

    Uses the median brightness of each cell's centre, then compares the two
    parities with robust statistics so that pieces on squares do not spoil it.
    """
    g = top if top.ndim == 2 else cv2.cvtColor(top, cv2.COLOR_BGR2GRAY)
    n = g.shape[0]
    a, b = int(n * inset), int(n * (1 - inset))
    if b - a < 64:
        return 0.0
    cell = (b - a) / 8.0
    vals = np.zeros((8, 8), np.float32)
    for r in range(8):
        for c in range(8):
            y0, x0 = a + r * cell, a + c * cell
            p = g[int(y0 + cell * .12):int(y0 + cell * .88), int(x0 + cell * .12):int(x0 + cell * .88)]
            vals[r, c] = np.median(p)
    par = (np.add.outer(np.arange(8), np.arange(8)) % 2).astype(bool)
    d = abs(np.median(vals[par]) - np.median(vals[~par]))
    # agreement: share of cells on the "right" side of the midpoint for their parity
    mid = (np.median(vals[par]) + np.median(vals[~par])) / 2
    hi_par = np.median(vals[par]) > np.median(vals[~par])
    agree = np.mean(np.where(par, vals > mid, vals < mid)) if hi_par else np.mean(np.where(par, vals < mid, vals > mid))
    return float(d * max(agree - 0.5, 0) * 2)


def refine_inset(top: np.ndarray) -> tuple[float, float]:
    """Find the border width (as a share of the side) that best exposes the 8x8 grid."""
    best = (0.0, 0.0)
    for inset in np.arange(0.0, 0.16, 0.0025):
        s = checker_score(top, float(inset))
        if s > best[1]:
            best = (float(inset), s)
    return best


def _quad_candidates(frame: np.ndarray, min_area_frac: float) -> list[np.ndarray]:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    h, w = gray.shape
    min_area = min_area_frac * h * w
    out = []
    for lo, hi in ((30, 90), (50, 150)):
        edges = cv2.Canny(gray, lo, hi)
        edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=2)
        contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in contours:
            if cv2.contourArea(cnt) < min_area:
                continue
            hull = cv2.convexHull(cnt)
            peri = cv2.arcLength(hull, True)
            for eps in (0.02, 0.04, 0.06):
                approx = cv2.approxPolyDP(hull, eps * peri, True)
                if len(approx) == 4:
                    out.append(order_corners(approx.reshape(4, 2)))
                    break
    return out


def _inner_corners(outer: np.ndarray, inset: float) -> np.ndarray:
    """Map the inset square in warped space back to image corners."""
    dst = np.float32([[0, 0], [WARP, 0], [WARP, WARP], [0, WARP]])
    Hinv = cv2.getPerspectiveTransform(dst, outer.astype(np.float32))
    a, b = WARP * inset, WARP * (1 - inset)
    pts = np.float32([[a, a], [b, a], [b, b], [a, b]]).reshape(-1, 1, 2)
    return cv2.perspectiveTransform(pts, Hinv).reshape(4, 2)


def _overlap(q1: np.ndarray, q2: np.ndarray) -> float:
    a1, a2 = cv2.contourArea(q1), cv2.contourArea(q2)
    inter, _ = cv2.intersectConvexConvex(q1.astype(np.float32), q2.astype(np.float32))
    return inter / max(min(a1, a2), 1e-6)


def find_boards(frame: np.ndarray, max_boards: int = 4, min_area_frac: float = 0.02,
                min_score: float = 12.0) -> list[BoardQuad]:
    """Return the chessboards found in `frame`, best first."""
    found: list[BoardQuad] = []
    for quad in _quad_candidates(frame, min_area_frac):
        dst = np.float32([[0, 0], [WARP, 0], [WARP, WARP], [0, WARP]])
        top = cv2.warpPerspective(frame, cv2.getPerspectiveTransform(quad, dst), (WARP, WARP))
        inset, score = refine_inset(top)
        if score < min_score:
            continue
        found.append(BoardQuad(order_corners(_inner_corners(quad, inset)), score))
    found.sort(key=lambda b: -b.score)
    kept: list[BoardQuad] = []
    for b in found:
        if all(_overlap(b.corners, k.corners) < 0.3 for k in kept):
            kept.append(b)
        if len(kept) >= max_boards:
            break
    # left-to-right, then top-to-bottom, so board numbers stay stable
    kept.sort(key=lambda b: (round(b.corners[:, 1].mean() / 200), b.corners[:, 0].mean()))
    return kept
