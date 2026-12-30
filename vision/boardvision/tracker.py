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

from .squares import PARITY, Calibration, calibrate, labels_for, square_map

SIZE = 640
PATCH = 16


def patches(top: np.ndarray) -> np.ndarray:
    """Each square's middle (70 percent), shrunk to 16x16 in Lab colour: 8 x 8 x 16 x 16 x 3.
    Used to see which squares changed, whatever the square's own pattern."""
    n = top.shape[0]
    cell = n / 8.0
    lab = cv2.cvtColor(cv2.GaussianBlur(top, (5, 5), 0), cv2.COLOR_BGR2LAB).astype(np.float32)
    out = np.zeros((8, 8, PATCH, PATCH, 3), np.float32)
    for r in range(8):
        for c in range(8):
            y0, x0 = int(r * cell + cell * .15), int(c * cell + cell * .15)
            y1, x1 = int(r * cell + cell * .85), int(c * cell + cell * .85)
            out[r, c] = cv2.resize(lab[y0:y1, x0:x1], (PATCH, PATCH), interpolation=cv2.INTER_AREA)
    return out


@dataclass
class MoveEvent:
    ply: int
    san: str
    uci: str
    t: float           # seconds into the video when the move was confirmed
    cost: float        # how far the camera view was from the expected position (0 = perfect)
    margin: float = 99.0                              # how much better than the next-best move it fitted
    flags: list[str] = field(default_factory=list)    # things a referee should confirm, e.g. "promotion"


