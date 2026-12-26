"""The guards: who may use the control panel, what a request may contain, and what never leaves the server."""
import base64, io, os, stat, sys
os.environ.update(SPEAKERS='192.0.2.1', CHIME_VOLUME='loud', HOST_IP='', MAX_CHIME_SECONDS='1')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim
main = sim.boot([sim.device('192.0.2.1', 'Kitchen')])
bell, c = main.bell, main.app.test_client()
results = []

def check(name, ok, extra=''):
    results.append(bool(ok)); print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'   {extra}'))

def fresh():
    for limit in (main.wrong_passwords, main.wrong_tokens, main.webhook_calls, main.api_writes): limit._hits.clear()

def code(method, path, **kw): return getattr(c, method)(path, **kw).status_code
auth = lambda pw: {'Authorization': 'Basic ' + base64.b64encode(('x:' + pw).encode()).decode()}
mp3 = lambda name='a.mp3', size=1000: {'data': {'file': (io.BytesIO(b'x' * size), name)}, 'content_type': 'multipart/form-data'}

# the login and proxy settings, as each combination of variables sets them
import subprocess
def env(**kw):
    clean = {k: v for k, v in os.environ.items() if k not in ('APP_PASSWORD', 'APP_USERNAME', 'UI_PASSWORD', 'TRUST_PROXY', 'DATA_DIR')}
    out = subprocess.run([sys.executable, '-c', 'import sys; sys.path[:0] = sys.argv[1:]; import sim; m = sim.boot([]); print("=", (m.UI_PASSWORD, m.UI_USERNAME, m.TRUST_PROXY))',
                          os.path.dirname(os.path.abspath(__file__))], env={**clean, **kw}, capture_output=True, text=True)
    return next((l[2:] for l in out.stdout.splitlines() if l.startswith('= ')), out.stderr[-300:])
for want, kw in ((('', None, 0), {}), (('a', 'admin', 1), dict(APP_PASSWORD='a', TRUST_PROXY='1')), (('a', 'me', 0), dict(APP_PASSWORD='a', APP_USERNAME='me', TRUST_PROXY='yes')),
                 (('b', None, 0), dict(UI_PASSWORD='b', APP_USERNAME='me')), (('a', 'admin', 0), dict(APP_PASSWORD='a', UI_PASSWORD='b'))):
    got = env(**kw); check(f'environment {kw}', got == str(want), got)

# first start
s = bell.store.data
check('a mistyped number in the environment falls back to the default', s['chime_volume'] == 0.8 and s['max_chime'] == 30, s)
check('no address is built in: host IP is found automatically', s['host_ip'] == 'auto')
check('settings.json is for its owner only', stat.S_IMODE(os.stat(main.SETTINGS_FILE).st_mode) == 0o600)
os.chmod(main.SETTINGS_FILE, 0o664); bell.store.set('rewind', 3.0)
check('permissions someone chose are kept', stat.S_IMODE(os.stat(main.SETTINGS_FILE).st_mode) == 0o664)

# other websites
j = {'json': {'minutes': 0}}
check('a script without Origin may write', code('post', '/api/pause', **j) == 200)
check('the page itself may write', code('post', '/api/pause', headers={'Origin': 'http://localhost'}, **j) == 200)
check('the page behind a proxy that renames the host may write', code('post', '/api/pause', headers={'Origin': 'https://bell.example', 'Sec-Fetch-Site': 'same-origin'}, **j) == 200)
for h in ({'Origin': 'https://evil.example'}, {'Origin': 'null'}, {'Sec-Fetch-Site': 'cross-site'}, {'Origin': 'http://localhost:81'}):
    check(f'another website may not write {h}', code('post', '/api/pause', headers=h, **j) == 403)
check('nor upload', c.post('/api/sounds', headers={'Origin': 'https://evil.example'}, **mp3()).status_code == 403)
check('a webhook may come from anywhere', code('post', '/doorbell', headers={'Origin': 'https://nvr.example'}) == 200)

