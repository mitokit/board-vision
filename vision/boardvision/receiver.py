"""Receive the iPhone's stream (ios/BoardCam/Streamer.swift) on the Mac and save every frame.

Each message: 4-byte big-endian header length, a JSON header, then the JPEG image, the LiDAR depth map (32-bit
floats, metres, row by row) and its confidence (one byte per depth pixel, 0 low to 2 high), with the sizes given
in the header. Frames are saved as a session folder the rest of vision/ can read:

    session/00001.jpg  session/00001-depth.npy  session/00001-confidence.npy  session/frames.jsonl

Run on the Mac:  python3 -m boardvision receive session1
then type the address it prints into BoardCam on the iPhone and press Stream. Mac and iPhone must be on the
same network (the travel router); no internet is needed.
"""
from __future__ import annotations

import json
import os
import socket
import struct
import time

import numpy as np

PORT = 5577


def _read_exact(conn: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(min(1 << 20, n - len(buf)))
        if not chunk:
            raise ConnectionError("the phone closed the connection")
        buf.extend(chunk)
    return bytes(buf)


def read_message(conn: socket.socket) -> tuple[dict, bytes, np.ndarray | None, np.ndarray | None]:
    """One frame: header, JPEG bytes, depth (h x w, metres) and confidence (h x w), the last two when sent."""
    (hlen,) = struct.unpack(">I", _read_exact(conn, 4))
    if hlen > 1 << 20:
        raise ValueError("header too large: not a BoardCam stream")
    header = json.loads(_read_exact(conn, hlen))
    jpeg = _read_exact(conn, int(header["jpeg_bytes"]))
    depth = conf = None
    if "depth_bytes" in header:
        w, h = header["depth"]
        depth = np.frombuffer(_read_exact(conn, int(header["depth_bytes"])), dtype="<f4").reshape(h, w)
        if "confidence_bytes" in header:
            conf = np.frombuffer(_read_exact(conn, int(header["confidence_bytes"])), dtype=np.uint8).reshape(h, w)
    return header, jpeg, depth, conf


def local_addresses() -> list[str]:
    """This Mac's addresses on the local network, to type into the phone."""
    out = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.168.255.255", 1))   # no packet is sent: this only picks the network interface
        out.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            out.add(info[4][0])
    except OSError:
        pass
    return sorted(a for a in out if not a.startswith("127."))


def serve(out_dir: str, port: int = PORT, max_frames: int | None = None, ready=None) -> int:
    """Accept the phone, save frames until it stops (or max_frames), then wait for it again. Returns frames saved."""
    os.makedirs(out_dir, exist_ok=True)
    log = open(os.path.join(out_dir, "frames.jsonl"), "a")
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", port))
    srv.listen(1)
    if ready:
        ready()
    n = len([f for f in os.listdir(out_dir) if f.endswith(".jpg")])
    print(f"Listening on port {port}. Type one of these into BoardCam: {', '.join(local_addresses()) or 'this Mac IP'}")
    try:
        while max_frames is None or n < max_frames:
            conn, addr = srv.accept()
            print(f"Phone connected from {addr[0]}")
            t0, count = time.time(), 0
            try:
                while max_frames is None or n < max_frames:
                    header, jpeg, depth, conf = read_message(conn)
                    n += 1
                    count += 1
                    stem = os.path.join(out_dir, f"{n:05d}")
                    with open(stem + ".jpg", "wb") as f:
                        f.write(jpeg)
                    if depth is not None:
                        np.save(stem + "-depth.npy", depth)
                    if conf is not None:
                        np.save(stem + "-confidence.npy", conf)
                    log.write(json.dumps({"frame": n, **header}) + "\n")
                    log.flush()
                    if count % 30 == 0:
                        rate = count / max(time.time() - t0, 1e-6)
                        has = "with depth" if depth is not None else "no depth"
                        print(f"  {n} frames saved, {rate:.1f} a second, {has}")
            except (ConnectionError, ValueError) as e:
                print(f"Phone stopped: {e}")
            finally:
                conn.close()
    finally:
        srv.close()
        log.close()
    return n
