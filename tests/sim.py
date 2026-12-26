"""Test double for pychromecast: fake speakers on a fake network, enough of the library for main.py to run end to end.
A chime URL (it carries ?ring=) plays for a moment and then reports FINISHED, like a real speaker."""
import os, sys, tempfile, threading, time, types, uuid as uuidlib

DMR = 'CC1AD845'   # Default Media Receiver (pychromecast.config.APP_MEDIA_RECEIVER)
CASTS = {}         # host -> FakeCast
DEVICES = []       # CastInfo-like records, filled by boot()


class CastInfo:
    def __init__(self, host, name, model='Google Home', cast_type='cast'):
        self.host, self.friendly_name, self.model_name, self.cast_type = host, name, model, cast_type
        self.uuid = str(uuidlib.uuid5(uuidlib.NAMESPACE_DNS, host)); self.port = 8009


def device(host, name, volume=0.3, app_id=None, model='Google Home', cast_type='cast'):
    return {'info': CastInfo(host, name, model, cast_type), 'volume': volume, 'app_id': app_id}


class Status:
    def __init__(self, volume):
        self.volume_level = volume; self.volume_muted = False


class MediaStatus:
    def __init__(self):
        self.content_id = None; self.content_type = None; self.stream_type = None; self.player_state = 'IDLE'
        self.media_metadata = {}; self.current_time = 0; self.idle_reason = None

    @property
    def adjusted_current_time(self): return self.current_time


class FakeMC:
    def __init__(self, cast):
        self.cast = cast; self.status = MediaStatus(); self.listeners = []; self.calls = []

    def register_status_listener(self, l): self.listeners.append(l)

    def _tell(self):
        for l in list(self.listeners): l.new_media_status(self.status)

    def play_media(self, url, content_type, title=None, stream_type='BUFFERED', current_time=None, autoplay=True, metadata=None, **kw):
        self.calls.append(('play', url, content_type, current_time, autoplay))
        self.cast.app_id = DMR
        s = self.status
        s.content_id, s.content_type, s.stream_type, s.media_metadata = url, content_type, stream_type, dict(metadata or {'title': title})
        s.player_state = 'PLAYING' if autoplay else 'PAUSED'; s.idle_reason = None; s.current_time = current_time or 0
        if 'ring=' in url:   # a chime: it starts, plays briefly, finishes
            def run():
                time.sleep(0.05); self._tell()
                time.sleep(0.15)
                if s.content_id == url: s.player_state = 'IDLE'; s.idle_reason = 'FINISHED'; self._tell()
            threading.Thread(target=run, daemon=True).start()

    def pause(self, timeout=None): self.calls.append('pause'); self.status.player_state = 'PAUSED'
    def stop(self, timeout=None): self.calls.append('stop'); self.status.player_state = 'IDLE'


class Socket:
    def is_alive(self): return True


class FakeCast:
    def __init__(self, spec):
        info = spec['info']
        self.cast_info, self.name, self.host = info, info.friendly_name, info.host
        self.status = Status(spec['volume']); self.app_id = spec['app_id']; self.log = []
        self.media_controller = FakeMC(self); self.socket_client = Socket(); self.conn = []

    @property
    def app_display_name(self): return 'Default Media Receiver' if self.app_id == DMR else (self.app_id and 'Spotify')

    @property
    def is_idle(self): return self.app_id is None

    def register_connection_listener(self, l): self.conn.append(l)

    def start(self):
        st = types.SimpleNamespace(status='CONNECTED')
        for l in self.conn: l.new_connection_status(st)

    def disconnect(self, timeout=None): pass
    def set_volume(self, v, timeout=None): self.log.append(('vol', round(v, 3))); self.status.volume_level = round(v, 3)
    def set_volume_muted(self, m, timeout=None): self.log.append(('mute', m)); self.status.volume_muted = m
    def quit_app(self, timeout=None): self.log.append('quit'); self.app_id = None


class HostBrowser:
    def __init__(self, hosts): self.hosts = list(hosts)
    def update_hosts(self, hosts): self.hosts = list(hosts)


class CastBrowser:
    def __init__(self, listener, zconf, known_hosts=None):
        self.listener = listener; self.devices = {}; self.host_browser = HostBrowser(known_hosts or [])

    def start_discovery(self):
        for d in DEVICES:
            self.devices[d['info'].uuid] = d['info']
            self.listener.add_callback(d['info'].uuid, 'service')

    def stop_discovery(self): pass


class SimpleCastListener:
    def __init__(self, add_callback=None, remove_callback=None, update_callback=None): self.add_callback = add_callback


def _modules():
    pc = types.ModuleType('pychromecast')
    pc.get_chromecast_from_cast_info = lambda info, zconf, **kw: CASTS[info.host]
    cfg = types.ModuleType('pychromecast.config'); cfg.APP_MEDIA_RECEIVER = DMR
    ctl = types.ModuleType('pychromecast.controllers'); med = types.ModuleType('pychromecast.controllers.media')
    med.MEDIA_PLAYER_STATE_BUFFERING, med.MEDIA_PLAYER_STATE_IDLE = 'BUFFERING', 'IDLE'
    med.MEDIA_PLAYER_STATE_PAUSED, med.MEDIA_PLAYER_STATE_PLAYING = 'PAUSED', 'PLAYING'
    med.STREAM_TYPE_BUFFERED, med.STREAM_TYPE_LIVE = 'BUFFERED', 'LIVE'
    med.MediaStatusListener = type('MediaStatusListener', (), {})
    disc = types.ModuleType('pychromecast.discovery')
    disc.CastBrowser, disc.SimpleCastListener, disc.create_zeroconf = CastBrowser, SimpleCastListener, lambda: object()
    sock = types.ModuleType('pychromecast.socket_client')
    sock.CONNECTION_STATUS_CONNECTED = 'CONNECTED'; sock.ConnectionStatusListener = type('ConnectionStatusListener', (), {})
    pc.config, pc.controllers, pc.discovery, pc.socket_client = cfg, ctl, disc, sock
    ctl.media = med
    for name, m in [('pychromecast', pc), ('pychromecast.config', cfg), ('pychromecast.controllers', ctl),
                    ('pychromecast.controllers.media', med), ('pychromecast.discovery', disc), ('pychromecast.socket_client', sock)]:
        sys.modules[name] = m


def boot(devices):
    """Install the fakes, point DATA_DIR at a new temp folder, import main and start it. Returns the main module."""
    DEVICES[:] = devices
    for d in devices: CASTS[d['info'].host] = FakeCast(d)
    _modules()
    os.environ['DATA_DIR'] = tempfile.mkdtemp(prefix='doorbell-test-')
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.environ.get('DOORBELL_DIR', os.path.join(here, '..')))
    import main
    main.bell.start()
    time.sleep(0.2)
    return main