# names the panel may be opened under
host = lambda h, path='/api/state': c.get(path, base_url=f'http://{h}').status_code
check('addresses and local names work', all(host(h) == 200 for h in ('192.0.2.5:5000', '[fd00::1]:5000', 'tower:5000', 'tower.local', 'nas.lan:5000')))
check('a public name is refused (DNS rebinding)', host('evil.example') == 403 and host('evil.example', '/') == 403)
check('speakers and webhooks are not affected', host('evil.example', '/doorbell') == 200 and host('evil.example', '/health') == 200)
main.ALLOWED_HOSTS = {'bell.example'}
check('ALLOWED_HOSTS adds a name', host('bell.example') == 200 and host('evil.example') == 403 and host('192.0.2.5') == 200)
check('a page opened at a listed name may write when the proxy passes on another Host', code('post', '/api/pause', headers={'Origin': 'https://bell.example'}, **j) == 200
      and code('post', '/api/pause', headers={'Origin': 'https://evil.example'}, **j) == 403)
main.ALLOWED_HOSTS = {'*'}
check('* allows any name, but no other website', host('any.example') == 200 and code('post', '/api/pause', headers={'Origin': 'https://evil.example'}, **j) == 403)
main.ALLOWED_HOSTS = set(); main.UI_PASSWORD = 'pw'
check('with a password any name reaches the login', host('bell.example') == 401)

# passwords and tokens
fresh(); check('right password', code('get', '/api/state', headers=auth('pw')) == 200)
check('asking without a password is not a wrong try', [code('get', '/') for _ in range(15)] == [401] * 15 and code('get', '/', headers=auth('pw')) == 200)
check('ten wrong tries, then a pause', [code('get', '/', headers=auth('no')) for _ in range(12)] == [401] * 10 + [429] * 2)
check('also for the right one, from that client only', code('get', '/', headers=auth('pw')) == 429 and c.get('/', headers=auth('pw'), environ_overrides={'REMOTE_ADDR': '192.0.2.8'}).status_code == 200)
r = c.get('/health').get_json()
check('health hides names and addresses without the password', r['speakers'][0]['target'] is None and 'Kitchen' not in str(r) and set(r['speakers'][0]) == {'name', 'target', 'enabled', 'online', 'busy'}, r)
check('and shows them with it', c.get('/health', headers=auth('pw')).get_json()['speakers'][0]['target'] == '192.0.2.1')
fresh(); now = [0.0]; real = main.time; main.time = type('T', (), {'monotonic': staticmethod(lambda: now[0])})
for _ in range(10): code('get', '/', headers=auth('no'))
now[0] = 299; still = code('get', '/', headers=auth('pw')); now[0] = 300; after = code('get', '/', headers=auth('pw')); main.time = real
check('wrong passwords lock an address out for 5 minutes', (still, after) == (429, 200), (still, after))
fresh(); main.UI_USERNAME = 'admin'
login = lambda name, pw: {'Authorization': 'Basic ' + base64.b64encode(f'{name}:{pw}'.encode()).decode()}
check('APP_PASSWORD needs the right name too', [code('get', '/', headers=login(*x)) for x in (('admin', 'pw'), ('x', 'pw'), ('admin', 'no'), ('', 'pw'))] == [200, 401, 401, 401])
main.UI_USERNAME = None; fresh()
check('the older UI_PASSWORD takes any name', code('get', '/', headers=login('whoever', 'pw')) == 200)
main.UI_PASSWORD = ''; fresh(); bell.store.set('token', 'abc')
check('wrong tokens are limited too', [code('get', '/doorbell?token=x') for _ in range(11)] == [401] * 10 + [429])
bell.store.set('token', ''); fresh()
now = [0.0]; real = main.time; main.time = type('T', (), {'monotonic': staticmethod(lambda: now[0])}); lim = main.RateLimit(2, 60)
a = [lim.hit('a'), lim.hit('a'), lim.hit('a'), lim.hit('b')]; now[0] = 60; b = lim.hit('a')
for n in range(1100): lim.hit(n)
now[0] = 200; lim.hit('z'); main.time = real
check('a limit is per client, ends, and forgets old clients', a == [True, True, False, True] and b and len(lim._hits) == 1, (a, b, len(lim._hits)))
check('writes are limited', [code('post', '/api/pause', **j) for _ in range(301)][-1] == 429); fresh()
check('webhook calls are limited', [code('get', '/doorbell') for _ in range(121)][-2:] == [200, 429]); fresh()

# nonsense in, a clear 400 out
sid = next(iter(bell.speakers))
for m, path, body in (('put', '/api/settings', [1]), ('put', '/api/settings', {'sound': 5}), ('put', '/api/settings', {'sound': ['a']}), ('post', '/api/speakers', {'target': 'a\nb'}), ('post', '/api/pause', 'x'), ('post', '/api/pause', {'minutes': 'NaN'}),
                      ('patch', f'/api/speakers/{sid}', {'sound': '../settings.json'}), ('patch', f'/api/speakers/{sid}', {'volume': []})):
    r = getattr(c, m)(path, json=body); check(f'400 for {m} {path.split("/")[2]} {body!r}', r.status_code == 400 and r.is_json and 'error' in r.get_json(), (r.status_code, r.data[:80]))
