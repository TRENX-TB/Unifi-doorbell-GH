"""Bugs that must not come back, against speakers that behave like real ones: status arrives late, connections drop."""
import base64, os, sys, threading, time
os.environ['UI_PASSWORD'] = 'pässword'
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim
from sim import *

results = []
def check(name, ok, extra=''):
    results.append(bool(ok)); print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'   {extra}'))

class NotConnected(Exception): pass

class RealisticMC(FakeMC):
    """play_media returns at once; a resumed track's status arrives `lag` seconds later; a newer load replaces it."""
    lag = 0.0; loading = False; pending = None; fail_on = (); n = 0
    def _up(self):
        if self.cast.down: raise NotConnected('Chromecast is connecting...')
    def play_media(self, url, ct, **kw):
        self._up(); self.n += 1
        if self.n in self.fail_on: self.cast.drop(self.cast.down_for); raise NotConnected('Chromecast is connecting...')
        if self.pending: self.pending.cancel()
        if self.lag and 'ring=' not in url:
            self.calls.append(('sent', url)); self.pending = threading.Timer(self.lag, lambda: FakeMC.play_media(self, url, ct, **kw)); self.pending.start()
            if self.loading: self.status.content_id, self.status.player_state, self.status.idle_reason = url, 'IDLE', None   # newer speakers: "loading"
            return
        FakeMC.play_media(self, url, ct, **kw)
    def pause(self, timeout=None): self._up(); FakeMC.pause(self)
    def stop(self, timeout=None): self._up(); FakeMC.stop(self)

class RealisticCast(FakeCast):
    down = False; down_for = 0.6
    def drop(self, seconds):
        """The socket dies: the library forgets the status, then reconnects by itself and asks for it again."""
        self.down, self.kept, self.status = True, self.status, None
        self.media_controller.status = MediaStatus()
        for l in self.conn: l.new_connection_status(types.SimpleNamespace(status='LOST'))
        def back():
            self.down = False
            for l in self.conn: l.new_connection_status(types.SimpleNamespace(status='CONNECTED'))
            time.sleep(0.05); self.status = self.kept
        threading.Timer(seconds, back).start()
    def _up(self):
        if self.down: raise NotConnected('Chromecast is connecting...')
    def set_volume(self, v, timeout=None): self._up(); FakeCast.set_volume(self, v)
    def set_volume_muted(self, m, timeout=None): self._up(); FakeCast.set_volume_muted(self, m)
    def quit_app(self, timeout=None): self._up(); FakeCast.quit_app(self)
import types
sim.FakeMC, sim.FakeCast = RealisticMC, RealisticCast

main = boot([device('192.0.2.1', 'Kitchen', 0.3, DMR), device('192.0.2.2', 'Hall', 0.25)])
bell, c = main.bell, main.app.test_client()
auth = lambda pw: {'Authorization': 'Basic ' + base64.b64encode(('x:' + pw).encode()).decode()}

# 5 accented secrets
check('5 accented UI password logs in', c.get('/api/state', headers=auth('pässword')).status_code == 200, c.get('/api/state', headers=auth('pässword')).status_code)
check('5 wrong password is refused', c.get('/api/state', headers=auth('password')).status_code == 401)
check('5 wrong accented password is refused', c.get('/api/state', headers=auth('pàssword')).status_code == 401)
check('5 no password is refused', c.get('/api/state').status_code == 401)
bell.store.update(lambda d: d.update(token='abc'))
check('5 accented webhook token is refused, not a server error', c.get('/doorbell?token=é').status_code == 401, c.get('/doorbell?token=é').status_code)
check('5 accented token in the header too', c.get('/doorbell', headers={'X-Doorbell-Token': 'é'}).status_code == 401)
check('5 right token still works', c.get('/doorbell?token=abc').status_code == 200)
bell.store.update(lambda d: d.update(token='')); main.UI_PASSWORD = ''

with open(os.path.join(main.SOUNDS_DIR, 'ding.mp3'), 'wb') as f: f.write(b'x' * 1000)
for s in list(bell.speakers): bell.remove_speaker(s)
k = bell.add_speaker('192.0.2.1'); time.sleep(0.2)
bell.store.update(lambda d: d.update(sound='ding.mp3', debounce=0.0))
cast = sim.CASTS['192.0.2.1']; mc = cast.media_controller
SONG = 'http://radio/song.mp3'
def settle(limit=12):
    t = time.time(); time.sleep(0.05)
    while time.time() - t < limit and (k.busy or k._ring.is_set() or cast.down): time.sleep(0.02)
    time.sleep(0.1)
