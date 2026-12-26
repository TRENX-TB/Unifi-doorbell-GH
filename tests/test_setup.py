"""The first start, updating, connection states, Demo Mode, time zone, update checker, backup, reset and ports."""
import base64, http.server, io, json, os, stat, sys, tempfile, threading, time, wave
for k in ('SPEAKERS', 'DOORBELL_TOKEN', 'PORT', 'TZ', 'APP_PASSWORD', 'UI_PASSWORD', 'QUIET_HOURS'): os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim
from sim import device, CASTS
main = sim.boot([device('192.0.2.1', 'Kitchen', cast_type='audio'), device('192.0.2.2', 'Living Room', cast_type='audio'),
                 device('192.0.2.3', 'TV', cast_type='cast'), device('192.0.2.4', '<b>Attic</b>', cast_type='audio')])
c = main.app.test_client()
results = []
def check(name, cond, detail=''):
    results.append(bool(cond)); print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else f'  -> {detail}'))
def limits():
    for l in (main.costly_calls, main.api_writes, main.api_reads, main.webhook_calls): l._hits.clear()
def post(path, body, **kw): limits(); r = c.post(path, json=body, **kw); return r.status_code, r.get_json()
def state(): limits(); return c.get('/api/state').get_json()
def saved(): return json.load(open(main.SETTINGS_FILE))
def go(path): r = c.get(path); return r.status_code, r.headers.get('Location')
def restart(data=None, **env):
    """Start again in the same folder, or in a new one with these settings in it."""
    main.bell.stop()
    for k in ('SPEAKERS', 'PORT', 'DOORBELL_TOKEN'): os.environ.pop(k, None)
    os.environ.update(env)
    if data is not None:
        d = tempfile.mkdtemp(prefix='doorbell-test-')
        main.DATA_DIR, main.SETTINGS_FILE, main.SOUNDS_DIR = d, os.path.join(d, 'settings.json'), os.path.join(d, 'sounds')
        if data != 'new': open(main.SETTINGS_FILE, 'w').write(data if isinstance(data, str) else json.dumps(data))
    main.bell = main.Doorbell(); main.bell.start(); time.sleep(0.1)

# ---- the first start
check('a new install opens the setup page', go('/') == (302, '/setup') and c.get('/setup').status_code == 200, go('/'))
check('and has a policy that only lets its own scripts run', "script-src 'unsafe-hashes' 'sha256-" in c.get('/setup').headers['Content-Security-Policy'])
check('it uses the new port', main.PORT == 24727 and saved()['port'] == 24727, main.PORT)
s = state()
check('the page is told, and what was found', s['setup'] == {'needed': True, 'again': False, 'speakers': []} and {d['name']: d['kind'] for d in s['discovered']}['TV'] == 'cast', s['setup'])
with wave.open(os.path.join(main.SOUNDS_DIR, main.STARTER_CHIME)) as w: frames = w.readframes(w.getnframes()); secs = w.getnframes() / w.getframerate()
check('there is a chime to start with', s['settings']['sound'] == 'Ding_Dong.wav' and 2 < secs < 3 and max(frames[1::2]) > 0 and frames[-2:] == b'\0\0', (secs, frames[-2:]))
before = saved()
good = {'speakers': [{'target': 'Kitchen', 'name': 'Kitchen'}, {'target': '192.0.2.2', 'name': 'Living Room'}], 'sound': 'Ding_Dong.wav',
        'token': 'abc.DEF-123', 'host_ip': '192.0.2.9', 'timezone': 'Europe/London', 'quiet': {'enabled': True, 'start': '23:00', 'end': '06:30'}}
for what, change in (('no speakers', {'speakers': []}), ('speakers that are no list', {'speakers': 'x'}), ('a speaker twice', {'speakers': [{'target': 'a'}, {'target': 'A'}]}), ('a speaker without a name', {'speakers': [{'target': ' '}]}),
                     ('a bad token', {'token': 'a b'}), ('a bad address', {'host_ip': 'x'}), ('a bad time zone', {'timezone': '../../etc/passwd'}), ('an unknown zone', {'timezone': 'Mars/Base'}), ('a bad time', {'quiet': {'start': '25:00'}}), ('a missing chime', {'sound': 'no.mp3'})):
    code, body = post('/api/setup', {**good, **change})
    check(f'setup refuses {what} and stores nothing', code == 400 and body['error'] and saved() == before, (code, body))