check('404 for a speaker that is a list', code('post', '/api/test', json={'speaker': ['x']}) == 404)
r = c.post('/api/test', data='{', content_type='application/json'); check('broken JSON: an error the page can show', r.status_code == 400 and 'error' in r.get_json())
check('odd sound names are just not found', all(code('get', '/sounds/' + n) == 404 for n in ('a%00.mp3', '..%2f..%2fsettings.json', '%2e%2e/settings.json', 'settings.json')))
broken = bell.state; bell.state = lambda: 1 / 0; r = c.get('/api/state'); bell.state = broken
check('an internal error tells the page nothing', r.status_code == 500 and 'ZeroDivision' not in r.get_data(as_text=True) and 'error' in r.get_json(), r.data)

# uploads
check('upload works and leaves nothing behind', c.post('/api/sounds', **mp3('../../x y.mp3')).status_code == 200 and os.listdir(main.SOUNDS_DIR) == ['x_y.mp3'], os.listdir(main.SOUNDS_DIR))
check('an empty file leaves nothing behind either', c.post('/api/sounds', **mp3('b.mp3', 3)).status_code == 400 and len(os.listdir(main.SOUNDS_DIR)) == 1)
check('too big', c.post('/api/sounds', **mp3('b.mp3', 16 << 20)).status_code == 413)
main.MAX_LIBRARY_MB = 0.0015
check('the library has a limit', c.post('/api/sounds', **mp3('b.mp3')).status_code == 400 and c.post('/api/sounds', **mp3('x_y.mp3', 1200)).status_code == 200)

# headers
h = c.get('/').headers; csp = h['Content-Security-Policy']; scripts = csp.split('script-src')[1].split(';')[0]
check('page: only its own scripts', "'unsafe-inline'" not in scripts and scripts.count('sha256-') > 5 and "default-src 'none'" in csp, csp)
check('page: not in a frame elsewhere, no sniffing', "frame-ancestors 'self'" in csp and h['X-Frame-Options'] == 'SAMEORIGIN' and h['X-Content-Type-Options'] == 'nosniff')
check('answers with the token are not stored', c.get('/api/state').headers['Cache-Control'] == 'no-store')
check('no website may read the API', 'Access-Control-Allow-Origin' not in c.get('/api/state', headers={'Origin': 'https://evil.example'}).headers)
check('sounds go to speakers without extras', 'Content-Security-Policy' not in c.get('/sounds/x_y.mp3').headers and c.get('/sounds/x_y.mp3').headers['Accept-Ranges'] == 'bytes')
for path in ('/icons/..%2f..%2fmain.py', '/icons/%2e%2e/index.html', '/sounds/..%2fsettings.json', '/sounds/%2e%2e%2fsettings.json'):
    check(f'no file from outside its folder: {path}', c.get(path).status_code == 404)
check('nor by a name in the settings', not any(main.bell.sounds.exists(n) for n in ('../settings.json', '/etc/passwd', '..\\x.wav', 'x\0.wav', 5, None)))
check('an icon the folder lacks comes from the app', c.get('/icons/none.svg').mimetype == 'image/svg+xml')
def broken(*a): raise ValueError('/secret/path line 12')
real, main.bell.sounds.delete = main.bell.sounds.delete, broken
real_patch, main.bell.store.data['sound'] = main.bell.store.data['sound'], 'other.mp3'
for l in (main.api_writes, main.api_reads): l._hits.clear()
r = c.delete('/api/sounds/x_y.mp3'); main.bell.sounds.delete = real; main.bell.store.data['sound'] = real_patch
check('an unexpected error keeps its details to itself', r.status_code >= 400 and b'secret' not in r.data and b"can't use" in r.data, r.data)
page = main.PageScripts(); page.feed('<SCRIPT >a<b</SCRIPT ><p onclick="x()"><script>c</script\n>'); page.close()
check('every way to write a script tag is read', page.code == ['a<b', 'c'], page.code)
print(f'\n{sum(results)}/{len(results)} passed')
sys.exit(0 if all(results) else 1)
