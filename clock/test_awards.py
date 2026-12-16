"""Fill tournaments with simulated thinking times, flags, illegal moves and results, then check that every fact
in the awards script matches the data, worked out again here in Python. Run: python3 clock/test_awards.py"""
import json, os, pathlib, random, re
from playwright.sync_api import sync_playwright
HERE = os.path.dirname(os.path.abspath(__file__))
html = pathlib.Path(HERE, 'squeeze-clock.html').read_text()
pathlib.Path('/tmp/sq_aw.html').write_text("<!doctype html><html><head><meta charset=utf-8></head><body>" + html + "</body></html>")
TIERS = {'A': 1, 'B': 2, 'C': 3}
SPEED = {'cruise': (7, 7, [5, 3, 1]), 'quick': (5, 5, [3, 2, 1]), 'turbo': (3, 3, [2, 1, 0]), 'armageddon': (4, 3, [0, 0, 0])}

def sim_times(rnd, preset, result):
    """Thinking times for both sides, ending with a flag sometimes; returns times dict."""
    n = rnd.randint(12, 40)
    th = {c: [rnd.choice([rnd.randint(500, 6000)] * 6 + [rnd.randint(6000, 25000), rnd.randint(25000, 70000)]) for _ in range(n)] for c in 'wb'}
    flag = None
    if result in ('w', 'b') and rnd.random() < 0.25:
        flag = 'b' if result == 'w' else 'w'
    strikes = {'w': 1 if rnd.random() < 0.1 else 0, 'b': 0}
    return {'w': th['w'], 'b': th['b'], 'flag': flag, 'strikes': strikes, 'out': None}

def left(g, c, gentle):
    w, b, inc = SPEED[g['preset']]
    if gentle and g['preset'] != 'armageddon': w, b = w + 3, b + 3
    th = g['times'][c]
    if g['times'].get('flag') == c: return 0
    ms = (w if c == 'w' else b) * 60000
    for k, t in enumerate(th):
        n = k + 1; ms += (inc[0] if n <= 15 else inc[1] if n <= 30 else inc[2]) * 1000 - t
    return max(0, ms)

def expected(T):
    G = []
    for r in T['rounds']:
        for m in r['matches']:
            t = m.get('times') or {}
            G.append(dict(label=f"round {r['n']}", preset=r['preset'], white=m['x'], black=m['y'], res=m['res']['A'] and ('d' if m['res']['A']=='d' else 'w' if m['res']['A']=='x' else 'b'), times=t.get('A')))
            G.append(dict(label=f"round {r['n']}", preset=r['preset'], white=m['y'], black=m['x'], res=m['res']['B'] and ('d' if m['res']['B']=='d' else 'w' if m['res']['B']=='y' else 'b'), times=t.get('B')))
    F = T.get('final')
    if F and F['kind'] == 'final':
        t = F.get('times') or {}
        G.append(dict(label='the Final', preset='turbo', white=F['x'], black=F['y'], res=F['res']['A'] and ('d' if F['res']['A']=='d' else 'w' if F['res']['A']=='x' else 'b'), times=t.get('A')))
        G.append(dict(label='the Final', preset='turbo', white=F['y'], black=F['x'], res=F['res']['B'] and ('d' if F['res']['B']=='d' else 'w' if F['res']['B']=='y' else 'b'), times=t.get('B')))
    name = lambda i: T['players'][i]['name']; tier = lambda i: TIERS[T['players'][i]['tier']]
    facts = {}
    ups = []
    for g in G:
        if g['res'] in ('w', 'b'):
            w, l = (g['white'], g['black']) if g['res'] == 'w' else (g['black'], g['white'])
            if tier(w) > tier(l): ups.append((tier(w) - tier(l), w, l, g['label']))
    if ups:
        best = None
        for u in ups:
            if best is None or u[0] >= best[0]: best = u
        facts['upset'] = (name(best[1]), name(best[2]), best[3])
    longest = None
    for g in G:
        if g['times']:
            for c in 'wb':
                for i, t in enumerate(g['times'][c]):
                    if longest is None or t > longest[0]: longest = (t, g['white'] if c == 'w' else g['black'], i + 1, g['label'])
    if longest and longest[0] >= 20000:
        facts['longest'] = (name(longest[1]), str(round(longest[0] / 1000)) if longest[0] >= 10000 else f"{longest[0]/1000:.1f}", longest[2], longest[3])
    sp = {}
    for g in G:
        if g['times']:
            for c in 'wb':
                i = g['white'] if c == 'w' else g['black']; a = sp.setdefault(i, [0, 0]); a[0] += len(g['times'][c]); a[1] += sum(g['times'][c])
    cand = sorted(((v[1] / v[0], i) for i, v in sp.items() if v[0] >= 10))
    if cand: facts['speed'] = name(cand[0][1])
    cl = []
    for g in G:
        if g['res'] in ('w', 'b') and g['times']:
            ms = left(g, g['res'], T['gentle'])
            if 100 <= ms < 15000:
                w = g['white'] if g['res'] == 'w' else g['black']
                cl.append((ms, name(w), g['label']))
    if cl:
        best = None
        for c in cl:
            if best is None or c[0] < best[0]: best = c
        facts['clutch'] = (best[1], (f"{best[0]/1000:.1f}" if best[0] < 10000 else str(round(best[0]/1000))), best[2])
    return facts