check('it can\'t be left before it is done', post('/api/setup', {'cancel': True})[0] == 400)
check('nor by another website', post('/api/setup', good, headers={'Origin': 'https://evil.example'})[0] == 403 and saved() == before)
check('setup works', post('/api/setup', {**good, 'port': 1, 'demo': False, 'update_check': False})[0] == 200)
s = state(); d = saved()
check('everything was saved', [x['target'] for x in d['speakers']] == ['Kitchen', '192.0.2.2'] and d['token'] == 'abc.DEF-123' and d['timezone'] == 'Europe/London' and d['quiet']['start'] == '23:00' and d['quiet']['volume'] == 0.4, d)
check('and nothing it wasn\'t asked for', d['port'] == 24727 and d['update_check'] is True)
check('the speakers are connected', [x['state'] for x in s['speakers']] == ['online', 'online'] and not s['setup']['needed'], s['speakers'])
check('now / is the app and /setup goes there', go('/')[0] == 200 and go('/setup') == (302, '/'))
check('setup can\'t be done twice', post('/api/setup', good)[0] == 409)
restart(); check('it stays set up after a restart', go('/')[0] == 200 and len(state()['speakers']) == 2)

# ---- setup again
check('another website can\'t reset the app', post('/api/reset', {'what': 'setup'}, headers={'Origin': 'https://evil.example'})[0] == 403 and go('/')[0] == 200)
sid = state()['speakers'][0]['id']; limits(); c.patch(f'/api/speakers/{sid}', json={'volume': 0.7}); before = saved()
post('/api/reset', {'what': 'setup'})
check('start setup again keeps everything', go('/') == (302, '/setup') and {k: v for k, v in saved().items() if not k.startswith('setup')} == {k: v for k, v in before.items() if not k.startswith('setup')})
check('the page gets the speakers there are', state()['setup']['speakers'][0] == {'target': 'Kitchen', 'name': 'Kitchen'} and state()['setup']['again'])
restart(); check('also after a restart', go('/') == (302, '/setup'))
check('it can be left', post('/api/setup', {'cancel': True})[0] == 200 and saved() == before)
post('/api/reset', {'what': 'setup'}); post('/api/setup', {'speakers': [{'target': 'kitchen'}, {'target': 'TV'}]}); d = saved()
check('done again, a speaker keeps its own settings', d['speakers'][0]['volume'] == 0.7 and d['speakers'][0]['id'] == sid and len(d['speakers']) == 2 and d['token'] == 'abc.DEF-123', d['speakers'])

# ---- updating from 3.2
old = {'sound': 'x.mp3', 'chime_volume': 0.6, 'paused_until': 0, 'quiet': {'enabled': False, 'start': '22:00', 'end': '07:00', 'volume': 0.4, 'mode': 'lower'}, 'debounce': 3.0, 'other_apps': 'skip', 'rewind': 5.0, 'max_chime': 30.0,
       'token': 'oldtoken', 'host_ip': 'auto', 'speakers': [{'id': 'aa', 'target': '192.0.2.1', 'enabled': False, 'volume': 0.2, 'sound': None}]}
restart(old); d = saved()
check('an update never sees the setup page', go('/')[0] == 200 and go('/setup') == (302, '/'))
check('and keeps its settings', all(d[k] == old[k] for k in old if k not in ('speakers', 'sound')) and {k: d['speakers'][0][k] for k in old['speakers'][0]} == old['speakers'][0], d)
check('its port', main.PORT == 5000 and ':5000/doorbell?token=oldtoken' in state()['webhook'], main.PORT)
check('and answers at the new one too', {5000, 24727} <= set(main.listen_ports()), main.listen_ports())
check('a speaker that is off is still known by its name', saved()['speakers'][0]['name'] == 'Kitchen')
restart({'speakers': [], 'token': 'x'}); check('an old install without speakers isn\'t bothered either', go('/')[0] == 200)
restart('new', SPEAKERS='192.0.2.1'); check('nor one set up by environment variables', go('/')[0] == 200 and main.PORT == 24727)
restart('new', PORT='8123'); check('PORT decides', main.PORT == 8123 and main.listen_ports() == [8123] and saved()['port'] == 0)
os.environ['TCP_PORT_8123'] = '8124'; check('on br0 the port filled in on Unraid works as well', main.listen_ports() == [8123, 8124]); del os.environ['TCP_PORT_8123']