@dataclass
class TrackerConfig:
    motion_threshold: float = 4.0   # grey-level change in the busiest square between frames that counts as movement
    still_frames: int = 4           # frames the board must be still before it is read
    max_cost: float = 1.0           # largest mismatch accepted for a move (in squares, weighted)
    occluded_factor: float = 1.0    # a square further from every known look than the gap between looks is treated as covered
    min_margin: float = 0.75        # best move must beat the runner-up by this much
    skin_rise: float | None = None  # off by default: wooden boards look like skin; set e.g. 0.03 for dark/plastic boards
    adapt_rate: float = 0.05        # how fast the stored square looks follow lighting changes
    # "change" compares each square with how that same square looked at the last still moment, so a patterned
    # square that never changes is ignored (needed for inlaid boards, 16 Dec real photo). "look" is the
    # original reader, which compares every square with one shared look per kind of square.
    mode: str = "change"
    change_z: float = 3.0           # a square counts as changed when it differs this many times more than a typical square
    change_max_cost: float = 1.2    # largest mismatch accepted for a move in change mode
    change_min_margin: float = 0.8  # best move must beat the runner-up by this much in change mode
    busy_squares: int = 8           # more strongly changed squares than this: something is still in the way
    out_of_turn: bool = True        # refuse two moves at one press when the last is the other player's (D-pending, 30 Dec)
    # Edge watch: a reaching arm crosses the board's edge on a player's side (the rank 1 and rank 8 edges), so
    # while the strip of table there looks different from normal, nothing is read. Neighbouring boards sit on the
    # other two sides, so their players' hands do not hold this board up.
    edge_watch: bool = True
    edge_z: float = 6.0             # a strip cell counts as covered when it differs this many times more than typical
    edge_abs: float = 10.0          # ... and by at least this much (Lab units), so camera noise never counts
    edge_settle: float = 6.0        # a strip covered but still for this long (a cup, a resting arm) becomes the new normal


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
    _ref: np.ndarray | None = None                       # each square as it looked at the last still moment
    _refs: list = field(default_factory=list)            # the reference before each accepted move (for take-backs)
    _edge_ref: np.ndarray | None = None
    _edge_mask: np.ndarray | None = None
    _edge_since: float | None = None
    candidates: list = field(default_factory=list)       # the best few moves at the last unsure read, for a referee to pick

    def start(self, top: np.ndarray, t: float = 0.0, ring: np.ndarray | None = None) -> None:
        self.cal = calibrate(top, self.board)
        if ring is not None:
            self._edge_mask = self._player_edges()
            self._edge_ref = self._edge_cells(ring)
        self._skin0 = skin_fraction(top)
        self._prev = self._small(top)
        self._ref = patches(top)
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

    # ---- edge watch ----------------------------------------------------
    CELLS = 26   # the margin view is cut into 26 x 26 cells; with a 15 percent margin the board fills cells 3 to 22

    def _player_edges(self) -> np.ndarray:
        """Cells of the table strip along the rank 1 and rank 8 edges, where the players sit."""
        m = square_map(self.cal.orientation)
        r, c = [int(v[0]) for v in np.where(m == chess.E1)]
        n, lo, hi = self.CELLS, 3, 23
        mask = np.zeros((n, n), bool)
        if r in (0, 7):            # players sit above and below the board in the picture
            mask[:lo, lo:hi] = True; mask[hi:, lo:hi] = True
        else:                      # players sit left and right
            mask[lo:hi, :lo] = True; mask[lo:hi, hi:] = True
        return mask

    def _edge_cells(self, ring: np.ndarray) -> np.ndarray:
        lab = cv2.cvtColor(cv2.GaussianBlur(ring, (7, 7), 0), cv2.COLOR_BGR2LAB).astype(np.float32)
        return cv2.resize(lab, (self.CELLS, self.CELLS), interpolation=cv2.INTER_AREA)

    def _edge_covered(self, ring: np.ndarray, t: float, still: bool) -> bool:
        cells = self._edge_cells(ring)
        d = np.abs(cells - self._edge_ref).mean(axis=2)[self._edge_mask]
        z = d / (float(np.median(d)) + 2.0)
        covered = bool(((z > self.cfg.edge_z) & (d > self.cfg.edge_abs)).any())
        if not covered:
            self._edge_since = None
            self._edge_ref = 0.95 * self._edge_ref + 0.05 * cells   # follow slow light changes
            return False
        if self._edge_since is None:
            self._edge_since = t
        if still and t - self._edge_since > self.cfg.edge_settle:
            self._edge_ref = cells          # something has settled there (a cup, a resting arm): it is the new normal
            self._edge_since = None
            return False
        return True

    def update(self, top: np.ndarray, t: float, ring: np.ndarray | None = None) -> MoveEvent | None:
        assert self.cal is not None, "call start() first"
        small = self._small(top)
        diff = np.abs(small - self._prev).reshape(8, 8, 8, 8).mean(axis=(1, 3))  # per square
        motion = float(diff.max())
        self._prev = small
        hand = self.cfg.skin_rise is not None and skin_fraction(top) - self._skin0 > self.cfg.skin_rise
        if (not hand and self.cfg.edge_watch and ring is not None and self._edge_ref is not None
                and self._edge_covered(ring, t, motion <= self.cfg.motion_threshold)):
            hand = True   # an arm is crossing the board's edge on a player's side
        if motion > self.cfg.motion_threshold or hand:
            self._still = 0
            self._checked_since_motion = False
            return None
        self._still += 1
        if self._checked_since_motion or self._still < self.cfg.still_frames:
            return None
        self._checked_since_motion = True
        return self._read_change(top, t) if self.cfg.mode == "change" else self._read(top, t)

    def accept(self, moves: list, top: np.ndarray, t: float, note: str = "chosen by referee") -> MoveEvent | None:
        """A person says which move (or two) was played, e.g. after a flag. Record it and look afresh from here."""
        ev = None
        self._refs.append(self._ref)
        for mv in moves:
            san = self.board.san(mv)
            self.board.push(mv)
            ev = MoveEvent(len(self.board.move_stack), san, mv.uci(), t, 0.0, 0.0, [note] if note else [])
            self.moves.append(ev)
        self._ref = patches(top)
        self.candidates = []
        self.notes.append(f"{t:.1f}s {ev.san if ev else '?'} {note or 'read'}")
        return ev

    def undo(self, t: float) -> str | None:
        """Take back the last recorded move (a referee's correction)."""
        if not self.moves or not self._refs:
            return None
        wrong = self.moves.pop()
        self.board.pop()
        self._ref = self._refs.pop()
        self.notes.append(f"{t:.1f}s referee took back {wrong.san}")
        return wrong.san

    def press(self, top: np.ndarray, t: float, white_pressed: bool) -> MoveEvent | None:
        """A player has just hit their clock button: their move is finished, so read the board now.

        Why: the clock press is the one moment we know for certain that a move is complete and whose it
        was, so the reader no longer has to guess when a hand has left the board. A press that matches no
        legal move is flagged at once, while the players are still at the board to put it right.
        """
        assert self.cal is not None, "call start() first"
        mover_white = self.board.turn == chess.WHITE
        if white_pressed != mover_white:
            self.notes.append(f"{t:.1f}s FLAG {'White' if white_pressed else 'Black'} pressed but it is "
                              f"{'White' if mover_white else 'Black'}'s move (missed move, or a wrong press)")
        before = len(self.moves)
        self.candidates = []
        ev = self._read_change(top, t)
        added = self.moves[before:]
        if self.cfg.out_of_turn and len(added) == 2 and (self.board.turn == chess.WHITE) == white_pressed:
            # One press means one move by the player who pressed. Two moves read whose last one is by the
            # OTHER player means that player moved twice (the Pi ignores their second press, so it never
            # reached us). Seen in David's 29 Dec photos: Black played Qxd5 then Nc6 with no White move between.
            extra = added[-1]
            self.board.pop()
            self.board.pop()
            del self.moves[before:]
            self._ref = self._refs.pop()
            self.candidates = []                  # the pair it read is not a move to offer the referee
            who = "White" if not white_pressed else "Black"
            self.notes.append(f"{t:.1f}s FLAG out of turn: {who} moved twice ({extra.san} was played out of turn)")
            self._prev = self._small(top)
            return None
        if ev is None and len(self.moves) == before:
            self.notes.append(f"{t:.1f}s FLAG clock pressed but no move could be read: check the board")
        self._prev = self._small(top)
        return ev

    def watch(self, top: np.ndarray, t: float, still: float = 1.0) -> str | None:
        """Between presses: has the player who just pressed moved AGAIN? Returns a flag note, or None.

        Why: the Pi ignores a press by the player who isn't to move, so a second move by the same player sends
        no press at all, and nothing would be read until the opponent's next press. So the board is watched:
        once the changes have stayed the same for `still` seconds (no hand moving), they are compared with the
        moves of both players. A fit to the side to move is normal (moved, not pressed yet); a fit only to the
        player who has just moved means they moved out of turn.
        """
        if self._ref is None:
            return None
        z = self._z(top, self._ref)
        strong = frozenset(np.flatnonzero(z.reshape(-1) > self.cfg.change_z).tolist())
        if not strong or len(strong) > self.cfg.busy_squares:
            self._watch_key = None
            return None
        if strong != getattr(self, "_watch_key", None):
            self._watch_key, self._watch_since = strong, t
            return None
        if t - self._watch_since < still or strong == getattr(self, "_watch_done", None):
            return None
        self._watch_done = strong
        mine = self._change_candidates(z)
        if mine and mine[0][0] <= self.cfg.change_max_cost:
            return None
        flipped = self.board.copy(stack=False)
        flipped.turn = not flipped.turn
        flipped.ep_square = None
        saved, self.board = self.board, flipped
        try:
            theirs = sorted(((self._change_cost(z, self._expected([mv])), mv) for mv in flipped.legal_moves
                             if mv.promotion in (None, chess.QUEEN)), key=lambda x: x[0])
            if not theirs or theirs[0][0] > self.cfg.change_max_cost:
                return None
            margin = theirs[1][0] - theirs[0][0] if len(theirs) > 1 else 99.0
            if margin < self.cfg.change_min_margin:
                return None
            san = flipped.san(theirs[0][1])
        finally:
            self.board = saved
        who = "White" if flipped.turn == chess.WHITE else "Black"
        note = f"{t:.1f}s FLAG out of turn: {who} moved again ({san}) before the other player moved"
        self.candidates = []
        self.notes.append(note)
        return note

    def back_to_reference(self, top: np.ndarray) -> bool:
        """True when the board looks as it did at the last accepted move (an out-of-turn move put right)."""
        return self._ref is not None and int((self._z(top, self._ref) > self.cfg.change_z).sum()) == 0

    # ---- change mode ---------------------------------------------------
    def _z(self, top: np.ndarray, ref: np.ndarray) -> np.ndarray:
        """How much each square differs from the reference, in multiples of a typical square's difference."""
        diff = np.abs(patches(top) - ref).mean(axis=(2, 3, 4))
        typical = max(float(np.median(diff)), 0.8)   # most squares do not change, so the median is camera noise
        return diff / typical

    def _expected(self, moves: list) -> np.ndarray:
        """Which grid squares should look different after these moves (a piece arrived, left or was replaced)."""
        before = self.board.copy(stack=False)
        after = before.copy(stack=False)
        for mv in moves:
            after.push(mv)
        m = square_map(self.cal.orientation)
        out = np.zeros((8, 8), bool)
        for r in range(8):
            for c in range(8):
                sq = int(m[r, c])
                out[r, c] = before.piece_at(sq) != after.piece_at(sq)
        return out

    def _change_cost(self, z: np.ndarray, expect: np.ndarray) -> float:
        T = self.cfg.change_z
        missed = np.clip((T - z[expect]) / T, 0, 1).sum()             # should have changed but did not
        extra = np.clip((z[~expect] - T) / T, 0, 1).sum()             # changed but should not (a lean spill stays under 2T)
        return float(missed + extra)

    def _change_candidates(self, z: np.ndarray) -> list:
        scored = []
        for mv in self.board.legal_moves:
            if mv.promotion not in (None, chess.QUEEN):
                continue  # the camera sees colours, not piece shapes: a promotion is asked (flagged), queen assumed
            scored.append((self._change_cost(z, self._expected([mv])), [mv]))
        scored.sort(key=lambda x: x[0])
        if not scored or scored[0][0] > self.cfg.change_max_cost:
            two = []
            for m1 in list(self.board.legal_moves):
                if m1.promotion not in (None, chess.QUEEN):
                    continue
                self.board.push(m1)
                replies = [m2 for m2 in self.board.legal_moves if m2.promotion in (None, chess.QUEEN)]
                self.board.pop()
                for m2 in replies:
                    two.append((self._change_cost(z, self._expected([m1, m2])) + 0.5, [m1, m2]))
            two.sort(key=lambda x: x[0])
            if two and (not scored or two[0][0] < scored[0][0]):
                scored = two[:5]
        return scored

    def _read_change(self, top: np.ndarray, t: float) -> MoveEvent | None:
        z = self._z(top, self._ref)
        strong = int((z > self.cfg.change_z).sum())
        if strong == 0:
            self._ref = 0.9 * self._ref + 0.1 * patches(top)   # nothing moved: follow slow light changes
            return None
        if strong > self.cfg.busy_squares:
            self._checked_since_motion = False                  # a hand or sleeve is still over the board
            return None
        scored = self._change_candidates(z)
        if (not scored or scored[0][0] > self.cfg.change_max_cost) and self.moves and self._refs:
            # maybe the last accepted move was wrong: compare with the picture from before it
            undone = self.board.pop()
            z0 = self._z(top, self._refs[-1])
            retry = self._change_candidates(z0)
            if retry and retry[0][0] <= self.cfg.change_max_cost and retry[0][1][0] != undone:
                wrong = self.moves.pop()
                self._ref = self._refs.pop()
                self.notes.append(f"{t:.1f}s took back {wrong.san} (read at {wrong.t:.1f}s): the board now fits another move better")
                scored = retry
            else:
                self.board.push(undone)
        if not scored:
            return None
        best = scored[0]
        self.candidates = scored[:3]
        margin = (scored[1][0] - best[0]) if len(scored) > 1 else 99.0
        if best[0] > self.cfg.change_max_cost or margin < self.cfg.change_min_margin:
            if t - self._last_uncertain > 1.0:
                kind = "no legal move fits (illegal move or misread)" if best[0] > self.cfg.change_max_cost else "two moves fit almost equally"
                self.notes.append(f"{t:.1f}s FLAG {kind}: best {self.board.san(best[1][0])} cost {best[0]:.2f}, margin {margin:.2f}")
                self._last_uncertain = t
            self._checked_since_motion = False
            return None
        ev = None
        self._refs.append(self._ref)
        for mv in best[1]:
            san = self.board.san(mv)
            flags = ["promotion: confirm the piece"] if mv.promotion else []
            self.board.push(mv)
            ev = MoveEvent(len(self.board.move_stack), san, mv.uci(), t, best[0], round(margin, 2), flags)
            self.moves.append(ev)
        self._ref = patches(top)
        return ev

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
