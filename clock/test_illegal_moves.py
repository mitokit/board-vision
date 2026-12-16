import pathlib
from playwright.sync_api import sync_playwright
html = pathlib.Path('' + __import__('os').path.join(__import__('os').path.dirname(__file__), 'squeeze-clock.html') + '').read_text()
pathlib.Path('/tmp/sq.html').write_text("<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'></head><body>"+html+"</body></html>")
with sync_playwright() as p:
    b = p.chromium.launch(); pg = b.new_page(viewport={'width':390,'height':844})
    errs=[]; pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.goto('file:///tmp/sq.html'); pg.evaluate("localStorage.clear()"); pg.reload()
    pg.click('#hNew'); rows = pg.locator('#plist .prow')
    for i,n in enumerate(['Alice','Bob','Cara']): rows.nth(i).locator('input').fill(n)
    pg.click('#tstart')
    pg.locator('#rMatches .card').first.locator('button', has_text='Play on this device').click()
    pg.click('#startbtn'); pg.wait_for_timeout(300)
    t = lambda: [z.inner_text().replace('\n',' | ') for z in pg.query_selector_all('.zone')]
    pg.click('#illegalbtn')
    opts = pg.locator('#illegalpanel button'); print('options:', [opts.nth(i).inner_text() for i in range(opts.count())])
    opts.nth(0).click(); before = t(); pg.wait_for_timeout(1200); after = t()
    print('held A:', before[2], '->', after[2]); print('board B still running:', before[1], '->', after[1])
    pg.screenshot(path='/tmp/strike1.png')
    pg.locator('#resumepanel button').first.click(); pg.wait_for_timeout(700); print('resumed A:', t()[2])
    pg.click('#illegalbtn'); pg.locator('#illegalpanel button').nth(0).click()
    print('after strike 2:', t()[0], '||', t()[2], '| status:', pg.inner_text('#status'))
    pg.screenshot(path='/tmp/strike2.png')
    pg.click('#resultbtn'); print('results:', pg.inner_text('#xSub')); 
    pressed = pg.locator('#xBoards .res').nth(0).locator('.choice[aria-pressed=true]').inner_text(); print('board A prefilled:', pressed)
    print('errors', errs); b.close()
