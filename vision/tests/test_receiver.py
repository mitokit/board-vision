"""The Mac receiver, with a fake phone sending frames in BoardCam's format. Run: python3 -m pytest -q tests/test_receiver.py"""
import json
import os
import socket
import struct
import sys
import tempfile
import threading

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boardvision.receiver import serve  # noqa: E402


def fake_phone(port, frames=3):
    s = socket.create_connection(("127.0.0.1", port))
    for i in range(frames):
        img = np.full((960, 1280, 3), 40 * i, np.uint8)
        ok, jpg = cv2.imencode(".jpg", img)
        depth = np.full((192, 256), 0.6 + 0.01 * i, "<f4")
        conf = np.full((192, 256), 2, np.uint8)
        header = {"t": 1.5 + i, "jpeg_bytes": len(jpg), "image": [1280, 960], "intrinsics": [1000.0, 1000.0, 640.0, 480.0],
                  "depth": [256, 192], "depth_bytes": depth.nbytes, "confidence_bytes": conf.nbytes, "exposure_locked": True}
        h = json.dumps(header).encode()
        s.sendall(struct.pack(">I", len(h)) + h + jpg.tobytes() + depth.tobytes() + conf.tobytes())
    s.close()


def test_receiver_saves_frames():
    out = tempfile.mkdtemp()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0)); port = probe.getsockname()[1]
    ready = threading.Event()
    th = threading.Thread(target=serve, args=(out, port, 3, ready.set), daemon=True)
    th.start(); ready.wait(5)
    fake_phone(port, 3)
    th.join(10)
    files = sorted(os.listdir(out))
    assert "00003.jpg" in files and "00003-depth.npy" in files and "00003-confidence.npy" in files
    d = np.load(os.path.join(out, "00002-depth.npy"))
    assert d.shape == (192, 256) and abs(float(d[0, 0]) - 0.61) < 1e-6
    lines = open(os.path.join(out, "frames.jsonl")).read().splitlines()
    assert len(lines) == 3 and json.loads(lines[2])["t"] == 3.5
