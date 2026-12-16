"""Which squares hold a piece, from the iPhone's LiDAR depth map: works the same in any light, on any board pattern.

A piece stands 5 to 9.5 cm above the board, so it shows as height, not colour. Steps:
1. Turn every depth pixel into a 3D point with the camera's intrinsics (scaled to the depth map's size).
2. Fit the board's surface (a plane) to the points inside the board, ignoring the tallest ones (the pieces).
3. For every point, take its height above that plane and the spot on the plane directly below it. Using the
   spot below (not where the point appears in the picture) means a tall piece seen at an angle still counts on
   its own square: the lean that troubles the camera reader does not apply here.
4. Each square's height is a high percentile of the heights that land on it; above 2 cm means occupied.

Not yet tried on a real iPhone depth map: tested on synthetic depth maps only (tests/test_depth.py).
"""
from __future__ import annotations

import cv2
import numpy as np

OCCUPIED_M = 0.02   # a square holding anything taller than 2 cm counts as occupied (the shortest pawn is about 4.5 cm)


def back_project(depth: np.ndarray, intr: tuple[float, float, float, float]) -> np.ndarray:
    """h x w depth (metres) to h x w x 3 points in camera coordinates (x right, y down, z forward)."""
    fx, fy, cx, cy = intr
    h, w = depth.shape
    u, v = np.meshgrid(np.arange(w, dtype=np.float32) + 0.5, np.arange(h, dtype=np.float32) + 0.5)
    z = depth.astype(np.float32)
    return np.dstack([(u - cx) * z / fx, (v - cy) * z / fy, z])


def fit_plane(pts: np.ndarray, rounds: int = 4) -> tuple[np.ndarray, float]:
    """Plane n.x = d through the board surface, normal pointing towards the camera. Pieces stick up towards the
    camera, so after each fit the points well above the plane are dropped and the fit repeated."""
    keep = pts
    n, d = np.array([0, 0, -1.0]), 0.0
    for _ in range(rounds):
        c = keep.mean(axis=0)
        _, _, vt = np.linalg.svd(keep - c, full_matrices=False)
        n = vt[2]
        if n[2] > 0:            # make the normal point back towards the camera (which sits at the origin)
            n = -n
        d = float(n @ c)
        height = pts @ n - d
        cut = max(0.008, float(np.percentile(height, 60)))
        keep = pts[height < cut]
        if len(keep) < 50:
            break
    return n, d


def ray_to_plane(px: np.ndarray, intr, n: np.ndarray, d: float) -> np.ndarray:
    """Pixels (k x 2, in depth-map coordinates) to the 3D points where their rays meet the plane."""
    fx, fy, cx, cy = intr
    rays = np.column_stack([(px[:, 0] - cx) / fx, (px[:, 1] - cy) / fy, np.ones(len(px))])
    t = d / (rays @ n)
    return rays * t[:, None]


def square_heights(depth: np.ndarray, intr, corners_px: np.ndarray, confidence: np.ndarray | None = None,
                   min_conf: int = 1) -> dict:
    """Height of whatever stands on each of the 64 squares.

    depth: h x w metres; intr: fx, fy, cx, cy for the depth map; corners_px: the four corners of the 8x8 area in
    depth-map pixels, in order (a corner, then along one edge, the far corner, back along the other edge), the
    same order as the board's own grid rows and columns. Returns heights (8 x 8, metres), occupied (8 x 8 bool),
    counts (depth points per square) and the plane.
    """
    pts = back_project(depth, intr)
    h, w = depth.shape
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [np.round(corners_px).astype(np.int32)], 1)
    good = (mask > 0) & np.isfinite(depth) & (depth > 0.05)
    if confidence is not None:
        good &= confidence >= min_conf
    inside = pts[good]
    if len(inside) < 100:
        raise ValueError("too few depth points on the board: is it in view, and is the phone close enough?")
    n, d = fit_plane(inside)
    height = inside @ n - d
    foot = inside - height[:, None] * n          # the spot on the board directly below each point
    c3 = ray_to_plane(np.asarray(corners_px, np.float64), intr, n, d)
    U, V = c3[1] - c3[0], c3[3] - c3[0]
    A = np.column_stack([U, V])                  # foot - c0 = a*U + b*V, solved by least squares
    ab, *_ = np.linalg.lstsq(A, (foot - c3[0]).T, rcond=None)
    a, b = ab
    col = np.floor(a * 8).astype(int)
    row = np.floor(b * 8).astype(int)
    ok = (col >= 0) & (col < 8) & (row >= 0) & (row < 8)
    heights = np.zeros((8, 8), np.float32)
    counts = np.zeros((8, 8), np.int32)
    for r, c, hh in zip(row[ok], col[ok], height[ok]):
        counts[r, c] += 1
    flat = row[ok] * 8 + col[ok]
    hv = height[ok]
    for k in range(64):
        sel = hv[flat == k]
        if len(sel):
            heights[k // 8, k % 8] = float(np.percentile(sel, 90))
    return {"heights": heights, "occupied": heights > OCCUPIED_M, "counts": counts, "plane": (n, d)}


def intrinsics_for_depth(image_intr, image_size, depth_size):
    """The colour image's intrinsics scaled to the depth map (ARKit's depth map covers the same view)."""
    sx = depth_size[0] / image_size[0]
    sy = depth_size[1] / image_size[1]
    fx, fy, cx, cy = image_intr
    return fx * sx, fy * sy, cx * sx, cy * sy
