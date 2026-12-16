"""Depth reader on synthetic LiDAR depth maps (ray-cast board and cylinder pieces, 256 x 192 like the iPhone's).
Run: python3 -m pytest -q tests/test_depth.py"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boardvision.depth import square_heights  # noqa: E402

SQ = 0.055                 # square size, metres
L = 8 * SQ
W, H = 256, 192            # iPhone LiDAR depth map size
FX = FY = 213.0            # about 62 degrees across, like the wide camera
CX, CY = W / 2, H / 2


def camera(height, offset=(0.0, 0.0), tilt_deg=0.0):
    """Camera above the board centre (plus offset), looking down, tipped by tilt_deg about the x axis."""
    C = np.array([L / 2 + offset[0], L / 2 + offset[1], height])
    base = np.array([[1, 0, 0], [0, -1, 0], [0, 0, -1]], float)   # camera x, y, z axes in world terms (columns)
    a = np.radians(tilt_deg)
    tip = np.array([[1, 0, 0], [0, np.cos(a), -np.sin(a)], [0, np.sin(a), np.cos(a)]])
    return C, base @ tip


def render(pieces, C, R, noise=0.0, dropout=0.0, seed=0):
    """Depth (z in camera terms) of the first thing each pixel's ray hits: the table plane z=0 or a cylinder."""
    u, v = np.meshgrid(np.arange(W) + 0.5, np.arange(H) + 0.5)
    dc = np.stack([(u - CX) / FX, (v - CY) / FY, np.ones_like(u)], -1)       # ray in camera terms, z = 1
    dw = dc @ R.T                                                            # same ray in world terms
    t = -C[2] / dw[..., 2]                                                   # hits the table
    for (px, py, r, hgt) in pieces:
        ox, oy = C[0] - px, C[1] - py
        a = dw[..., 0] ** 2 + dw[..., 1] ** 2
        b = 2 * (ox * dw[..., 0] + oy * dw[..., 1])
        c = ox ** 2 + oy ** 2 - r ** 2
        disc = b ** 2 - 4 * a * c
        with np.errstate(invalid="ignore"):
            ts = (-b - np.sqrt(disc)) / (2 * a)
        z = C[2] + ts * dw[..., 2]
        side = (disc > 0) & (ts > 0) & (z >= 0) & (z <= hgt)
        t = np.where(side & (ts < t), ts, t)
        tt = (hgt - C[2]) / dw[..., 2]
        hx, hy = C[0] + tt * dw[..., 0] - px, C[1] + tt * dw[..., 1] - py
        top = (tt > 0) & (hx ** 2 + hy ** 2 <= r ** 2)
        t = np.where(top & (tt < t), tt, t)
    rng = np.random.default_rng(seed)
    depth = t + rng.normal(0, noise, t.shape) if noise else t.copy()
    if dropout:
        depth[rng.random(t.shape) < dropout] = np.nan
    return depth.astype(np.float32)


def corners_px(C, R):
    pts = np.array([[0, 0, 0], [L, 0, 0], [L, L, 0], [0, L, 0]], float)
    cam = (pts - C) @ R
    return np.column_stack([FX * cam[:, 0] / cam[:, 2] + CX, FY * cam[:, 1] / cam[:, 2] + CY])


HEIGHTS = {0: [0.055, 0.065, 0.07, 0.085, 0.095, 0.07, 0.065, 0.055], 1: [0.05] * 8}


def start_pieces():
    out, truth = [], np.zeros((8, 8), bool)
    for row in (0, 1, 6, 7):
        for col in range(8):
            hgt = HEIGHTS[0][col] if row in (0, 7) else HEIGHTS[1][col]
            out.append(((col + .5) * SQ, (row + .5) * SQ, 0.016, hgt))
            truth[row, col] = True
    return out, truth


def check(C, R, pieces, truth, **kw):
    depth = render(pieces, C, R, **kw)
    res = square_heights(depth, (FX, FY, CX, CY), corners_px(C, R))
    right = int((res["occupied"] == truth).sum())
    return right, res


def test_straight_down():
    pieces, truth = start_pieces()
    C, R = camera(0.6)
    right, res = check(C, R, pieces, truth)
    assert right == 64, res["heights"].round(3)
    assert abs(res["heights"][0, 4] - 0.095) < 0.012       # the king's height comes back within about 1 cm


def test_at_an_angle_no_lean_problem():
    # camera beside the board, tipped 25 degrees towards it: on the camera reader, pieces would lean
    pieces, truth = start_pieces()
    C, R = camera(0.7, offset=(0.0, -0.33), tilt_deg=25)
    right, res = check(C, R, pieces, truth)
    assert right == 64, res["heights"].round(3)


def test_noise_and_gaps():
    pieces, truth = start_pieces()
    C, R = camera(0.6)
    right, res = check(C, R, pieces, truth, noise=0.005, dropout=0.1, seed=3)
    assert right == 64, res["heights"].round(3)


def test_a_move_shows():
    pieces, truth = start_pieces()
    # the pawn on row 1, col 4 (e2) goes to row 3, col 4 (e4)
    pieces = [p for p in pieces if not (abs(p[0] - 4.5 * SQ) < 1e-9 and abs(p[1] - 1.5 * SQ) < 1e-9)]
    pieces.append((4.5 * SQ, 3.5 * SQ, 0.016, 0.05))
    truth[1, 4] = False
    truth[3, 4] = True
    C, R = camera(0.6)
    right, res = check(C, R, pieces, truth, noise=0.005, seed=4)
    assert right == 64, res["heights"].round(3)


def test_from_higher_up():
    # one phone over three boards would be about 1.8 m up: how far does depth alone reach?
    pieces, truth = start_pieces()
    C, R = camera(1.8)
    right, res = check(C, R, pieces, truth, noise=0.01, seed=5)
    print("from 1.8 m:", right, "of 64; fewest depth points on a square:", int(res["counts"].min()))
    assert right >= 60