# ---- damaged settings files
for what, data in (('half a file', '{"sound": "x'), ('a list', '[1,2]'), ('nothing', ''), ('only brackets', '[' * 100000), ('zeros', '\0' * 500)):
    restart(data); check(f'{what} as settings.json: it starts, and keeps a copy', c.get('/health').status_code == 200 and os.path.exists(main.SETTINGS_FILE + '.broken'))
restart({**old, 'quiet': 5, 'chime_volume': 'loud', 'debounce': None, 'speakers': [None, 7, {}, {'target': 5}, {'target': 'Kitchen', 'volume': 'x', 'id': 3}], 'token': 7}); d = saved()
check('values that make no sense are replaced, the rest is kept', d['quiet']['start'] == '22:00' and d['chime_volume'] == 0.8 and d['debounce'] == 3 and d['token'] == '' and [s['target'] for s in d['speakers']] == ['Kitchen'] and d['speakers'][0]['volume'] is None and d['rewind'] == 5, d)
for body in ('[' * 100000, '{"chime_volume": 1' + '0' * 400 + '}', '{"chime_volume": NaN}', 'x', '7'):
    limits(); check(f'odd JSON is refused politely: {body[:22]}', c.put('/api/settings', data=body, content_type='application/json').status_code == 400)
limits(); check('and too much of it', c.put('/api/settings', data=b'"' + b'x' * 2_000_000 + b'"', content_type='application/json').status_code == 413)

# ---- connecting, online, offline
restart({**old, 'speakers': [{'target': '192.0.2.77'}, {'target': 'Kitchen'}]})
far, near = main.bell.speakers.values(); real = time.monotonic
check('not found yet is connecting, not offline', (far.state, near.state) == ('connecting', 'online'))
main.time = type('T', (), {**{k: staticmethod(getattr(time, k)) for k in ('time', 'sleep', 'tzset')}, 'monotonic': staticmethod(lambda: real() + shift)}); shift = 46
check('after 45 seconds it is offline', far.state == 'offline' and near.state == 'online'); shift = 0
near.new_connection_status(type('S', (), {'status': 'LOST'})); check('one that drops out is connecting again', near.state == 'connecting' and state()['speakers'][1]['online'] is False); shift = 46
check('and then offline', near.state == 'offline'); near.new_connection_status(type('S', (), {'status': 'CONNECTED'}))
check('and online when it is back', near.state == 'online'); main.time = time

# ---- Demo Mode
before = saved(); CASTS['192.0.2.1'].media_controller.calls.clear(); real_rings = len(main.bell.history); limits()
c.put('/api/settings', json={'demo': True}); s = state()
check('Demo Mode shows pretend speakers', s['demo'] and [x['name'] for x in s['speakers']] == ['Kitchen', 'Living Room', 'Bedroom'] and all(x['model'] == 'Demo' for x in s['speakers']))
limits(); c.patch(f"/api/speakers/{s['speakers'][0]['id']}", json={'volume': 0.1}); c.post('/api/speakers', json={'target': 'Office'}); c.delete(f"/api/speakers/{s['speakers'][2]['id']}")
check('they can be changed', [x['name'] for x in state()['speakers']] == ['Kitchen', 'Living Room', 'Office'] and state()['speakers'][0]['volume'] == 0.1)
limits(); main.bell._last_ring = 0; main.bell.sounds.add_starter(); main.bell._pick_sound(); before['sound'] = saved()['sound']; c.get('/doorbell?token=oldtoken'); s = state()
check('a ring only reaches those', s['rings'][0]['status'] == 'rang' and any(x['busy'] for x in s['speakers']) and not CASTS['192.0.2.1'].media_controller.calls)
restart(); check('it stays on after a restart', state()['demo']); limits()
c.put('/api/settings', json={'demo': False}); s = state()
check('off: the real ones are back as they were, and nothing is left behind', {**saved(), 'port': 0} == {**before, 'port': 0} and [x['target'] for x in s['speakers']] == ['192.0.2.77', 'Kitchen'] and len(s['rings']) == 0, (saved(), before))
restart('new'); post('/api/setup', {'demo': True}); check('the setup can start the demo', state()['demo'] and go('/')[0] == 200 and saved()['speakers'] == [])

