import pathlib, random, itertools, sys
from playwright.sync_api import sync_playwright
html = pathlib.Path('' + __import__('os').path.join(__import__('os').path.dirname(__file__), 'squeeze-clock.html') + '').read_text()
pathlib.Path('/tmp/sq.html').write_text("<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'></head><body>"+html+"</body></html>")
NAMES = ["Alice","Bob","Cara","Dev","Eve","Finn","Gus","Hana","Ivo","Jo","Kit","Lou","Mo","Nia","Oz","Pip","Quin","Rae"]
def run(pg, n, scoring='skill', seed=1):
    rnd = random.Random(seed)
    pg.evaluate("localStorage.clear()"); pg.reload()
    pg.click('#hNew')
    while pg.locator('#plist .prow').count() < n: pg.click('#addp')
    while pg.locator('#plist .prow').count() > n: pg.locator('#plist .prow .x').last.click()
    rows = pg.locator('#plist .prow')
    for i in range(n):
        rows.nth(i).locator('input').fill(NAMES[i])
        rows.nth(i).locator('select').select_option(['A','B','C'][i % 3])
    if scoring == 'straight': pg.click('#scoring [data-s=straight]')
    fmt = pg.inner_text('#fmt')
    pg.click('#tstart')
    pairs_seen = set(); rounds = 0; byes = []
    while True:
        if not pg.locator('#champ').is_hidden():
            break
        title = pg.inner_text('#rTitle')
        cards = pg.locator('#rMatches .card')
        k = cards.count()
        for i in range(k):
            vs = cards.nth(i).locator('.vs').inner_text()
            names = vs.split(': ')[-1].split(' v ')
            if title.startswith('Round'):
                key = frozenset(n_.strip() for n_ in names)
                if n > 2: assert key not in pairs_seen or n >= 7, f'repeat pairing {key} in {title}'
                if key in pairs_seen and n >= 7: print('  (swiss repeat)', key)
                pairs_seen.add(key)
            cards.nth(i).locator('button', has_text='Enter result').click()
            groups = pg.locator('#xBoards .res')
            for g in range(groups.count()):
                opts = groups.nth(g).locator('.choice')
                opts.nth(rnd.randrange(opts.count())).click()
            pg.click('#xSave')
            if not pg.locator('#champ').is_hidden(): break
        if not pg.locator('#champ').is_hidden(): break
        sub = pg.inner_text('#rSub')
        if 'sits out' in sub: byes.append(sub.split(' sits out')[0].split('.')[-1].strip())
        if title.startswith('Round'):
            rounds += 1
            assert not pg.locator('#rNext').is_disabled(), 'next disabled after all results'
            pg.click('#rNext')
    champ = pg.inner_text('#cName')
    stand = pg.inner_text('#cStand')
    assert champ in NAMES[:n]
    for nm in NAMES[:n]: assert nm in stand
    return fmt, rounds, champ, byes
with sync_playwright() as p:
    b = p.chromium.launch(); pg = b.new_page(viewport={'width':390,'height':844})
    errs = []; pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.goto('file:///tmp/sq.html')
    for n, sc, seed in [(2,'skill',1),(2,'straight',4),(3,'skill',2),(3,'skill',5),(4,'straight',3),(6,'skill',4),(7,'skill',5),(12,'straight',6),(18,'skill',7)]:
        fmt, r, champ, byes = run(pg, n, sc, seed)
        print(f'n={n:2d} {sc:8s} rounds={r} champion={champ} byes={byes}')
    # setup validation
    pg.evaluate("localStorage.clear()"); pg.reload(); pg.click('#hNew'); pg.click('#tstart')
    print('empty names ->', pg.inner_text('#terr'))
    rows = pg.locator('#plist .prow'); rows.nth(0).locator('input').fill('Al'); rows.nth(1).locator('input').fill('al'); rows.nth(2).locator('input').fill('Bo'); pg.click('#tstart')
    print('dupe names ->', pg.inner_text('#terr'))
    # clock path with names, flag, auto result, times saved, resume after reload
    rows.nth(1).locator('input').fill('Cy'); pg.click('#tstart')
    pg.screenshot(path='/tmp/round.png', full_page=True)
    pg.locator('#rMatches .card').first.locator('button', has_text='Play on this device').click()
    print('zones:', [z.inner_text().split('\n')[0] for z in pg.query_selector_all('.zone')], '|', pg.inner_text('#status'))
    pg.screenshot(path='/tmp/clock.png')
    pg.click('#startbtn'); pg.wait_for_timeout(600)
    pg.locator('#rowBottom .zone').first.dispatch_event('pointerdown'); pg.wait_for_timeout(400)
    pg.click('#resultbtn')
    print('results screen:', pg.inner_text('#xBoards').replace('\n',' | '))
    pg.locator('#xBoards .res').nth(0).locator('.choice').nth(0).click(); pg.locator('#xBoards .res').nth(1).locator('.choice').nth(1).click(); pg.click('#xSave')
    saved = pg.evaluate("JSON.parse(localStorage.getItem('squeeze-tournament-v1')).rounds[0].matches[0]")
    print('saved match:', saved['res'], 'times A w:', saved.get('times',{}).get('A'))
    pg.reload(); print('home resume:', pg.inner_text('#hResume').replace('\n',' | '))
    pg.click('#hResume'); print('resumed title:', pg.inner_text('#rTitle'))
    print('errors', errs)
    b.close()
