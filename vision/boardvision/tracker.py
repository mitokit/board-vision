"""Follow one game on one board, frame by frame, and work out the moves.

How it decides a move was made (GENERATED design):
- While anything is moving over the board (a hand), it waits.
- Once the board has been still for a short time and no hand is in view, it
  reads the 64 squares (empty / white / black).
- If that differs from the position it believes, it tries every legal move
  (python-chess knows castling, en passant and promotion) and keeps the one
  whose result best matches what the camera sees. If no single move fits, it
  tries two moves in a row (in case both players moved during one occlusion).
- It records the time of each move, so the same camera can act as a clock.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import chess
import chess.pgn
import cv2
import numpy as np

from .squares import PARITY, Calibration, calibrate, labels_for

SIZE = 640


@dataclass
class MoveEvent:
    ply: int
    san: str
    uci: str
    t: float           # seconds into the video when the move was confirmed
    cost: float        # how far the camera view was from the expected position (0 = perfect)


@dataclass
class TrackerConfig:
    motion_threshold: float = 4.0   # grey-level change in the busiest square between frames that counts as movement
    still_frames: int = 4           # frames the board must be still before it is read
    max_cost: float = 1.0           # largest mismatch accepted for a move (in squares, weighted)
    occluded_factor: float = 1.0    # a square further from every known look than the gap between looks is treated as covered
    min_margin: float = 0.75        # best move must beat the runner-up by this much
    skin_rise: float | None = None  # off by default: wooden boards look like skin; set e.g. 0.03 for dark/plastic boards
    adapt_rate: float = 0.05        # how fast the stored square looks follow lighting changes


def skin_fraction(top: np.ndarray) -> float:
    ycc = cv2.cvtColor(top, cv2.COLOR_BGR2YCrCb)
    m = cv2.inRange(ycc, (0, 138, 80), (255, 178, 125))
    return float((m > 0).mean())


def _hms(sec: float) -> str:
    sec = max(sec, 0.0)
    return f"{int(sec // 3600)}:{int(sec % 3600 // 60):02d}:{sec % 60:04.1f}"


@dataclass
class BoardTracker:
    cfg: TrackerConfig = field(default_factory=TrackerConfig)
    board: chess.Board = field(default_factory=chess.Board)
    cal: Calibration | None = None
    moves: list[MoveEvent] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    _prev: np.ndarray | None = None
    _still: int = 0
    _checked_since_motion: bool = True
    _skin0: float = 0.0
    _last_uncertain: float = -1.0

    def start(self, top: np.ndarray, t: float = 0.0) -> None:
        self.cal = calibrate(top, self.board)
        self._skin0 = skin_fraction(top)
        self._prev = self._small(top)
        self.notes.append(f"{t:.1f}s calibrated, orientation {self.cal.orientation}, fit {self.cal.fit:.2f}")

    @staticmethod
    def _small(top: np.ndarray) -> np.ndarray:
        return cv2.resize(cv2.cvtColor(top, cv2.COLOR_BGR2GRAY), (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32)

    def _cost(self, d: np.ndarray, target: np.ndarray) -> float:
        """Weighted count of squares where the camera disagrees with `target`."""
        best = d.min(axis=2)
        want = np.take_along_axis(d, target[..., None], axis=2)[..., 0]
        # 0 when the target label is the closest look; grows with how much closer another label is
        return float(np.clip((want - best) / (np.median(best) + 1e-3), 0, 3).sum())

    def update(self, top: np.ndarray, t: float) -> MoveEvent | None:
        assert self.cal is not None, "call start() first"
        small = self._small(top)
        diff = np.abs(small - self._prev).reshape(8, 8, 8, 8).mean(axis=(1, 3))  # per square
        motion = float(diff.max())
        self._prev = small
        hand = self.cfg.skin_rise is not None and skin_fraction(top) - self._skin0 > self.cfg.skin_rise
        if motion > self.cfg.motion_threshold or hand:
            self._still = 0
            self._checked_since_motion = False
            return None
        self._still += 1
        if self._checked_since_motion or self._still < self.cfg.still_frames:
            return None
        self._checked_since_motion = True
        return self._read(top, t)

    def _read(self, top: np.ndarray, t: float) -> MoveEvent | None:
        k = self.cal.orientation
        d = self.cal.distances(top)
        nearest = d.min(axis=2)
        covered = nearest > self.cfg.occluded_factor * self.cal.separation()[PARITY]
        if covered.any():
            # something on the board looks like nothing we know (a hand, a sleeve): wait for it to go
            self._checked_since_motion = False
            return None
        now = labels_for(self.board, k)
        if self._cost(d, now) <= self.cfg.max_cost / 2:
            self.cal.update(top, now, self.cfg.adapt_rate)
            return None  # a hand came and went, nothing changed
        scored = self._candidates(d, k)
        if (not scored or scored[0][0] > self.cfg.max_cost) and self.moves:
            # maybe the last move we accepted was wrong (read while a hand hid part of the board):
            # try again from the position before it
            undone = self.board.pop()
            retry = self._candidates(d, k)
            if retry and retry[0][0] <= self.cfg.max_cost and retry[0][1][0] != undone:
                wrong = self.moves.pop()
                self.notes.append(f"{t:.1f}s took back {wrong.san} (read at {wrong.t:.1f}s): the board now fits another move better")
                scored = retry
            else:
                self.board.push(undone)
        if not scored:
            return None
        best = scored[0]
        margin = (scored[1][0] - best[0]) if len(scored) > 1 else 99.0
        if best[0] > self.cfg.max_cost or margin < self.cfg.min_margin:
            if t - self._last_uncertain > 1.0:
                self.notes.append(f"{t:.1f}s position changed but no move fits well "
                                  f"(best {self.board.san(best[1][0])} cost {best[0]:.2f}, margin {margin:.2f}); waiting")
                self._last_uncertain = t
            self._checked_since_motion = False  # look again on the next still frames
            return None
        ev = None
        for mv in best[1]:
            san = self.board.san(mv)
            self.board.push(mv)
            ev = MoveEvent(len(self.board.move_stack), san, mv.uci(), t, best[0])
            self.moves.append(ev)
        self.cal.update(top, labels_for(self.board, k), self.cfg.adapt_rate)
        return ev

    def _candidates(self, d: np.ndarray, k: int) -> list:
        """Legal moves from the current position, best fit first; two-move sequences if no single move fits."""
        scored = []
        for mv in self.board.legal_moves:
            if mv.promotion not in (None, chess.QUEEN):
                continue  # the camera only sees colours, so assume a queen (see docs/plan.md)
            self.board.push(mv)
            scored.append((self._cost(d, labels_for(self.board, k)), [mv]))
            self.board.pop()
        scored.sort(key=lambda x: x[0])
        if not scored or scored[0][0] > self.cfg.max_cost:
            two = self._two_ply(d, k)
            if two and (not scored or two[0][0] < scored[0][0]):
                scored = two
        return scored

    def _two_ply(self, d: np.ndarray, k: int) -> list:
        out = []
        for m1 in list(self.board.legal_moves):
            if m1.promotion not in (None, chess.QUEEN):
                continue
            self.board.push(m1)
            for m2 in list(self.board.legal_moves):
                if m2.promotion not in (None, chess.QUEEN):
                    continue
                self.board.push(m2)
                out.append((self._cost(d, labels_for(self.board, k)) + 0.5, [m1, m2]))  # small penalty: prefer one move
                self.board.pop()
            self.board.pop()
        out.sort(key=lambda x: x[0])
        return out[:5]

    # ---- outputs -------------------------------------------------------
    def clock(self) -> dict:
        """Time each side spent per move, from the confirmed move times (the 'camera clock')."""
        times = {"white": [], "black": []}
        prev = 0.0
        for ev in self.moves:
            side = "white" if ev.ply % 2 == 1 else "black"
            times[side].append(round(ev.t - prev, 1))
            prev = ev.t
        return {s: {"per_move": v, "total": round(sum(v), 1)} for s, v in times.items()}

    def pgn(self, event: str = "Board vision prototype", board_no: int = 1) -> str:
        game = chess.pgn.Game()
        game.headers["Event"] = event
        game.headers["Board"] = str(board_no)
        node = game
        prev = 0.0
        for ev in self.moves:
            node = node.add_variation(chess.Move.from_uci(ev.uci))
            node.comment = f"[%emt {_hms(ev.t - prev)}]"
            prev = ev.t
        game.headers["Result"] = self.board.result(claim_draw=False) if self.board.is_game_over() else "*"
        return str(game)