def music(vol=0.3):
    if mc.pending: mc.pending.cancel()
    mc.fail_on = (); mc.lag = 0; cast.status.volume_level = vol; cast.status.volume_muted = False
    FakeMC.play_media(mc, SONG, 'audio/mpeg', title='Song', stream_type='BUFFERED', current_time=60); mc.calls.clear(); mc.n = 0
res = lambda i: list(bell.history[i]['results'].values())[0]

# control: nothing changes for an ordinary ring
music(); bell.ring('t'); settle()
check('control: one press resumes the music at the old volume', mc.status.content_id == SONG and cast.status.volume_level == 0.3 and res(0)['detail'] == 'Resumed Song', res(0))
pos = mc.status.current_time

# 1 second press while the music is still loading again
music(); mc.lag = 0.8; bell.ring('t')
while not any(x[0] == 'sent' for x in mc.calls if isinstance(x, tuple)): time.sleep(0.002)
time.sleep(0.1); mc.calls.clear(); t0 = time.time(); bell.ring('t'); settle(); time.sleep(1.0)
check('1 music comes back after a second press during the resume', mc.status.content_id == SONG and mc.status.player_state == 'PLAYING', (mc.status.content_id, mc.status.player_state))
check('1 at the same place and volume', abs(mc.status.current_time - pos) < 1 and cast.status.volume_level == 0.3, (mc.status.current_time, pos, cast.status.volume_level))
check('1 no pointless pause before the second chime', 'pause' not in mc.calls, mc.calls)
check('1 Activity says so', res(0)['detail'] == 'Resumed Song', res(0))
music(); mc.lag = 0.8; bell.ring('t')
while not any(x[0] == 'sent' for x in mc.calls if isinstance(x, tuple)): time.sleep(0.002)
time.sleep(0.02); cast.set_volume(0.55); bell.ring('t'); settle(); time.sleep(1.0)
check('1 a volume set in between is kept', cast.status.volume_level == 0.55 and mc.status.content_id == SONG, cast.status.volume_level)
music(); mc.lag, mc.loading = 0.8, True; bell.ring('t')
while not any(x[0] == 'sent' for x in mc.calls if isinstance(x, tuple)): time.sleep(0.002)
time.sleep(0.1); bell.ring('t'); settle(); time.sleep(1.0); mc.loading = False
check('1 same when the speaker reports the track as loading', mc.status.content_id == SONG and mc.status.player_state == 'PLAYING', (mc.status.content_id, mc.status.player_state))
mc.lag = 0; mc.status = MediaStatus(); mc.status.content_id = 'x'; cast.app_id = None; cast.status.volume_level = 0.2
bell.ring('t'); settle(); check('1 an idle speaker stays idle afterwards', cast.app_id is None and cast.status.volume_level == 0.2, (cast.app_id, cast.status.volume_level))
bell.ring('t'); settle(); check('1 and again on the next ring', cast.app_id is None and res(0)['detail'] == 'Played, volume restored', res(0))

