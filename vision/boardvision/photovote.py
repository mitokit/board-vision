"""Read a press from several photos instead of one, and decide: accept the move, or ask the referee.

Why (David, 30 Dec 2026): single photos misread on real boards (a hand, its shadow, the light), and a misread
stopped the clocks. Now about six photos are taken over a second and a half after each press. If most of them
agree on one legal move, it is recorded. If not, the clocks keep running and the press goes to the referee
with the photos and the likeliest moves as buttons. Only the referee stops the clocks (decision D85: an illegal
move, confirmed).

Nothing here changes the tracker: it only looks. The caller records the move with BoardTracker.accept.
"""
from __future__ import annotations

from collections import Counter

import chess
import numpy as np


def assess(tr, top: np.ndarray) -> dict:
    """What one photo says, compared with the board as it was after the last recorded move."""
    z = tr._z(top, tr._ref)
    strong = int((z > tr.cfg.change_z).sum())
    if strong == 0:
        return {"kind": "still"}
    if strong > tr.cfg.busy_squares:
        return {"kind": "busy"}                     # a hand, sleeve or shadow over the board
    scored = tr._change_candidates(z)
    if not scored:
        return {"kind": "none"}
    cost, moves = scored[0]
    margin = (scored[1][0] - cost) if len(scored) > 1 else 99.0
    sure = cost <= tr.cfg.change_max_cost and margin >= tr.cfg.change_min_margin
    return {"kind": "read", "moves": tuple(m.uci() for m in moves), "cost": round(cost, 2),
            "margin": round(margin, 2), "sure": sure,
            "top3": [(round(c, 2), tuple(m.uci() for m in mv)) for c, mv in scored[:3]]}


def san_of(board: chess.Board, ucis) -> str:
    b = board.copy(stack=False)
    out = []
    for u in ucis:
        mv = chess.Move.from_uci(u)
        out.append(b.san(mv))
        b.push(mv)
    return " then ".join(out)


def decide(tr, tops: list, white_pressed: bool, agree_needed: int | None = None) -> dict:
    """Vote over the photos. Returns {"accept": [uci...], "agree": k, "of": n, "frame": index} or
    {"refer": reason, "candidates": [{"moves", "san", "votes"}], "reads": [...]}."""
    reads = [assess(tr, t) for t in tops]
    n = len(reads)
    need = agree_needed or 2
    # Each confident photo is a vote. A photo that already shows the opponent starting their reply (two moves,
    # the first being this one) still votes for the first move: in real games the reply can come quickly.
    # Photos with a hand in them, or unclear ones, vote for nothing; they don't count against either.
    sure = Counter()
    for r in reads:
        if r["kind"] == "read" and r["sure"]:
            sure[r["moves"]] += 1
            if len(r["moves"]) == 2:
                sure[r["moves"][:1]] += 1
    pure = Counter(r["moves"] for r in reads if r["kind"] == "read" and r["sure"] and len(r["moves"]) == 1)
    # only a move also seen on its own counts the two-move photos: if every photo shows two moves, they were
    # both on the board at the press (someone moved twice), which is the referee's call, not ours
    singles = Counter({m: c for m, c in sure.items() if len(m) == 1 and pure[m]})
    if singles:
        best, k = singles.most_common(1)[0]
        rival = max([c for m, c in singles.items() if m != best], default=0)
        if k >= need and k >= 2 * rival:
            # record it against the cleanest photo of it (lowest cost, then the earliest), not one where the
            # opponent's hand is already coming in: the next move is read against this picture
            frame = min((r["cost"], i) for i, r in enumerate(reads) if r["kind"] == "read" and r["moves"] == best)[1]
            return {"accept": list(best), "agree": k, "of": n, "frame": frame, "reads": reads}
    pairs = Counter({m: c for m, c in sure.items() if len(m) == 2})
    if pairs and not singles:
        best, k = pairs.most_common(1)[0]
        if k >= need and not ((tr.board.turn == chess.WHITE) == white_pressed):
            # two moves seen at once and the second is the presser's: a missed press, not moving twice
            frame = min((r["cost"], i) for i, r in enumerate(reads) if r["kind"] == "read" and r["moves"] == best)[1]
            return {"accept": list(best), "agree": k, "of": n, "frame": frame, "reads": reads}
    # Not sure: gather the likeliest moves across all the photos for the referee's buttons
    votes, cost = Counter(), {}
    for r in reads:
        if r["kind"] != "read":
            continue
        for c, mv in r["top3"]:
            votes[mv] += 1
            cost[mv] = min(cost.get(mv, 99.0), c)
    ranked = sorted(votes, key=lambda mv: (-votes[mv], cost[mv]))[:3]
    kinds = Counter(r["kind"] for r in reads)
    if kinds["busy"] >= n - 1:
        reason = "a hand or shadow was over the board in the photos"
    elif kinds["still"] >= n - 1:
        reason = "nothing on the board changed: was a move played?"
    elif pairs and not singles:
        reason = "it looks as if the same player moved twice"
    elif not any(r["kind"] == "read" and r["sure"] for r in reads):
        reason = "no legal move fits the photos well (an illegal move, or a misread)"
    else:
        reason = "the photos disagree"
    return {"refer": reason, "reads": reads,
            "candidates": [{"moves": list(mv), "san": san_of(tr.board, mv), "votes": votes[mv]} for mv in ranked]}
