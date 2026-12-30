"""The Mac's tournament runner: round robin, table, semi-finals as two games at once, final, saving and undo.
Player names here are made up (no real players in the repo: decisions D44, D64)."""
import json, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from boardvision.tournament import Tournament, berger_rounds

NAMES = ["Ann", "Ben", "Cal", "Dee", "Eli", "Fay", "Gus"]


def test_round_robin_everyone_meets_everyone_once_and_colours_balance():
    for n in range(2, 9):
        rounds = berger_rounds(n)
        pairs = [frozenset(p) for r in rounds for p in r]
        assert len(pairs) == n * (n - 1) // 2 and len(set(pairs)) == len(pairs)
        whites = [sum(1 for r in rounds for w, b in r if w == i) for i in range(n)]
        played = n - 1
        assert all(abs(2 * w - played) <= 2 for w in whites), (n, whites)
        for r in rounds:                                   # nobody plays twice in a round
            ps = [p for pair in r for p in pair]
            assert len(ps) == len(set(ps))


def play_out(t, rnd, boards=2, mate_every=3):
    """Play the whole tournament with random results, using `boards` boards, as the Mac would."""
    free = list(range(boards))
    k = 0
    while t.data["stage"] != "done":
        for g in t.next_waiting():
            if not free:
                break
            t.assign(g["id"], free.pop(0))
        g = t.playing()[0]
        k += 1
        res = rnd.choice(["1-0", "0-1", "1/2-1/2"])
        t.record(g["id"], res, "checkmate" if k % mate_every == 0 else "referee")
        free.append(g["board"])
        assert k < 200


def test_whole_tournament_four_and_more_players(tmp_path):
    for n in (4, 5, 7):
        t = Tournament(str(tmp_path / f"t{n}"))
        t.set_players(NAMES[:n])
        t.start()
        assert len([g for g in t.data["games"] if g["stage"] == "league"]) == n * (n - 1) // 2
        play_out(t, random.Random(n))
        semis = [g for g in t.data["games"] if g["stage"] == "semi"]
        top = [r["player"] for r in t.standings()]
        assert {frozenset((g["white"], g["black"])) for g in semis} == {frozenset((top[0], top[3])), frozenset((top[1], top[2]))}
        for m in ("Semi-final 1", "Semi-final 2"):           # two games, one with each colour
            gs = [g for g in semis if g["match"] == m]
            assert len(gs) == 2 and gs[0]["white"] == gs[1]["black"]
        assert t.data["champion"] is not None
        assert any(g["stage"] == "final" for g in t.data["games"])


def test_semi_games_start_together_league_games_never_double_book(tmp_path):
    t = Tournament(str(tmp_path / "t"))
    t.set_players(NAMES[:4]); t.start()
    first = t.next_waiting()
    ps = [p for g in first for p in (g["white"], g["black"])]
    assert len(ps) == len(set(ps)) == 4
    while t.data["stage"] == "league":
        g = t.next_waiting()[0]; t.assign(g["id"], 0); t.record(g["id"], "1-0", "checkmate")
    both = t.next_waiting()
    assert len(both) == 4 and all(g["stage"] == "semi" for g in both)   # both semi-finals, both games, at once


def test_level_semi_goes_to_armageddon_and_a_draw_there_is_a_black_win(tmp_path):
    t = Tournament(str(tmp_path / "t"))
    t.set_players(NAMES[:4]); t.start()
    while t.data["stage"] == "league":
        g = t.next_waiting()[0]; t.assign(g["id"], 0); t.record(g["id"], "1-0", "checkmate")
    for g in list(t.next_waiting()):
        t.assign(g["id"], 0); t.record(g["id"], "1-0", "checkmate")   # every semi 1-1
    arm = [g for g in t.data["games"] if g["stage"] == "armageddon"]
    assert len(arm) == 2 and arm[0]["white_minutes"] == 4 and arm[0]["black_minutes"] == 3 and arm[0]["increment"] == 0
    t.assign(arm[0]["id"], 0); t.record(arm[0]["id"], "1/2-1/2", "agreed draw")
    assert t.game(arm[0]["id"])["result"] == "0-1"


def test_saved_after_every_change_and_undo(tmp_path):
    t = Tournament(str(tmp_path / "t"))
    t.set_players(NAMES[:3]); t.start()
    g = t.next_waiting()[0]; t.assign(g["id"], 0); t.record(g["id"], "0-1", "resigned")
    again = Tournament(str(tmp_path / "t"))               # as if the Mac had crashed and restarted
    assert again.game(g["id"])["result"] == "0-1"
    assert again.undo().startswith("Undone: result")
    assert again.game(g["id"])["status"] == "playing"
    assert len(os.listdir(tmp_path / "t" / "history")) >= 4


def test_table_order_points_then_sonneborn_berger(tmp_path):
    t = Tournament(str(tmp_path / "t"))
    t.set_players(NAMES[:3]); t.start()
    res = {frozenset((0, 1)): (0, "1-0"), frozenset((0, 2)): (2, "1-0"), frozenset((1, 2)): (1, "1-0")}
    while t.data["stage"] == "league":
        g = t.next_waiting()[0]; t.assign(g["id"], 0)
        winner, _ = res[frozenset((g["white"], g["black"]))]
        t.record(g["id"], "1-0" if g["white"] == winner else "0-1", "checkmate")
    assert [r["points"] for r in t.standings()] == [1, 1, 1]
    assert t.data["stage"] == "final"


def test_name_for_the_projector(tmp_path):
    t = Tournament(str(tmp_path / "tv"))
    assert t.data["name"] == "tv"                      # the folder name until one is given
    t.set_name("  New Year   Blitz ")
    assert t.data["name"] == "New Year Blitz"
    assert Tournament(str(tmp_path / "tv")).data["name"] == "New Year Blitz"   # saved