# 2 connection drops
music(); cast.down_for = 0.6; mc.fail_on = (2,); bell.ring('t'); time.sleep(0.06); bell.ring('t'); settle()
check('2 drop during a repeat press: volume restored', cast.status.volume_level == 0.3, cast.status.volume_level)
check('2 drop during a repeat press: music resumed', mc.status.content_id == SONG and mc.status.player_state == 'PLAYING', mc.status.content_id)
check('2 no press left on "Playing…"', all(res(i)['status'] != 'pending' for i in (0, 1)), [res(0), res(1)])
check('2 the press that failed is the one marked', res(0)['status'] == 'error', [res(0), res(1)])
music(); bell.ring('t'); time.sleep(0.08); cast.drop(0.5); settle()
check('2 drop during an ordinary chime: volume restored', cast.status.volume_level == 0.3, cast.status.volume_level)
check('2 drop during an ordinary chime: music resumed', mc.status.content_id == SONG, (mc.status.content_id, res(0)))
music(); cast.down_for = 0.4; mc.fail_on = (1,); bell.ring('t'); settle()
check('2 drop as the chime is sent: paused music carries on', mc.status.content_id == SONG and mc.status.player_state == 'PLAYING', (mc.status.content_id, mc.status.player_state))
music(); bell.ring('t'); time.sleep(0.08); cast.drop(0.5); 
def takeover(): cast.app_id = 'SPOTIFY'
threading.Timer(0.3, takeover).start(); settle()
check('2 someone else cast during the drop: left alone', cast.app_id == 'SPOTIFY' and res(0)['detail'] == 'Someone cast something else', (cast.app_id, res(0)))
music(); bell.ring('t'); time.sleep(0.05); bell.ring('t'); settle()
check('2 ordinary repeat press: the first one is finished too', res(1)['status'] == 'ok' and res(0)['detail'] == 'Resumed Song', [res(0), res(1)])

bell.store.update(lambda d: d.update(chime_volume=0.3)); music(0.3)
def stuck(v, timeout=None): raise NotConnected('no answer to volume commands')
cast.set_volume = stuck; t0 = time.time(); bell.ring('t'); settle(20); took = time.time() - t0; del cast.set_volume
check('2 a fixed-volume speaker is not held up', took < 3 and mc.status.content_id == SONG, took); bell.store.update(lambda d: d.update(chime_volume=0.8))

# 3 reconnecting
real_sleep = time.sleep; good = main.pychromecast.get_chromecast_from_cast_info; tries = []
def flaky(info, z, **kw):
    tries.append(info.host)
    if len(tries) <= 2: raise OSError('simulated')
    return good(info, z, **kw)
alive = {'v': False}; sim.Socket.is_alive = lambda self: alive['v']
main.pychromecast.get_chromecast_from_cast_info = flaky
main.time = types.SimpleNamespace(**{n: getattr(time, n) for n in ('monotonic', 'time')}, sleep=lambda s: real_sleep(0.03 if s >= 15 else s))
threading.excepthook = lambda a: None
w = threading.Thread(target=bell._watchdog, daemon=True); w.start(); real_sleep(0.4); alive['v'] = True; real_sleep(0.3)
check('3 watchdog survives a failed reconnect', w.is_alive())
check('3 and the speaker is connected again', k.cast is not None and k.connected and len(tries) >= 3, (k.cast, len(tries)))
main.time = time; main.pychromecast.get_chromecast_from_cast_info = good

# 4 live log across a restart
import importlib
old_last = c.get('/api/logs').get_json()['lines'][-1]['seq']
real_sleep(0.01); fresh = main.MemoryLog(); logging = main.logging
for i in range(3): fresh.emit(logging.LogRecord('x', logging.INFO, '', 0, f'after restart {i}', None, None))
got = fresh.since(old_last)
check('4 a page left open gets the new run\'s log lines', [l['msg'] for l in got] == [f'after restart {i}' for i in range(3)], (old_last, [l['seq'] for l in fresh.lines]))
check('4 nothing is sent twice', fresh.since(got[-1]['seq'] if got else 0) == [] and all(isinstance(l['seq'], int) and l['seq'] < 2**53 for l in fresh.lines))
check('4 a first request still gets everything', len(c.get('/api/logs').get_json()['lines']) > 5)

# 6 automatic host IP
bell._last_ip = '127.0.0.1'; bell.store.update(lambda d: d.update(host_ip='auto'))
class NoNetwork:
    def __init__(self, *a): raise OSError('Network is unreachable')
real_socket = main.socket.socket; main.socket.socket = NoNetwork; first = bell.host_ip
class Net:
    def __init__(self, *a): pass
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def connect(self, a): pass
    def getsockname(self): return ('192.0.2.9', 1)
main.socket.socket = Net; second = bell.host_ip; main.socket.socket = NoNetwork; third = bell.host_ip; main.socket.socket = real_socket
check('6 host IP is found once the network is up', first == '127.0.0.1' and second == '192.0.2.9', (first, second))
check('6 and then remembered', third == '192.0.2.9', third)
print(f'\n{sum(results)}/{len(results)} passed')
sys.exit(0 if all(results) else 1)
