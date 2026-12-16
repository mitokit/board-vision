"""Run the tracker on a hand-held real clip: steady every frame against one reference frame first.

A hand-held phone drifts by hundreds of pixels, and the tracker assumes the camera stays put. Each frame is lined
up with the reference frame by matching features on the table and boards (ORB, RANSAC homography), so the
board corners marked once in the reference frame stay valid. The same steadying will cover a knocked stand.

    python3 -m experiments.real_clip CLIP.mp4 --ref 100 --start 90 --end 400 --corners '[[[x,y],...4], ...]'

Footage of real games stays out of git (repo rule); only this script and the numbers go in.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boardvision.run import track_video  # noqa: E402
from boardvision.tracker import TrackerConfig  # noqa: E402


def steady(src: str, out: str, ref_i: int, start: int, end: int) -> dict:
    cap = cv2.VideoCapture(src)
    fps = cap.get(cv2.CAP_PROP_FPS) or 10
    frames = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        frames.append(f)
    h, w = frames[0].shape[:2]
    orb = cv2.ORB_create(3000)
    bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
    s = 0.5

    def feats(f):
        return orb.detectAndCompute(cv2.cvtColor(cv2.resize(f, None, fx=s, fy=s), cv2.COLOR_BGR2GRAY), None)

    kr, dr = feats(frames[ref_i])
    vw = cv2.VideoWriter(out, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    last, weak = np.eye(3), 0
    scale = np.diag([1 / s, 1 / s, 1.0]) @ np.eye(3)
    for i in range(start, min(end, len(frames))):
        k, d = feats(frames[i])
        H = None
        if d is not None and len(k) > 20:
            m = bf.match(d, dr)
            if len(m) > 30:
                a = np.float32([k[x.queryIdx].pt for x in m]); b = np.float32([kr[x.trainIdx].pt for x in m])
                H, inl = cv2.findHomography(a, b, cv2.RANSAC, 3.0)
                if H is None or inl.sum() < 150:
                    H = None
        if H is None:
            weak += 1
            H = last
        else:
            H = scale @ H @ np.linalg.inv(scale)   # from half-size coordinates back to full size
            last = H
        vw.write(cv2.warpPerspective(frames[i], H, (w, h)))
    vw.release()
    return {"frames": end - start, "weak_frames": weak, "fps": fps}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clip"); ap.add_argument("--ref", type=int, required=True)
    ap.add_argument("--start", type=int, required=True); ap.add_argument("--end", type=int, required=True)
    ap.add_argument("--corners", required=True); ap.add_argument("--mode", default="change")
    ap.add_argument("--keep", help="write the steadied video here")
    a = ap.parse_args()
    out = a.keep or os.path.join(tempfile.mkdtemp(), "steady.mp4")
    info = steady(a.clip, out, a.ref, a.start, a.end)
    res = track_video(out, corners=json.loads(a.corners), cfg=TrackerConfig(mode=a.mode))
    print(json.dumps(info))
    for b in res["boards"]:
        print(f"board {b['board']}: {' '.join(b['moves'])}")
        for n in b["notes"]:
            print("   ", n)


if __name__ == "__main__":
    main()