# ---- time zone
restart(old); limits(); r = c.put('/api/settings', json={'timezone': 'Pacific/Kiritimati'}).get_json()
check('the time zone counts at once', r['timezone'] == 'Pacific/Kiritimati' and time.localtime().tm_gmtoff == 14 * 3600, time.localtime().tm_gmtoff)
restart(); check('and after a restart', time.localtime().tm_gmtoff == 14 * 3600)
limits(); c.put('/api/settings', json={'timezone': ''}); check('empty is the server\'s own again', time.localtime().tm_gmtoff == 0)
limits(); check('a made-up one is refused', c.put('/api/settings', json={'timezone': '/etc/passwd'}).status_code == 400)
limits(); m = c.get('/world-map.json'); zones = [z[0] for z in m.get_json()['zones']]; bad = []
for z in zones:
    try: main.valid_zone(z)
    except ValueError: bad.append(z)
check('the server knows every zone on the map', m.status_code == 200 and len(zones) > 300 and not bad, bad)

# ---- update checker
answer = {'status': 200, 'body': b'', 'headers': {}, 'wait': 0}
class GitHub(http.server.BaseHTTPRequestHandler):
    asked = []
    def do_GET(self):
        GitHub.asked.append((self.path, dict(self.headers))); time.sleep(answer['wait'])
        self.send_response(answer['status']); [self.send_header(*h) for h in answer['headers'].items()]; self.end_headers()
        try: self.wfile.write(answer['body'])
        except OSError: pass
    def log_message(self, *a): pass
web = http.server.ThreadingHTTPServer(('127.0.0.1', 0), GitHub); web.daemon_threads = True; threading.Thread(target=web.serve_forever, daemon=True).start()
main.Updates.URL = f'http://127.0.0.1:{web.server_port}/CHANGELOG.md'
def look(**a):
    answer.update({'status': 200, 'body': b'', 'headers': {}, 'wait': 0}, **a); main.updates.checked_at = None; return post('/api/update/check', {})[1]
log = f'# Changelog\n\n## 99.0.0\n\n- **New:** <script>alert(1)</script> [here](https://x.example)\n  and more\n\n## {main.VERSION}\n\n- old\n'.encode()
u = look(body=log); check('a newer version is found, with what is new', u['newer'] and u['latest'] == '99.0.0' and '<script>' in u['notes'] and 'https' not in u['notes'] and 'old' not in u['notes'] and not u['error'], u)
n = len(GitHub.asked); post('/api/update/check', {}); check('by hand at most once a minute', len(GitHub.asked) == n)
check('nothing about the home is sent', set(GitHub.asked[0][1]) <= {'Accept-Encoding', 'Host', 'User-Agent', 'Connection'}, GitHub.asked[0])
main.updates.latest = None
u = look(status=302, headers={'Location': f'http://127.0.0.1:{web.server_port}/elsewhere'}); check('a redirect isn\'t followed', u['error'] == 'GitHub answered 302' and not u['newer'] and not any('elsewhere' in p for p, _ in GitHub.asked), u)
u = look(body=log + b'x' * 600_000); check('nor a huge answer read', u['error'] == 'The answer was too long' and not u['latest'], u)
u = look(body=b'## 99999999.0.0\n## 9.9\n## v9.9.9\n## 9.9.9-beta\n'); check('silly version numbers aren\'t believed', u['error'] == 'GitHub sent no version number' and not u['latest'], u)
main.Updates.SECONDS = 0.5; u = look(wait=1.2, body=log); check('no answer: it says so, and doesn\'t hang', u['error'] == "Couldn't reach GitHub" and not u['newer'], u)
main.Updates.SECONDS = 10; u = look(status=500); check('an error at GitHub', u['error'] == 'GitHub answered 500')
u = look(body=log.replace(b'99.0.0', b'1.0.0')); check('an older one isn\'t offered', not u['newer'] and u['latest'] == main.VERSION, u)
here = os.environ.get('CHANGELOG') or os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'CHANGELOG.md')
if os.path.exists(here): check('CHANGELOG.md starts with this version', main.Updates.HEADING.search(open(here).read()).group(0).split()[1] == main.VERSION)