def run(pg, players, seed):
    rnd = random.Random(seed)
    pg.evaluate("localStorage.clear()"); pg.reload(); pg.click('#hNew')
    while pg.locator('#plist .prow').count() < len(players): pg.click('#addp')
    rows = pg.locator('#plist .prow')
    for i, (n, t) in enumerate(players):
        rows.nth(i).locator('input').fill(n); rows.nth(i).locator('select').select_option(t)
    pg.click('#tstart')
    while True:
        stage = pg.evaluate("T.stage")
        if stage == 'rounds':
            r = pg.evaluate("T.rounds[T.rounds.length-1]")
            for m in r['matches']:
                ra, rb = rnd.choice(['x', 'y', 'd', 'x', 'y']), rnd.choice(['x', 'y', 'd', 'x', 'y'])
                ta = sim_times(rnd, r['preset'], {'x': 'w', 'y': 'b', 'd': 'd'}[ra])
                tb = sim_times(rnd, r['preset'], {'y': 'w', 'x': 'b', 'd': 'd'}[rb])
                pg.evaluate("([id, ra, rb, ta, tb]) => { const m = T.rounds[T.rounds.length-1].matches.find(m => m.id === id); m.res = {A: ra, B: rb}; m.times = {A: ta, B: tb}; save(); }", [m['id'], ra, rb, ta, tb])
            pg.evaluate("showRound()"); pg.click('#rNext')
        elif stage == 'final':
            arm = pg.evaluate("T.final.arm")
            if arm is None:
                text_break = None
                pg.click('#rAwards'); text_break = pg.inner_text('#aScript'); pg.click('#aBack')
                ra, rb = rnd.choice(['x', 'y', 'd']), rnd.choice(['x', 'y', 'd'])
                ta, tb = sim_times(rnd, 'turbo', 'd'), sim_times(rnd, 'turbo', 'd')
                pg.evaluate("([ra, rb, ta, tb]) => { T.final.res = {A: ra, B: rb}; T.final.times = {A: ta, B: tb}; save(); afterFinalSaved(); }", [ra, rb, ta, tb])
            else:
                pg.evaluate("() => { T.final.arm.res = 'w'; T.final.arm.times = {w:[2000,3000], b:[4000], flag:null, strikes:{w:0,b:0}, out:null}; save(); finish(T.final.arm.white, 'Won the Armageddon decider.'); }")
        else:
            break
    pg.click('#cAwards')
    end_text = pg.inner_text('#aScript')
    T = pg.evaluate("T")
    return T, text_break, end_text

with sync_playwright() as p:
    b = p.chromium.launch(); pg = b.new_page(viewport={'width': 390, 'height': 844})
    errs = []; pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.goto('file:///tmp/sq_aw.html')
    fails = 0
    cases = [([('Alice','A'),('Bob','B'),('Cara','C')], 1), ([('Alice','A'),('Bob','B'),('Cara','C'),('Dev','B'),('Eve','C')], 2),
             ([(f'P{i}', 'ABC'[i % 3]) for i in range(8)], 3), ([(f'Q{i}', 'ABC'[i % 3]) for i in range(13)], 4)]
    for players, seed in cases:
        T, brk, end = run(pg, players, seed)
        facts = expected(T)
        checks = []
        if 'upset' in facts: checks.append(('upset', all(x in end for x in facts['upset'][:2])))
        if 'longest' in facts: checks.append(('longest', facts['longest'][0] in end and f"{facts['longest'][1]} seconds" in end and f"move {facts['longest'][2]}" in end.lower()))
        if 'speed' in facts: checks.append(('speed', facts['speed'] in end))
        if 'clutch' in facts: checks.append(('clutch', facts['clutch'][0] in end and f"{facts['clutch'][1]} seconds" in end))
        champ = T['players'][T['champion']]['name']; checks.append(('champion', champ in end.split('Champion.')[-1]))
        checks.append(('break names the Final', brk is not None and 'Final' in brk))
        bad = [c for c, ok in checks if not ok]; fails += len(bad)
        print(f"{len(players):2d} players: checks {len(checks)}, failed {bad or 'none'}")
    print('--- sample (13 players, end) ---'); print(end[:1500])
    # opt-out: the champion's line turns plain
    pg.click(f"#aOut .choice >> text={champ}"); plain = pg.inner_text('#aScript')
    print('opt-out makes champion line plain:', f"Your champion: {champ}." in plain)
    print('page errors:', errs)
    b.close()
    raise SystemExit(1 if fails or errs else 0)
