"""The camera wait added on 30 Dec: a slow first picture (the iPhone) and dropped frames must not stop the recorder."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
import cv2
from boardvision import live, synth


class SlowCam:
    """Pretends to be the iPhone: nothing for the first reads, then pictures, with gaps."""
    def __init__(self, frames, blank_first=20, gap_every=7):
        self.frames, self.i, self.reads, self.blank_first, self.gap_every = frames, 0, 0, blank_first, gap_every
    def isOpened(self): return True
    def set(self, *a): return True
    def get(self, *a): return 10.0
    def release(self): pass
    def read(self):
        self.reads += 1
        if self.reads <= self.blank_first or self.reads % self.gap_every == 0 or self.i >= len(self.frames):
            return False, None
        f = self.frames[self.i]; self.i += 1
        return True, f


def test_first_frame_waits(monkeypatch):
    monkeypatch.setattr(live.time, "sleep", lambda s: None)
    assert live.first_frame(SlowCam([np.zeros((10, 10, 3), np.uint8)], blank_first=5), 15.0) is not None


def test_recorder_survives_slow_start_and_drops(tmp_path, monkeypatch):
    synth.render_games(str(tmp_path / "game.mp4"), [["e4", "e5"]], fps=10)
    p = synth.default_places(1, (1280, 720))[0]
    B, S = synth.BORD, synth.SIDE
    (tmp_path / "corners.json").write_text(json.dumps(
        [[list(map(float, p.to_frame(pt))) for pt in [(B, B), (S - B, B), (S - B, S - B), (B, S - B)]]]))
    src = cv2.VideoCapture(str(tmp_path / "game.mp4")); frames = []
    while True:
        ok, f = src.read()
        if not ok: break
        frames.append(f)
    cam = SlowCam(frames)
    monkeypatch.setattr(live.cv2, "VideoCapture", lambda *a, **k: cam)
    monkeypatch.setattr(live.time, "sleep", lambda s: None)
    live.main(['--camera', '0', '--clock', 'none', '--headless', '--corners', str(tmp_path / "corners.json"),
               '--boards', '1', '--out', str(tmp_path / "out")])
    assert cam.i == len(frames), "every picture the camera sent was used"