# ---- backup
restart({**old, 'speakers': [{'target': '192.0.2.1', 'volume': 0.2, 'sound': 'mine.mp3'}, {'target': 'Living Room', 'enabled': False}, {'target': '192.0.2.99'}], 'timezone': 'Asia/Tokyo'}); limits()
def tone(n): return b'ID3' + bytes(range(256)) * n
for name, n in (('mine.mp3', 8), ('x.mp3', 4)): main.bell.sounds.add(name, tone(n))
main.bell.store.set('sound', 'x.mp3'); r = c.get('/api/backup'); text = r.get_data(as_text=True); b = json.loads(text)
check('a backup is a file to save', r.status_code == 200 and 'attachment; filename="doorbell-backup-20' in r.headers['Content-Disposition'] and r.headers['Cache-Control'] == 'no-store')
check('without the token or any address', 'oldtoken' not in text and '192.0.2' not in text and 'host' not in text, text[:300])
check('with speakers by name, chimes and choices', [s['name'] for s in b['data']['speakers']] == ['Kitchen', 'Living Room'] and [s['name'] for s in b['data']['sounds']] == ['x.mp3', 'mine.mp3'] and b['data']['settings']['rewind'] == 5, b['data']['speakers'])
restart('new'); code, r = post('/api/backup', b); s = state()
check('imported on a new install', code == 200 and r == {'speakers': 2, 'sounds': 2} and s['setup']['needed'] and len(s['setup']['speakers']) == 2 and s['settings']['sound'] == 'x.mp3' and s['settings']['rewind'] == 5 and s['settings']['timezone'] == 'Asia/Tokyo', (code, r))
check('the speakers are found by their names', [(x['state'], x['volume'], x['sound'], x['enabled']) for x in s['speakers']] == [('online', 0.2, 'mine.mp3', True), ('online', None, None, False)], s['speakers'])
check('the chimes are the same', main.bell.sounds.get('mine.mp3') == tone(8))
restart({**old, 'speakers': [{'target': '192.0.2.1', 'volume': 0.9}]}); before = saved(); post('/api/backup', b); d = saved()
check('on one that is in use it only adds', [x['target'] for x in d['speakers']] == ['192.0.2.1', 'Living Room'] and d['speakers'][0]['volume'] == 0.9 and d['rewind'] == 5 and d['token'] == 'oldtoken' and d['timezone'] == '', d['speakers'])
check('importing it twice adds nothing', post('/api/backup', b)[1] == {'speakers': 0, 'sounds': 0})
snap = lambda: (saved(), sorted((x['name'], x['size']) for x in main.bell.sounds.list())); before = snap()
def but(**kw): x = json.loads(text); x['data'].update(kw); return x
one = base64.b64encode(tone(4)).decode()
hostile = {'not a backup': {}, 'another app\'s': {**b, 'format': 'x-backup'}, 'a newer version\'s': {**b, 'version': 2}, 'version true': {**b, 'version': True}, 'no data': {**b, 'data': None}, 'speakers no list': but(speakers={'a': 1}), 'a speaker no object': but(speakers=['x']),
           'a nameless speaker': but(speakers=[{'name': ''}]), 'a volume of 7': but(speakers=[{'name': 'New', 'volume': 7}]), 'a path as a chime': but(sounds=[{'name': '../../evil.mp3', 'data': one}]), 'a page as a chime': but(sounds=[{'name': 'a.html', 'data': one}]),
           'a hidden chime': but(sounds=[{'name': '.a.mp3', 'data': one}]), 'broken base64': but(sounds=[{'name': 'new.mp3', 'data': '%%%'}]), 'no sound in it': but(sounds=[{'name': 'new.mp3'}]), 'a chime of 1 byte': but(sounds=[{'name': 'new.mp3', 'data': 'eA=='}]),
           'a good chime, then a bad speaker': but(sounds=[{'name': 'new.mp3', 'data': one}], speakers=[{'name': 'New', 'volume': 'x'}]), 'a bad zone': but(timezone='../x'), 'too many': but(speakers=[{'name': str(i)} for i in range(500)]), 'bad settings': but(settings={'quiet': {'start': 'x'}})}
for what, x in hostile.items():
    code, r = post('/api/backup', x); check(f'a backup with {what} changes nothing', code == 400 and r['error'] and snap() == before, (code, r))
limits(); check('nor one with 100000 brackets', c.post('/api/backup', data='[' * 100000).status_code == 400 and snap() == before)
limits(); big = c.post('/api/backup', data=b'{"x": "' + b'a' * (main.MAX_BACKUP_MB * 1024 * 1024) + b'"}'); check('nor a huge one', big.status_code == 413 and snap() == before, big.get_json())
main.MAX_LIBRARY_MB = 0.004; code, r = post('/api/backup', but(sounds=[{'name': 'n1.mp3', 'data': one}, {'name': 'n2.mp3', 'data': base64.b64encode(tone(40)).decode()}])); main.MAX_LIBRARY_MB = 500
check('no room for all its chimes: none is added', code == 400 and snap() == before, (code, r))
post('/api/backup', but(speakers=[{'name': '<img src=x onerror=alert(1)>'}])); check('a hostile name is only text', any(x['target'].startswith('<img') for x in state()['speakers']))
try: main._no_secrets({'a': [{'authToken': 1}]}); ok = False
except ValueError: ok = True
check('a field that sounds like a secret stops an export', ok)

# ---- erase
main.bell.store._write({**saved()}); open(main.SETTINGS_FILE + '.broken', 'w').write('{"token": "oldtoken"}'); limits()
check('erasing needs the word', post('/api/reset', {'what': 'everything', 'confirm': 'yes'})[0] == 400 and saved()['token'] == 'oldtoken')
c.post('/api/test', json={}); port = main.PORT; check('erased', post('/api/reset', {'what': 'everything', 'confirm': 'ERASE'})[0] == 200)
def everywhere(word): return [f for d, _, fs in os.walk(main.DATA_DIR) for f in fs if word in open(os.path.join(d, f), 'rb').read()]
s = state()
check('the token isn\'t anywhere in the data folder', not everywhere(b'oldtoken') and not everywhere(b'192.0.2'), os.listdir(main.DATA_DIR))
check('no speakers, rings, log or chimes are left', s['speakers'] == [] and s['rings'] == [] and [x['name'] for x in s['sounds']] == ['Ding_Dong.wav'] and 'token=' not in s['webhook'] and len(c.get('/api/logs').get_json()['lines']) <= 2)
check('it starts like a new one, on the same port', go('/') == (302, '/setup') and main.PORT == port == saved()['port'])
check('the file is still private', stat.S_IMODE(os.stat(main.SETTINGS_FILE).st_mode) == 0o600)
restart(); check('also after a restart', go('/') == (302, '/setup') and state()['speakers'] == [])

# ---- limits
limits(); codes = [c.get('/api/backup').status_code for _ in range(32)]; check('what costs a lot is limited', codes == [200] * 30 + [429] * 2, codes[-3:])
limits(); check('and so are plain reads', {c.get('/api/logs').status_code for _ in range(600)} == {200} and c.get('/api/logs').status_code == 429)

print(f'\n{sum(results)}/{len(results)} passed')
main.bell.stop(); sys.exit(0 if all(results) else 1)
