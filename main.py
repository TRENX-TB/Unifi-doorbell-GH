"""
Doorbell -> Google Cast speakers, with a web UI.

Hit /doorbell (GET or POST) and every enabled speaker plays the chime, then
goes back to exactly what it was doing: same volume, same mute state, and the
same audio resumed from where it left off where possible.

Open http://<server>:5000/ for the control panel: enable/disable speakers,
per-speaker volume and chime, upload sounds, run tests, quiet hours,
do-not-disturb, ring history and a live log.

Speed and reliability:
  * Speakers are discovered once and kept permanently connected (auto
    reconnect), so a ring is just "send play command".
  * Each speaker has its own worker; a slow/offline one never delays others.
  * The chime ends when the speaker reports it finished, not on a timer.
  * Sounds are cached in memory and served with the right MIME type.

The first start opens a setup page (/setup). Everything you change is saved to
DATA_DIR/settings.json. Environment variables only seed the first run, except
PORT, DATA_DIR, APP_PASSWORD, APP_USERNAME, ALLOWED_HOSTS, TRUST_PROXY,
TRUSTED_PROXY and FRAME_ANCESTORS, which are read at every start, and TZ, which
counts until a time zone is chosen in the app. All of them are explained in
.env.example.
"""

import array
import base64
import binascii
import contextlib
import copy
import hashlib
import hmac
import html
import http.client
import io
import ipaddress
import itertools
import json
import logging
import math
import os
import re
import secrets
import shutil
import signal
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import wave
import zoneinfo
from collections import deque
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import quote, urlsplit

from flask import Flask, Response, abort, jsonify, redirect, request, send_file, send_from_directory
from werkzeug.exceptions import BadRequest, HTTPException
from werkzeug.utils import secure_filename

import pychromecast
from pychromecast.config import APP_MEDIA_RECEIVER
from pychromecast.controllers.media import (
    MEDIA_PLAYER_STATE_BUFFERING,
    MEDIA_PLAYER_STATE_IDLE,
    MEDIA_PLAYER_STATE_PAUSED,
    MEDIA_PLAYER_STATE_PLAYING,
    STREAM_TYPE_BUFFERED,
    STREAM_TYPE_LIVE,
    MediaStatusListener,
)
from pychromecast.discovery import CastBrowser, SimpleCastListener, create_zeroconf
from pychromecast.socket_client import (
    CONNECTION_STATUS_CONNECTED,
    ConnectionStatusListener,
)

VERSION = "3.3.2"   # also the newest heading in CHANGELOG.md: that is what the update checker of others reads
REPO = "TRENX-TB/Unifi-doorbell-GH"

# ---------------------------------------------------------------------------
# Environment (fixed at startup)
# ---------------------------------------------------------------------------

def _env(name, default):
    value = os.environ.get(name)
    return default if value is None or value.strip() == "" else value.strip()


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PORT = 24727   # an uncommon one, so it doesn't get in the way of other apps
OLD_PORT = 5000        # up to version 3.2: installs from then keep it, because UniFi and bookmarks have it
PORT = 0               # the port in the addresses the app gives out; Doorbell() sets it (choose_port)
DATA_DIR = _env("DATA_DIR", os.path.join(BASE_DIR, "data"))   # map this to a volume in Docker
SOUNDS_DIR = os.path.join(DATA_DIR, "sounds")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
STATIC_DIR = os.path.join(BASE_DIR, "static")
UI_PASSWORD = _env("APP_PASSWORD", "") or _env("UI_PASSWORD", "")   # optional: protects the web UI + API
UI_USERNAME = _env("APP_USERNAME", "admin") if _env("APP_PASSWORD", "") else None   # None: UI_PASSWORD, the older setting, takes any name
ALLOWED_HOSTS = {h.strip().casefold() for h in _env("ALLOWED_HOSTS", "").split(",") if h.strip()}   # extra names the UI may be opened under, * = any
TRUSTED_PROXY = _env("TRUSTED_PROXY", "")   # address of a reverse proxy whose X-Forwarded-* headers may be believed
FRAME_ANCESTORS = _env("FRAME_ANCESTORS", "self").strip("'")   # who may show the UI in a frame: self, none or addresses
if FRAME_ANCESTORS in ("self", "none"):
    FRAME_ANCESTORS = f"'{FRAME_ANCESTORS}'"   # as a Content-Security-Policy writes them
MAX_UPLOAD_MB = 15
MAX_LIBRARY_MB = 500          # all sounds together
MAX_BACKUP_SOUNDS_MB = 40     # as many chimes as fit in this go into a backup
MAX_BACKUP_MB = 60            # the file itself: sounds take a third more room in it

AUDIO_TYPES = {
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".wav": "audio/wav",
    ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg", ".flac": "audio/flac",
}

START_TIMEOUT_SECONDS = 6.0   # chime not started by then -> send once more
CONNECTING_SECONDS = 45.0     # how long a speaker counts as "connecting" before it is "offline"
RECONNECT_SECONDS = 45.0      # how long a dropped speaker gets to come back so it can be put back as it was
RESUME_GRACE_SECONDS = 10.0   # how long resumed audio can take to show up in the speaker's status
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

# ---------------------------------------------------------------------------
# Logging (also kept in memory for the UI's live log)
# ---------------------------------------------------------------------------

class Refused(ValueError):
    """Something the app says no to. `say` is a sentence for the user; the text of any other error never leaves the server."""
    def __init__(self, say):
        super().__init__(say)
        self.say = say


class MemoryLog(logging.Handler):
    def __init__(self, size=400):
        super().__init__()
        self.lines = deque(maxlen=size)
        # starts at the clock, so a page left open across a restart still sees the new lines as newer than its last one
        self._seq = itertools.count(int(time.time() * 1000))

    def emit(self, record):
        try:
            self.lines.append({
                "seq": next(self._seq),
                "t": datetime.fromtimestamp(record.created).strftime("%H:%M:%S"),
                "level": record.levelname,
                "msg": record.getMessage(),
            })
        except Exception:
            pass

    def since(self, seq):
        return [l for l in list(self.lines) if l["seq"] > seq]


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S")
logging.getLogger("pychromecast").setLevel(logging.WARNING)
logging.getLogger("zeroconf").setLevel(logging.WARNING)
logging.getLogger("werkzeug").setLevel(logging.WARNING)
log = logging.getLogger("doorbell")
memlog = MemoryLog()
log.addHandler(memlog)

PLAYING_STATES = (MEDIA_PLAYER_STATE_PLAYING, MEDIA_PLAYER_STATE_BUFFERING)
ACTIVE_STATES = PLAYING_STATES + (MEDIA_PLAYER_STATE_PAUSED,)


def _is_ip(text):
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def _same_secret(supplied, expected):
    """Constant-time comparison; as bytes, because compare_digest refuses text with accents."""
    return hmac.compare_digest(supplied.encode("utf-8", "surrogateescape"), expected.encode("utf-8", "surrogateescape"))


def _try(fn, what=""):
    """Run one step; a failure must never stop the rest of a restore."""
    try:
        fn()
        return True
    except Exception as e:
        log.warning("  %sfailed (%s: %s)", f"{what} " if what else "", type(e).__name__, e)
        return False


# ---------------------------------------------------------------------------
# Settings: one JSON file, replaced atomically on every change
# ---------------------------------------------------------------------------

def _new_speaker(target, volume=None, name=None):
    """target: what it is found by, its address or its name. name: what it calls itself, remembered for when it is off."""
    return {"id": secrets.token_hex(4), "target": target, "name": name, "enabled": True, "volume": volume, "sound": None}


def _env_num(name, default, lo, hi):
    """A number from the environment; one that makes no sense is reported and replaced by the default."""
    try:
        return _num(_env(name, default), lo, hi, name)
    except ValueError as e:
        log.warning("%s, using %s", e, default)
        return default


def _seed_settings():
    """First-run defaults, taken from the environment variables."""
    speakers = []
    for entry in _env("SPEAKERS", "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        target, volume = entry, None
        if "=" in entry:
            name, _, vol = entry.rpartition("=")
            try:
                target, volume = name.strip(), max(0.0, min(1.0, float(vol)))
            except ValueError:
                pass
        speakers.append(_new_speaker(target, volume))
    quiet = _env("QUIET_HOURS", "")
    q_start, q_end = (quiet.split("-") + ["07:00"])[:2] if "-" in quiet else ("22:00", "07:00")
    return {
        "sound": _env("SOUND_FILE", "doorbell.mp3"),
        "chime_volume": _env_num("CHIME_VOLUME", 0.8, 0, 1),
        "paused_until": 0,              # 0 = active, -1 = paused until resumed, else epoch seconds
        "quiet": {"enabled": bool(quiet), "start": q_start.strip(), "end": q_end.strip(),
                  "volume": _env_num("QUIET_VOLUME", 0.4, 0, 1), "mode": "lower"},
        "debounce": _env_num("DEBOUNCE_SECONDS", 3.0, 0, 60),
        "other_apps": _env("OTHER_APPS", "interrupt").lower(),
        "rewind": _env_num("RESUME_REWIND_SECONDS", 2.0, 0, 60),
        "max_chime": _env_num("MAX_CHIME_SECONDS", 30.0, 5, 600),
        "token": _env("DOORBELL_TOKEN", ""),
        "host_ip": _env("HOST_IP", "auto"),
        "timezone": "",                 # "" = the server's own (TZ)
        "update_check": True,
        "demo": False,
        "setup_done": False,
        "setup_again": False,           # started again from the settings: it can be left without changing anything
        "port": 0,
        "speakers": speakers,
    }


class Store:
    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.data = self._load()

    def _load(self):
        data = _seed_settings()
        saved = None
        try:
            with open(self.path, encoding="utf-8") as f:
                saved = json.load(f)
            if not isinstance(saved, dict):
                raise Refused("not a list of settings")
        except FileNotFoundError:
            pass
        except (OSError, ValueError, RecursionError) as e:
            log.error("settings.json unreadable (%s); keeping a copy as settings.json.broken and starting fresh", e)
            _try(lambda: shutil.copy(self.path, self.path + ".broken"))
            saved = None
        self.existed = saved is not None
        for key, value in (saved or {}).items():
            if key in data and not self._fits(key, value, data[key]):
                log.warning("settings.json: '%s' is damaged, using the default", key)
            elif isinstance(data.get(key), dict):
                data[key].update(value)
            else:
                data[key] = value
        data["speakers"] = [self._whole(s) for s in data["speakers"]
                            if isinstance(s, dict) and isinstance(s.get("target"), str) and s["target"]]
        self.from_before_setup = self.existed and "setup_done" not in saved   # an update from version 3.2 or older
        if self.from_before_setup or not self.existed:   # new ones can be set up by environment variables too
            data["setup_done"] = bool(data["speakers"] or (self.existed and data["token"]))
        self._write(data)
        return data

    @staticmethod
    def _whole(saved):
        """A saved speaker with anything missing filled in, and without values that make no sense."""
        speaker = _new_speaker(saved["target"])
        for key, value in saved.items():
            if key == "volume" and value is not None:
                try:
                    value = _num(value, 0, 1, "Volume")
                except ValueError:
                    continue
            if key == "id" and not (isinstance(value, str) and value):
                continue
            speaker[key] = value
        return speaker

    @staticmethod
    def _fits(key, value, default):
        """Is this the kind of value the app expects there? Someone may have edited the file, or a disk may have damaged it."""
        if key in NUMBER_SETTINGS:
            with contextlib.suppress(ValueError):
                return bool(_num(value, *NUMBER_SETTINGS[key]) >= 0)
            return False
        if isinstance(default, (bool, dict, list, str)):
            return isinstance(value, type(default))
        return isinstance(value, (int, float))

    def _write(self, data):
        tmp = self.path + ".tmp"
        try:
            mode = os.stat(self.path).st_mode & 0o777
        except OSError:
            mode = 0o600   # new: it holds the webhook token, so for its owner only
        with open(tmp, "w", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())   # on the disk before it replaces the old one, so a power cut can't leave an empty file
        with contextlib.suppress(OSError):   # some network drives have no permissions
            os.chmod(tmp, mode)
        os.replace(tmp, self.path)

    def update(self, fn):
        """fn mutates a copy; the copy becomes current only if fn succeeds."""
        with self._lock:
            new = copy.deepcopy(self.data)
            fn(new)
            self._write(new)
            self.data = new
            return new

    def set(self, key, value):
        self.update(lambda d: d.update({key: value}))

    def erase(self, keep):
        """As if newly installed. What was in the files is overwritten first, so the token can't be read back from them."""
        with self._lock:
            for path in (self.path, self.path + ".tmp", self.path + ".broken"):
                with contextlib.suppress(FileNotFoundError):
                    size = os.path.getsize(path)
                    with open(path, "r+b") as f:
                        f.write(b"\0" * size)
                        f.flush()
                        os.fsync(f.fileno())
                    os.remove(path)
            self.data = {**_seed_settings(), **{k: self.data[k] for k in keep}}
            self._write(self.data)


def clean_target(value):
    """A speaker's address or name, as typed."""
    target = str(value or "").strip()
    if not target or len(target) > 100 or not target.isprintable():
        raise Refused("Enter an IP address or the speaker's name")
    return target


def _num(value, lo, hi, name):
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        raise Refused(f"{name} must be a number") from None
    if not lo <= v <= hi:
        raise Refused(f"{name} must be between {lo} and {hi}")
    return v


# setting: lowest, highest, what error messages call it
NUMBER_SETTINGS = {
    "chime_volume": (0, 1, "Volume"),
    "debounce": (0, 60, "Debounce"),
    "rewind": (0, 60, "Rewind"),
    "max_chime": (5, 600, "Cut-off"),
}


def valid_zone(name):
    """The time zone's name if the server knows it, "" for the server's own."""
    if name == "":
        return name
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_+-]{1,30}(/[A-Za-z0-9_+-]{1,30}){0,2}", name):
        raise Refused("That isn't a time zone")
    try:
        zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, OSError, ValueError):
        raise Refused("The server doesn't know that time zone") from None
    return name


_SERVER_TZ = os.environ.get("TZ")


def use_zone(name):
    """Quiet hours and the log follow at once, without a restart."""
    if name or _SERVER_TZ:
        os.environ["TZ"] = name or _SERVER_TZ
    else:
        os.environ.pop("TZ", None)
    if hasattr(time, "tzset"):   # not on Windows
        time.tzset()


def validate_settings(patch, sounds):
    """Whitelist + type-check a partial settings update from the UI."""
    out = {}
    for key, value in patch.items():
        if key == "sound":
            if not sounds.exists(value):
                raise Refused("That sound doesn't exist")
            out[key] = value
        elif key in NUMBER_SETTINGS:
            out[key] = _num(value, *NUMBER_SETTINGS[key])
        elif key == "other_apps":
            if value not in ("interrupt", "skip"):
                raise Refused("other_apps must be interrupt or skip")
            out[key] = value
        elif key == "token":
            value = str(value or "").strip()
            if len(value) > 128 or not re.fullmatch(r"[A-Za-z0-9._~-]*", value):
                raise Refused("Token can only use letters, numbers and . _ ~ -")
            out[key] = value
        elif key == "host_ip":
            value = str(value or "").strip()
            if value.lower() != "auto" and not _is_ip(value):
                raise Refused("Host IP must be an IP address or 'auto'")
            out[key] = value
        elif key == "timezone":
            out[key] = valid_zone(value)
        elif key == "update_check":
            out[key] = bool(value)
        elif key == "quiet" and isinstance(value, dict):
            q = {}
            for k, v in value.items():
                if k == "enabled":
                    q[k] = bool(v)
                elif k in ("start", "end"):
                    if not TIME_RE.match(str(v)):
                        raise Refused("Times must be HH:MM")
                    q[k] = v
                elif k == "volume":
                    q[k] = _num(v, 0, 1, "Quiet volume")
                elif k == "mode":
                    if v not in ("lower", "silent"):
                        raise Refused("mode must be lower or silent")
                    q[k] = v
            out[key] = q
        else:
            raise Refused(f"Unknown setting: {key}")
    return out


# ---------------------------------------------------------------------------
# Sounds library
# ---------------------------------------------------------------------------

STARTER_CHIME = "Ding_Dong.wav"


def make_chime(path):
    """A plain "ding, dong", worked out here, so a new install can ring before anybody has uploaded a sound."""
    rate = 22050
    wave_out = [0.0] * int(rate * 2.4)
    for start, note, seconds in ((0.0, 659.26, 1.5), (0.55, 523.25, 1.85)):
        first = int(start * rate)
        for harmonic, loudness, fade in ((1, 1.0, 3.0), (2, 0.35, 4.5), (3, 0.16, 6.5), (4.2, 0.08, 10.0)):
            step = 2 * math.pi * note * harmonic / rate
            for n in range(int(seconds * rate)):
                t = n / rate
                wave_out[first + n] += loudness * min(1.0, t / 0.004) * math.exp(-fade * t) * math.sin(step * n)
    tail = int(rate * 0.05)
    for n in range(tail):   # no click at the end
        wave_out[-1 - n] *= n / tail
    top = max(map(abs, wave_out))
    samples = array.array("h", (int(v / top * 29000) for v in wave_out))
    if sys.byteorder == "big":
        samples.byteswap()
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(samples.tobytes())


class Sounds:
    def __init__(self, directory):
        self.dir = directory
        os.makedirs(directory, exist_ok=True)
        self._cache = {}
        self._lock = threading.Lock()

    def seed(self, name):
        """First run: copy the doorbell.mp3 that sits next to main.py."""
        legacy = os.path.join(BASE_DIR, name)
        if not self.list() and os.path.isfile(legacy):
            shutil.copy(legacy, os.path.join(self.dir, os.path.basename(name)))
            log.info("Copied %s into the sounds library", name)

    def add_starter(self):
        if not self.list():
            make_chime(os.path.join(self.dir, STARTER_CHIME))
            log.info("Added a simple chime to start with. Upload your own under Chimes")

    def _path(self, name):
        if not isinstance(name, str) or not name or "\0" in name or os.path.basename(name) != name:
            return None
        if os.path.splitext(name)[1].lower() not in AUDIO_TYPES:
            return None
        return os.path.join(self.dir, name)

    def exists(self, name):
        return self._path(name) is not None and name in os.listdir(self.dir)

    def content_type(self, name):
        return AUDIO_TYPES.get(os.path.splitext(name)[1].lower(), "audio/mpeg")

    def list(self):
        items = []
        for name in sorted(os.listdir(self.dir), key=str.casefold):
            path = self._path(name)
            if path and os.path.isfile(path):
                st = os.stat(path)
                items.append({"name": name, "size": st.st_size, "mtime": int(st.st_mtime)})
        return items

    def get(self, name):
        path = self._path(name)
        if not path:
            return None
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return None
        with self._lock:
            hit = self._cache.get(name)
            if hit and hit[0] == mtime:
                return hit[1]
        with open(path, "rb") as f:
            data = f.read()
        with self._lock:
            self._cache[name] = (mtime, data)
        return data

    @staticmethod
    def clean_name(filename):
        """What a sound will be called here, or None if it isn't one."""
        stem, ext = os.path.splitext(secure_filename(filename or ""))
        return (stem or "sound")[:60] + ext.lower() if ext.lower() in AUDIO_TYPES else None

    def save(self, storage):
        return self._add(storage.filename, storage.save)

    def add(self, filename, data):
        def write(path):
            with open(path, "wb") as f:
                f.write(data)
        return self._add(filename, write)

    def _add(self, filename, write):
        name = self.clean_name(filename)
        if not name:
            raise Refused("Use MP3, M4A, AAC, WAV, OGG or FLAC")
        path = os.path.join(self.dir, name)
        tmp = f"{path}.{secrets.token_hex(4)}.upload"
        try:
            write(tmp)
            size = os.path.getsize(tmp)
            if size < 256:
                raise Refused("That file is empty")
            if size + sum(s["size"] for s in self.list() if s["name"] != name) > MAX_LIBRARY_MB * 1024 * 1024:
                raise Refused(f"The sounds library is full (max {MAX_LIBRARY_MB} MB). Delete a chime first")
            os.replace(tmp, path)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.remove(tmp)
        with self._lock:
            self._cache.pop(name, None)
        log.info("Added sound %s (%d KB)", name, size // 1024)
        return name

    def erase(self):
        for entry in os.scandir(self.dir):   # unfinished uploads too
            if entry.is_file(follow_symlinks=False):
                os.remove(entry.path)
        with self._lock:
            self._cache.clear()

    def delete(self, name):
        path = self._path(name)
        if not path or not os.path.isfile(path):
            raise Refused("Sound not found")
        os.remove(path)
        with self._lock:
            self._cache.pop(name, None)
        log.info("Deleted sound %s", name)


# ---------------------------------------------------------------------------
# What a speaker was doing before the doorbell
# ---------------------------------------------------------------------------

class Snapshot:
    IDLE, MEDIA, APP = "idle", "media", "app"

    def __init__(self, cast, rewind):
        status = cast.status
        ms = cast.media_controller.status
        self.volume = status.volume_level
        self.muted = status.volume_muted
        self.app_name = cast.app_display_name or "an app"
        self.content_id = ms.content_id
        self.content_type = ms.content_type
        self.stream_type = ms.stream_type
        self.metadata = dict(ms.media_metadata or {})
        self.title = self.metadata.get("title")
        self.was_playing = ms.player_state in PLAYING_STATES
        self.position = max(0.0, (ms.adjusted_current_time or 0.0) - rewind)

        active = ms.player_state in ACTIVE_STATES
        url_like = bool(self.content_id) and str(self.content_id).startswith(("http://", "https://"))
        if cast.is_idle or not active:
            self.kind = self.IDLE
        elif url_like and self.content_type:
            self.kind = self.MEDIA
        else:
            self.kind = self.APP

    def describe(self):
        vol = f"vol {self.volume:.2f}{' muted' if self.muted else ''}"
        if self.kind == self.IDLE:
            return f"idle, {vol}"
        state = "playing" if self.was_playing else "paused"
        if self.kind == self.MEDIA:
            at = "" if self.stream_type == STREAM_TYPE_LIVE else f" at {self.position:.0f}s"
            return f"{state} '{self.title or self.content_id}'{at}, {vol}"
        return f"{state} in {self.app_name}, {vol}"


# ---------------------------------------------------------------------------
# One speaker: persistent connection + its own worker thread
# ---------------------------------------------------------------------------

class Speaker(MediaStatusListener, ConnectionStatusListener):
    _ring_ids = itertools.count(1)

    def __init__(self, sid, bell):
        self.id = sid
        self.bell = bell
        self.cast = None
        self.connected = False
        self.busy = False
        self._stopped = False
        self._pending = None
        self._event = None         # the ring being played now
        self._resuming = None      # (snapshot, chime url, time) of audio sent back to the speaker but maybe not loaded yet
        self._ring = threading.Event()
        self._chime_done = threading.Event()
        self._chime_url = None
        self._chime_started = False
        self._chime_retried = False
        self._chime_sent_at = 0.0
        self._trouble_since = time.monotonic()   # since when it can't be reached; None while it can
        threading.Thread(target=self._worker, name=f"spk-{sid}", daemon=True).start()

    # -- config / identity --------------------------------------------------

    @property
    def cfg(self):
        return next((s for s in self.bell.configs if s["id"] == self.id), {})

    @property
    def target(self):
        return self.cfg.get("target", "?")

    @property
    def name(self):
        """What the speaker calls itself, also while it is off."""
        return (self.cast.name if self.cast else None) or self.cfg.get("name")

    @property
    def state(self):
        """Not having heard from a speaker yet isn't the same as it being off."""
        if self.connected:
            return "online"
        since = self._trouble_since
        return "connecting" if since is not None and time.monotonic() - since < CONNECTING_SECONDS else "offline"

    @property
    def label(self):
        name = self.name
        return f"{name} ({self.target})" if name and name != self.target else self.target

    def matches(self, info):
        target = self.target
        return target == info.host or (info.friendly_name or "").casefold() == target.casefold()

    def attach(self, cast):
        self.cast = cast
        cast.register_connection_listener(self)
        cast.media_controller.register_status_listener(self)
        cast.start()

    def shutdown(self):
        self._stopped = True
        self._ring.set()
        cast, self.cast = self.cast, None
        if cast:
            threading.Thread(target=lambda: _try(lambda: cast.disconnect(timeout=2)), daemon=True).start()

    # -- pychromecast callbacks (socket thread: keep tiny) ------------------

    def new_connection_status(self, status):
        now_connected = status.status == CONNECTION_STATUS_CONNECTED
        if now_connected != self.connected:
            self.connected = now_connected
            self._trouble_since = None if now_connected else time.monotonic()
            if now_connected:
                log.info("[✔] ONLINE: %s", self.label)
            elif not self._stopped:
                log.warning("[X] OFFLINE: %s (%s), will keep retrying", self.label, status.status)

    def new_media_status(self, status):
        url = self._chime_url
        if not url or status.content_id != url:
            return
        if status.player_state in PLAYING_STATES:
            self._chime_started = True
        elif status.player_state == MEDIA_PLAYER_STATE_IDLE and (self._chime_started or status.idle_reason):
            if status.idle_reason == "ERROR":
                log.warning("[%s] Speaker reported an error playing the chime", self.label)
            self._chime_done.set()

    def load_media_failed(self, queue_item_id, error_code):
        if self._chime_url:
            log.warning("[%s] Chime failed to load (code %s)", self.label, error_code)
            self._chime_done.set()

    # -- ringing ------------------------------------------------------------

    def _result(self, event, status, detail):
        if event is not None:
            event["results"][self.id] = {"name": self.name or self.target,
                                         "status": status, "detail": detail}

    def ring(self, event, sound, force=False):
        if not force and not self.cfg.get("enabled", True):
            self._result(event, "skip", "Disabled")
            return
        if not (self.cast and self.connected and self.cast.status):
            what = "Still connecting" if self.state == "connecting" else "Offline"
            self._result(event, "skip", what)
            log.warning("[%s] %s, skipping", self.label, what)
            return
        self._result(event, "pending", "Sending…")
        if self._ring.is_set() and self._pending:   # an earlier press is still waiting its turn: this one replaces it
            self._result(self._pending[0], "skip", "Pressed again")
        self._pending = (event, sound)
        self._ring.set()

    def _worker(self):
        while not self._stopped:
            self._ring.wait()
            self._ring.clear()
            if self._stopped:
                break
            try:
                self._session()
            except Exception as e:
                log.exception("[%s] Unexpected error during doorbell", self.label)
                self._result(self._event, "error", str(e) or type(e).__name__)
            finally:
                self.busy = False
                self._chime_url = None

    def chime_volume(self):
        s = self.bell.store.data
        vol = self.cfg.get("volume")
        vol = s["chime_volume"] if vol is None else vol
        if self.bell.in_quiet_hours() and s["quiet"]["mode"] == "lower":
            vol = min(vol, s["quiet"]["volume"])
        return vol

    def _session(self):
        self._event, sound = self._pending
        settings = self.bell.store.data
        cast = self.cast
        mc = cast.media_controller
        t0 = time.monotonic()

        snap = Snapshot(cast, settings["rewind"])
        playing_now = snap.was_playing
        resuming, self._resuming = self._resuming, None
        if (resuming and snap.kind == Snapshot.IDLE and t0 - resuming[2] < RESUME_GRACE_SECONDS
                and snap.content_id in (resuming[1], resuming[0].content_id)):
            # pressed again while the audio from before the last chime is still loading: that audio is what to go back to
            resuming[0].volume, resuming[0].muted = snap.volume, snap.muted
            snap = resuming[0]
        log.info("[%s] Before: %s", self.label, snap.describe())

        if snap.kind == Snapshot.APP and settings["other_apps"] == "skip":
            log.info("[%s] Busy in %s, leaving it alone", self.label, snap.app_name)
            self._result(self._event, "skip", f"Busy in {snap.app_name}")
            return

        self.busy = True
        chime_volume = self.chime_volume()

        if playing_now:   # stop current audio blaring at chime volume
            _try(lambda: mc.pause(timeout=1.5), "pause")

        try:
            self._play_chime(mc, sound)
            if snap.muted:
                _try(lambda: cast.set_volume_muted(False, timeout=2), "unmute")
            _try(lambda: cast.set_volume(chime_volume, timeout=2), "set volume")
            ms = (time.monotonic() - t0) * 1000
            log.info("[%s] Chime sent in %.0f ms", self.label, ms)
            self._result(self._event, "pending", f"Playing at {round(chime_volume * 100)}%")

            while (outcome := self._wait_for_chime(cast, mc, settings["max_chime"])) == "ring":
                self._result(self._event, "ok", "Pressed again")
                self._event, sound = self._pending
                log.info("[%s] Pressed again, restarting chime", self.label)
                self._result(self._event, "pending", "Restarted chime")
                self._play_chime(mc, sound)
        except Exception:   # the connection went as the chime was being sent: still put the speaker back
            self._restore(cast, mc, snap, chime_volume, "dropped")
            raise

        detail = self._restore(cast, mc, snap, chime_volume, outcome)
        self._result(self._event, "warn" if outcome in ("timeout", "dropped") else "ok", detail)

    def _play_chime(self, mc, sound):
        url = self.bell.sound_url(sound, next(self._ring_ids))
        self._chime_done.clear()
        self._chime_started = False
        self._chime_url = url
        self._chime_sent_at = time.monotonic()
        self._chime_retried = False
        mc.play_media(url, self.bell.sounds.content_type(sound), title="Doorbell",
                      stream_type=STREAM_TYPE_BUFFERED)

    def _wait_for_chime(self, cast, mc, max_chime):
        deadline = self._chime_sent_at + max_chime
        while True:
            if self._ring.is_set():
                self._ring.clear()
                if self._stopped:
                    return "timeout"
                return "ring"
            if self._chime_done.wait(0.1):
                return "done"
            if not (self.connected and cast.status):
                log.warning("[%s] Connection dropped during the chime", self.label)
                return "dropped"
            now = time.monotonic()
            if self._chime_started and (cast.app_id != APP_MEDIA_RECEIVER
                                        or mc.status.content_id != self._chime_url):
                return "taken_over"
            if (not self._chime_started and not self._chime_retried
                    and now - self._chime_sent_at > START_TIMEOUT_SECONDS):
                log.warning("[%s] Chime didn't start, retrying once", self.label)
                sound = self._pending[1]
                self._play_chime(mc, sound)
                self._chime_retried = True
                deadline = self._chime_sent_at + max_chime
            if now > deadline:
                log.warning("[%s] No 'finished' signal after %.0fs, moving on", self.label, max_chime)
                return "timeout"

    def _wait_connected(self, cast):
        """The library reconnects by itself; the speaker's status arrives just after."""
        deadline = time.monotonic() + RECONNECT_SECONDS
        while not (self.connected and cast.status):
            if self._stopped or time.monotonic() > deadline:
                return False
            time.sleep(0.2)
        return True

    def _insist(self, fn, what):
        """Like _try, but gives a speaker that doesn't answer time to come back: it mustn't stay at chime volume."""
        deadline = time.monotonic() + RECONNECT_SECONDS
        while True:
            try:
                return fn()
            except Exception as e:
                if self._stopped or time.monotonic() > deadline:
                    log.warning("[%s] Couldn't %s (%s: %s)", self.label, what, type(e).__name__, e)
                    return None
            time.sleep(0.5)

    def _restore(self, cast, mc, snap, chime_volume, outcome):
        chime_url, self._chime_url = self._chime_url, None
        if not self._wait_connected(cast):
            log.warning("[%s] Didn't come back, so its volume and audio couldn't be restored", self.label)
            return "Connection lost, couldn't restore"
        if outcome == "dropped" and not cast.is_idle and cast.app_id != APP_MEDIA_RECEIVER:
            outcome = "taken_over"
        if outcome == "timeout":
            _try(lambda: mc.stop(timeout=2), "stop")

        current = cast.status.volume_level
        if abs(current - chime_volume) >= 0.03:
            log.info("[%s] Volume changed during the chime, leaving it at %.2f", self.label, current)
        elif current != snap.volume:
            self._insist(lambda: cast.set_volume(snap.volume, timeout=2), "restore the volume")
        if snap.muted:
            self._insist(lambda: cast.set_volume_muted(True, timeout=2), "re-mute")

        if outcome == "taken_over":
            log.info("[%s] Something else started playing, not resuming", self.label)
            return "Someone cast something else"

        if snap.kind == Snapshot.MEDIA:
            live = snap.stream_type == STREAM_TYPE_LIVE
            stream_type = snap.stream_type if snap.stream_type in (STREAM_TYPE_LIVE, STREAM_TYPE_BUFFERED) else STREAM_TYPE_BUFFERED
            ok = _try(lambda: mc.play_media(
                snap.content_id, snap.content_type,
                current_time=None if live else snap.position,
                autoplay=snap.was_playing, stream_type=stream_type,
                metadata=snap.metadata or None,
            ), "resume")
            what = snap.title or "previous audio"
            if ok:
                self._resuming = (snap, chime_url, time.monotonic())
                log.info("[%s] Resumed '%s'%s", self.label, what, "" if live else f" at {snap.position:.0f}s")
                return f"Resumed {what}"
            return f"Couldn't resume {what}"

        if cast.app_id == APP_MEDIA_RECEIVER:
            _try(lambda: cast.quit_app(timeout=3), "quit app")
        if snap.kind == Snapshot.APP:
            log.info("[%s] Was playing in %s, which can't be resumed remotely", self.label, snap.app_name)
            return f"{snap.app_name} paused, press play to resume"
        log.info("[%s] Restored", self.label)
        return "Played, volume restored"

    def info(self):
        cfg = self.cfg
        cast = self.cast
        status = cast.status if cast and self.connected else None
        return {
            "id": self.id,
            "target": cfg.get("target"),
            "name": self.name,
            "model": cast.cast_info.model_name if cast and getattr(cast, "cast_info", None) else None,
            "enabled": cfg.get("enabled", True),
            "volume": cfg.get("volume"),
            "sound": cfg.get("sound"),
            "found": cast is not None,
            "online": self.connected,
            "state": self.state,
            "busy": self.busy,
            "app": cast.app_display_name if status else None,
            "current_volume": round(status.volume_level, 2) if status else None,
            "muted": bool(status.volume_muted) if status else False,
        }


class DemoSpeaker(Speaker):
    """A pretend speaker for Demo Mode. It answers like a real one, but nothing leaves the server."""

    def __init__(self, sid, bell):
        self.id, self.bell = sid, bell
        self.cast, self.connected, self.busy, self._trouble_since = None, True, False, None
        self._stopped = True   # the network checks leave it alone
        self._chime_ends = None

    def matches(self, info):
        return False

    def shutdown(self):
        if self._chime_ends:
            self._chime_ends.cancel()

    def ring(self, event, sound, force=False):
        if not force and not self.cfg.get("enabled", True):
            self._result(event, "skip", "Disabled")
            return
        if self._chime_ends:
            self._chime_ends.cancel()
        self.busy = True
        self._result(event, "pending", f"Playing at {round(self.chime_volume() * 100)}%")

        def end():
            self.busy = False
            self._result(event, "ok", "Played (demo)")
        self._chime_ends = threading.Timer(2.5, end)
        self._chime_ends.daemon = True
        self._chime_ends.start()

    def info(self):
        return {**super().info(), "model": "Demo", "found": True, "current_volume": self.cfg.get("level", 0.3)}


# ---------------------------------------------------------------------------
# The doorbell: discovery, speakers, ringing, history
# ---------------------------------------------------------------------------

def choose_port(store):
    """The port in the addresses the app gives out. PORT decides; without it, installs from before 3.3 keep the one they had."""
    fixed = int(_env_num("PORT", 0, 0, 65535))
    if fixed:
        return fixed
    if not store.data["port"]:
        store.set("port", OLD_PORT if store.existed else DEFAULT_PORT)
    return int(store.data["port"])


def demo_speakers():
    """What Demo Mode starts with. Only ever in memory, so it can't mix with real speakers."""
    return [{**_new_speaker("Demo", volume, name), "level": level}
            for name, volume, level in (("Kitchen", None, 0.3), ("Living Room", 0.6, 0.25), ("Bedroom", 0.4, 0.4))]


class Doorbell:
    def __init__(self):
        global PORT
        self.store = Store(SETTINGS_FILE)
        PORT = choose_port(self.store)
        use_zone(self.store.data["timezone"])
        self.sounds = Sounds(SOUNDS_DIR)
        self.sounds.seed(self.store.data["sound"])
        if self.setup_needed and self.store.from_before_setup and self.sounds.list():
            self.store.set("setup_done", True)   # an older install that has its chimes already
        if self.setup_needed:
            self.sounds.add_starter()
        self._pick_sound()

        self.demo_configs = demo_speakers()
        self.speakers = {}
        self._histories = {False: deque(maxlen=60), True: deque(maxlen=60)}   # real rings, and those in Demo Mode
        self._ring_seq = itertools.count(1)
        self._lock = threading.Lock()
        self._discovery_lock = threading.Lock()
        self._sync_lock = threading.Lock()
        self._last_ring = 0.0
        self._last_ip = "127.0.0.1"
        self.zconf = None
        self.browser = None
        self.started_at = time.time()
        self.sync_speakers()

    def _pick_sound(self):
        """The default chime has to be one that is there."""
        if not self.sounds.exists(self.store.data["sound"]):
            first = next(iter(self.sounds.list()), None)
            if first:
                self.store.set("sound", first["name"])
            else:
                log.warning("No chime sounds yet: upload one in the web UI")

    # -- setup, demo --------------------------------------------------------

    @property
    def setup_needed(self):
        return not self.store.data["setup_done"]

    @property
    def demo(self):
        return self.store.data["demo"]

    @property
    def history(self):
        return self._histories[self.demo]

    @property
    def configs(self):
        """The speakers in use: the saved ones, or the pretend ones in Demo Mode."""
        return self.demo_configs if self.demo else self.store.data["speakers"]

    def edit_configs(self, fn):
        """fn changes the list of speakers in place."""
        if self.demo:
            new = copy.deepcopy(self.demo_configs)
            fn(new)
            self.demo_configs = new
        else:
            self.store.update(lambda d: fn(d["speakers"]))

    def sync_speakers(self):
        """Start what is new in the list, stop what is gone, and leave the rest alone."""
        with self._sync_lock:
            kind = DemoSpeaker if self.demo else Speaker
            old, now = self.speakers, {}
            for c in self.configs:
                spk = old.get(c["id"])
                now[c["id"]] = spk if type(spk) is kind else kind(c["id"], self)
            self.speakers = now
            for sid, spk in old.items():
                if now.get(sid) is not spk:
                    spk.shutdown()
        if self.browser and not self.demo:
            self.browser.host_browser.update_hosts(self._known_hosts())
            for spk in list(self.speakers.values()):
                if spk.cast is None:
                    self._attach_known(spk)

    def set_demo(self, on):
        """Swap the real speakers for pretend ones, or back. The real ones and their settings are kept."""
        if on == self.demo:
            return
        self.demo_configs = demo_speakers()
        self._histories[True].clear()
        self.store.set("demo", on)
        self.sync_speakers()
        log.info("Demo Mode on: rings don't reach your real speakers" if on else "Demo Mode off: your own speakers are back")

    def finish_setup(self, answers):
        """All of it is checked first and saved in one go, so a mistake leaves nothing half-stored."""
        if not self.setup_needed:
            raise Refused("The app is already set up")
        done = {"setup_done": True, "setup_again": False}
        if answers.get("cancel") is True:   # started again by mistake
            if not self.store.data["setup_again"]:
                raise Refused("Set the app up first")
            self.store.update(lambda d: d.update(done))
            return
        if answers.get("demo") is True:
            self.store.update(lambda d: d.update(done, demo=True))
            self.demo_configs = demo_speakers()
            self.sync_speakers()
            log.info("Set up in Demo Mode")
            return

        chosen = answers.get("speakers")
        if not isinstance(chosen, list) or not 1 <= len(chosen) <= 100:
            raise Refused("Add at least one speaker")
        targets = []
        for c in chosen:
            if not isinstance(c, dict):
                raise Refused("Add at least one speaker")
            target, name = clean_target(c.get("target")), c.get("name")
            if target.casefold() in (t.casefold() for t, _ in targets):
                raise Refused(f"{target} is in the list twice")
            targets.append((target, name.strip()[:100] if isinstance(name, str) and name.strip().isprintable() else None))
        allowed = ("sound", "token", "host_ip", "timezone", "quiet")
        patch = validate_settings({k: answers[k] for k in allowed if k in answers}, self.sounds)
        quiet = patch.pop("quiet", {})

        def apply(d):
            had = {s["target"].casefold(): s for s in d["speakers"]}
            d["speakers"] = [had.get(t.casefold()) or _new_speaker(t, name=n) for t, n in targets]
            d["quiet"].update(quiet)
            d.update(patch, demo=False, **done)
        self.store.update(apply)
        use_zone(self.store.data["timezone"])
        self.sync_speakers()
        log.info("Set up with %d speaker%s", len(targets), "" if len(targets) == 1 else "s")

    def setup_again(self):
        self.store.update(lambda d: d.update(setup_done=False, setup_again=True))
        log.info("Setup started again")

    def erase(self):
        """As if newly installed. Only the port is kept: the container and the doorbell's webhook go by it."""
        for spk in list(self.speakers.values()):
            spk.shutdown()
        self.store.erase(keep=("port",))
        self.sounds.erase()
        self.sounds.add_starter()
        self._pick_sound()
        for history in self._histories.values():
            history.clear()
        memlog.lines.clear()
        use_zone(self.store.data["timezone"])
        self.demo_configs = demo_speakers()
        self.sync_speakers()
        log.info("Everything was erased")

    # -- addresses ----------------------------------------------------------

    @property
    def host_ip(self):
        ip = self.store.data["host_ip"]
        if ip.lower() != "auto":
            return ip
        # looked up every time (it costs nothing), so a new address from the router doesn't need a restart
        probe = next((c["target"] for c in self.store.data["speakers"] if _is_ip(c["target"])), "192.0.2.1")   # else: any outside address
        try:
            with socket.socket(socket.AF_INET6 if ":" in probe else socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect((probe, 9))
                self._last_ip = sock.getsockname()[0]
        except OSError:
            pass   # no network just now: the last address known
        return self._last_ip

    @property
    def base_url(self):
        ip = self.host_ip
        return f"http://[{ip}]:{PORT}" if ":" in ip else f"http://{ip}:{PORT}"

    def sound_url(self, sound, ring_id):
        return f"{self.base_url}/sounds/{quote(sound)}?ring={ring_id}"

    # -- discovery ----------------------------------------------------------

    def start(self):
        self.zconf = create_zeroconf()
        self.browser = CastBrowser(SimpleCastListener(add_callback=self._on_found), self.zconf,
                                   self._known_hosts())
        self.browser.start_discovery()
        threading.Thread(target=self._watchdog, name="watchdog", daemon=True).start()

    def _known_hosts(self):
        return [s["target"] for s in self.store.data["speakers"] if _is_ip(s["target"])]

    def _on_found(self, uuid, _service):
        info = self.browser.devices.get(uuid)
        if info:
            self._attach_matching(info)

    def _connect(self, info):
        """tries=None: once connected, the library keeps reconnecting by itself."""
        return pychromecast.get_chromecast_from_cast_info(info, self.zconf, tries=None, retry_wait=2, timeout=5)

    def _attach_matching(self, info):
        with self._discovery_lock:
            for spk in list(self.speakers.values()):
                if spk.cast is None and not spk._stopped and spk.matches(info):
                    spk.attach(self._connect(info))
                    log.info("Found %s at %s", info.friendly_name, info.host)
                    self._remember_name(spk.id, info.friendly_name)

    def _remember_name(self, sid, name):
        if name and any(s["id"] == sid and s.get("name") != name for s in self.store.data["speakers"]):
            def apply(d):
                for s in d["speakers"]:
                    if s["id"] == sid:
                        s["name"] = name
            self.store.update(apply)

    def _attach_known(self, spk):
        """Connect a speaker the network scan has already found."""
        for info in list(self.browser.devices.values()):
            if spk.matches(info):
                self._attach_matching(info)
                break

    def discovered(self):
        if self.demo and not self.setup_needed:
            names = {c["name"] for c in self.demo_configs}
            return [{"name": n, "host": "Demo", "model": m, "group": False, "kind": "audio", "configured": False}
                    for n, m in (("Bathroom", "Nest Mini"), ("Office", "Nest Audio")) if n not in names]
        if not self.browser:
            return []
        out = []
        for info in list(self.browser.devices.values()):
            configured = any(s.matches(info) for s in self.speakers.values())
            kind = getattr(info, "cast_type", None)
            out.append({"name": info.friendly_name, "host": info.host, "model": info.model_name,
                        "group": kind == "group", "kind": kind, "configured": configured})   # kind: audio, cast (has a screen) or group
        return sorted(out, key=lambda d: (d["configured"], (d["name"] or "").casefold()))

    def _watchdog(self):
        time.sleep(15)
        reported = set()
        while True:
            for spk in list(self.speakers.values()):
                try:
                    self._check_speaker(spk, reported)
                except Exception as e:   # one failure mustn't end the checks: it's tried again in 30 s
                    log.warning("[%s] Reconnecting failed (%s: %s), will retry", spk.label, type(e).__name__, e)
            time.sleep(30)

    def _check_speaker(self, spk, reported):
        if spk._stopped:
            return
        if spk.cast is None:   # not found yet, or the last reconnect failed
            self._attach_known(spk)
        cast = spk.cast
        if cast is None:
            if spk.id not in reported:
                log.warning("[X] NOT FOUND yet: %s (still looking)", spk.target)
                reported.add(spk.id)
            return
        reported.discard(spk.id)
        if not cast.socket_client.is_alive():
            log.warning("[%s] Connection thread stopped, reconnecting", spk.label)
            with self._discovery_lock:
                spk.cast, spk.connected = None, False
                _try(lambda: cast.disconnect(timeout=1))
                spk.attach(self._connect(cast.cast_info))

    # -- speaker management -------------------------------------------------

    def add_speaker(self, target):
        target = clean_target(target)
        if any(target.casefold() in (s["target"].casefold(), (s["name"] or "").casefold()) for s in self.configs):
            raise Refused("That speaker is already added")
        new = _new_speaker("Demo", name=target) if self.demo else _new_speaker(target)
        self.edit_configs(lambda speakers: speakers.append(new))
        self.sync_speakers()
        log.info("Added speaker %s", target)
        return self.speakers[new["id"]]

    def update_speaker(self, sid, patch):
        if sid not in self.speakers:
            raise KeyError(sid)
        clean = {}
        if "enabled" in patch:
            clean["enabled"] = bool(patch["enabled"])
        if "volume" in patch:
            clean["volume"] = None if patch["volume"] is None else _num(patch["volume"], 0, 1, "Volume")
        if "sound" in patch:
            if patch["sound"] is not None and not self.sounds.exists(patch["sound"]):
                raise Refused("That sound doesn't exist")
            clean["sound"] = patch["sound"]

        def apply(speakers):
            for s in speakers:
                if s["id"] == sid:
                    s.update(clean)
        self.edit_configs(apply)
        if "enabled" in clean:
            log.info("%s %s", self.speakers[sid].label, "enabled" if clean["enabled"] else "disabled")

    def remove_speaker(self, sid):
        if sid not in self.speakers:
            raise KeyError(sid)
        label = self.speakers[sid].label

        def apply(speakers):
            speakers[:] = [s for s in speakers if s["id"] != sid]
        self.edit_configs(apply)
        self.sync_speakers()
        log.info("Removed speaker %s", label)

    # -- state --------------------------------------------------------------

    def in_quiet_hours(self, now=None):
        q = self.store.data["quiet"]
        if not q.get("enabled"):
            return False
        try:
            start = datetime.strptime(q["start"], "%H:%M").time()
            end = datetime.strptime(q["end"], "%H:%M").time()
        except (ValueError, KeyError):
            return False
        now = (now or datetime.now()).time()
        if start == end:
            return False
        return start <= now < end if start < end else (now >= start or now < end)

    def paused(self):
        until = self.store.data["paused_until"]
        return until == -1 or (until and until > time.time())

    def set_pause(self, minutes):
        if minutes is None or minutes == 0:
            value = 0
        elif minutes == -1:
            value = -1
        else:
            value = time.time() + _num(minutes, 1, 60 * 24 * 7, "Minutes") * 60
        self.store.set("paused_until", value)
        if value == 0:
            log.info("Doorbell resumed")
        elif value == -1:
            log.info("Doorbell paused until resumed")
        else:
            log.info("Doorbell paused until %s", datetime.fromtimestamp(value).strftime("%H:%M"))

    # -- ringing ------------------------------------------------------------

    def ring(self, source, test=False, speaker_id=None, sound=None):
        """Returns the ring event, or None if it was a duplicate press."""
        settings = self.store.data
        if not test:
            now = time.monotonic()
            with self._lock:
                if now - self._last_ring < settings["debounce"]:
                    return None
                self._last_ring = now

        sound = sound if sound and self.sounds.exists(sound) else None
        event = {
            "id": next(self._ring_seq), "ts": time.time(),
            "time": datetime.now().isoformat(timespec="seconds"),
            "source": source, "test": test, "status": "rang", "results": {},
            "quiet": self.in_quiet_hours(),
        }
        self.history.appendleft(event)

        if not test and self.paused():
            event["status"] = "paused"
            log.info("🔕 Doorbell pressed while paused (%s)", source)
            return event
        if not test and event["quiet"] and settings["quiet"]["mode"] == "silent":
            event["status"] = "silenced"
            log.info("🔕 Doorbell pressed during quiet hours, silenced (%s)", source)
            return event
        if not self.sounds.exists(sound or settings["sound"]):
            event["status"] = "nosound"
            log.error("No chime sound available: upload one in the web UI")
            return event

        log.info("🔔 %s (%s)%s", "Test" if test else "Doorbell!", source, " [quiet hours]" if event["quiet"] else "")
        targets = [self.speakers[speaker_id]] if speaker_id else list(self.speakers.values())
        for spk in targets:
            spk_sound = sound or spk.cfg.get("sound") or settings["sound"]
            if not self.sounds.exists(spk_sound):
                spk_sound = settings["sound"]
            spk.ring(event, spk_sound, force=bool(speaker_id))
        return event

    def state(self):
        s = self.store.data
        token = s["token"]
        return {
            "version": VERSION,
            "settings": {k: v for k, v in s.items() if k not in ("speakers", "demo", "setup_done", "setup_again", "port")},
            "speakers": [self.speakers[c["id"]].info() for c in self.configs if c["id"] in self.speakers],
            "sounds": self.sounds.list(),
            "discovered": self.discovered(),
            "rings": list(self.history)[:30],
            "paused": bool(self.paused()),
            "quiet_now": self.in_quiet_hours(),
            "webhook": f"{self.base_url}/doorbell" + (f"?token={token}" if token else ""),
            "host_ip": self.host_ip,
            "port": PORT,
            "data_dir": DATA_DIR,
            "uptime": int(time.time() - self.started_at),
            "now": time.time(),
            "ui_password": bool(UI_PASSWORD),
            "demo": self.demo,
            "timezone": s["timezone"] or _SERVER_TZ or "",
            "update": updates.status(),
            "setup": {"needed": True, "again": s["setup_again"],
                      "speakers": [{"target": c["target"], "name": c["name"]} for c in s["speakers"]]} if self.setup_needed else {"needed": False},
        }

    # -- backup -------------------------------------------------------------

    def backup(self):
        """Speakers, chimes and choices. Never the token, and no addresses: a speaker goes in by its name, and is found by it again."""
        s = self.store.data
        speakers, sounds, room = [], [], MAX_BACKUP_SOUNDS_MB * 1024 * 1024
        for c in s["speakers"]:
            name = c["name"] or (None if _is_ip(c["target"]) else c["target"])
            if name:
                speakers.append({"name": name, "enabled": bool(c["enabled"]), "volume": c["volume"], "chime": c["sound"]})
            else:
                log.warning("Backup: %s has never been online, so its name isn't known and it is left out", c["target"])
        for f in sorted(self.sounds.list(), key=lambda f: (f["name"] != s["sound"], f["size"])):   # the default first, then the small ones
            if f["size"] > room:
                log.warning("Backup: %s is left out, the file would be too big", f["name"])
                continue
            room -= f["size"]
            sounds.append({"name": f["name"], "data": base64.b64encode(self.sounds.get(f["name"])).decode()})
        return {"speakers": speakers, "sounds": sounds, "timezone": s["timezone"],
                "settings": {k: s[k] for k in (*NUMBER_SETTINGS, "sound", "other_apps", "quiet")}}

    def restore(self, clean):
        """Adds what isn't here yet; what is here already wins. The choices are only taken over by an app that isn't set up."""
        fresh = self.setup_needed and not self.store.data["setup_again"]
        added = []
        try:
            for name, data in clean["sounds"]:
                if not self.sounds.exists(name):
                    added.append(self.sounds.add(name, data))
            here = {x.casefold() for c in self.store.data["speakers"] for x in (c["target"], c["name"]) if x}
            new = [{**_new_speaker(sp["name"], sp["volume"], sp["name"]), "enabled": sp["enabled"],
                    "sound": sp["chime"] if self.sounds.exists(sp["chime"]) else None}
                   for sp in clean["speakers"] if sp["name"].casefold() not in here]
            patch = validate_settings(clean["settings"], self.sounds) if fresh else {}

            def apply(d):
                d["speakers"].extend(new)
                d["quiet"].update(patch.pop("quiet", {}))
                d.update(patch)
                if fresh:
                    d["timezone"] = clean["timezone"]
            self.store.update(apply)
        except Exception:   # all or nothing
            for name in added:
                _try(lambda name=name: self.sounds.delete(name))
            raise
        use_zone(self.store.data["timezone"])
        if not self.demo:
            self.sync_speakers()
        log.info("Backup imported: %d new speaker(s), %d new chime(s)", len(new), len(added))
        return {"speakers": len(new), "sounds": len(added)}

    def stop(self):
        if self.browser:
            _try(self.browser.stop_discovery)
        for spk in list(self.speakers.values()):
            spk.shutdown()


# ---------------------------------------------------------------------------
# Is there a newer version?
# ---------------------------------------------------------------------------

class Updates:
    """Reads one public file of the project on GitHub, CHANGELOG.md: its newest "## 1.2.3" heading is the newest version, and what is
    under it is what's new. Nothing is sent but the request itself, nothing is downloaded to run, and the app never updates itself.
    The answer isn't trusted: one fixed address, no redirects, a size and time limit, a strict version number, plain text."""

    URL = _env("UPDATE_URL", f"https://raw.githubusercontent.com/{REPO}/main/CHANGELOG.md")   # another one only for testing
    MAX_BYTES, SECONDS = 512 * 1024, 10
    HEADING = re.compile(r"^## +(\d{1,4})\.(\d{1,4})\.(\d{1,4})\s*$", re.M)

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    def __init__(self):
        self.latest, self.notes, self.checked_at, self.error = None, "", None, None
        self._lock = threading.Lock()

    def status(self):
        return {"current": VERSION, "latest": self.latest, "notes": self.notes, "checked_at": self.checked_at, "error": self.error,
                "newer": bool(self.latest and self._parts(self.latest) > self._parts(VERSION))}

    @staticmethod
    def _parts(version):
        return tuple(int(n) for n in version.split("."))

    def _read(self):
        request_ = urllib.request.Request(self.URL, headers={"User-Agent": "doorbell"})
        deadline, body = time.monotonic() + self.SECONDS, b""
        with urllib.request.build_opener(self._NoRedirect).open(request_, timeout=self.SECONDS) as answer:
            while chunk := answer.read1(65536):
                body += chunk
                if len(body) > self.MAX_BYTES:
                    raise Refused("The answer was too long")
                if time.monotonic() > deadline:
                    raise TimeoutError
        return body.decode("utf-8", "replace")

    def check(self):
        """At most once a minute."""
        with self._lock:
            if self.checked_at and time.time() - self.checked_at < 60:
                return self.status()
            try:
                text = self._read()
                found = [(tuple(map(int, m.groups())), m.end()) for m in self.HEADING.finditer(text)]
                if not found:
                    raise Refused("GitHub sent no version number")
                self.latest, self.error = ".".join(map(str, max(found)[0])), None
                self.notes = self._plain("\n\n".join(
                    ".".join(map(str, v)) + "\n" + re.split(r"^## ", text[end:], maxsplit=1, flags=re.M)[0].strip()
                    for v, end in found if v > self._parts(VERSION)))
            except urllib.error.HTTPError as e:
                self.error = f"GitHub answered {e.code}"
            except (OSError, http.client.HTTPException):   # no network, no answer in time, a broken one
                self.error = "Couldn't reach GitHub"
            except Refused as e:
                self.error = e.say
            except ValueError:
                self.error = "GitHub's answer made no sense"
            self.checked_at = time.time()
            return self.status()

    @staticmethod
    def _plain(text):
        text = re.sub(r"\*\*|`", "", text)
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
        return re.sub(r"\n {2,}", " ", text)[:4000]

    def start(self, enabled):
        def loop():
            time.sleep(60)
            while True:
                if enabled() and time.time() - (self.checked_at or 0) > 23 * 3600:
                    self.check()
                time.sleep(3600)
        threading.Thread(target=loop, name="updates", daemon=True).start()


updates = Updates()


# ---------------------------------------------------------------------------
# Web server
# ---------------------------------------------------------------------------

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024
try:
    bell = Doorbell()
except PermissionError as e:
    who = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "this user"
    sys.exit(f"Doorbell can't write to its data folder ({DATA_DIR}): {e.strerror}. It runs as {who}.\n"
             f"Give the folder to that user on the server:   chown -R {who} <the folder you mapped to {DATA_DIR}>")

# speakers, webhooks and the home-screen icon fetch must work without the UI password
OPEN_PATHS = ("/doorbell", "/sounds/", "/health", "/icons/", "/apple-touch-icon", "/manifest.webmanifest", "/favicon")
LOCAL_NAMES = (".local", ".lan", ".home", ".internal", ".home.arpa", ".localdomain", ".ts.net")   # nobody else can point these here
TRUST_PROXY = int(_env_num("TRUST_PROXY", 0, 0, 10))   # how many reverse proxies stand in front, whatever their address


class RateLimit:
    """At most `limit` hits per client in any `seconds`."""

    def __init__(self, limit, seconds):
        self.limit, self.seconds = limit, seconds
        self._hits = {}
        self._lock = threading.Lock()

    def _recent(self, client, now):
        hits = self._hits.get(client)
        while hits and now - hits[0] >= self.seconds:
            hits.popleft()
        return hits or deque()

    def full(self, client):
        with self._lock:
            return len(self._recent(client, time.monotonic())) >= self.limit

    def hit(self, client):
        """Counts one; False if that is more than allowed."""
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > 1000:   # forget clients that have gone quiet
                self._hits = {c: h for c, h in self._hits.items() if now - h[-1] < self.seconds}
            hits = self._recent(client, now)
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            self._hits[client] = hits
            return True


wrong_passwords = RateLimit(10, 300)
wrong_tokens = RateLimit(10, 60)
webhook_calls = RateLimit(120, 60)
api_writes = RateLimit(300, 60)
api_reads = RateLimit(600, 60)
costly_calls = RateLimit(30, 60)   # what makes the server do a lot
COSTLY_PATHS = ("/api/setup", "/api/reset", "/api/backup", "/api/update/check")


def _reason(error):
    return error.say if isinstance(error, Refused) else "The app can't use that"


def _bad(msg, code=400):
    return jsonify(error=msg), code


def _too_many(limit):
    wait = "a minute" if limit.seconds <= 60 else f"{limit.seconds // 60} minutes"
    resp = jsonify(error=f"{'Too many wrong passwords' if limit is wrong_passwords else 'Too many requests'}. Wait {wait} and try again")
    resp.status_code = 429
    resp.headers["Retry-After"] = str(limit.seconds)
    return resp


def _host_allowed():
    """Without a password, a website could point its own name at this server and use the UI through a visitor's browser
    (DNS rebinding). Addresses and local names can't be faked that way; other names need ALLOWED_HOSTS or a password."""
    try:
        name = (urlsplit(f"//{request.host}").hostname or "").casefold().rstrip(".")
    except ValueError:
        return False
    return (_is_ip(name) or "." not in name or name.endswith(LOCAL_NAMES) or name in ALLOWED_HOSTS or "*" in ALLOWED_HOSTS
            or bool(UI_PASSWORD and not ALLOWED_HOSTS))


def _from_another_site():
    """A browser says which page a request comes from; scripts and webhooks say nothing and are fine."""
    site = request.headers.get("Sec-Fetch-Site")
    if site:
        return site not in ("same-origin", "none")
    origin = request.headers.get("Origin")
    if not origin:
        return False
    page = origin.partition("://")[2].casefold()
    return page != request.host.casefold() and page.partition(":")[0] not in ALLOWED_HOSTS   # a proxy may pass on another Host


def _password_ok():
    auth = request.authorization
    if not (auth and auth.password):
        return False
    name_ok = UI_USERNAME is None or _same_secret(auth.username or "", UI_USERNAME)
    return _same_secret(auth.password, UI_PASSWORD) and name_ok


@app.before_request
def _guard():
    if request.path.startswith(OPEN_PATHS):
        return None
    if not _host_allowed():
        log.warning("Refused a request for %r: add it to ALLOWED_HOSTS if it is yours", request.host[:80])
        return _bad("This address isn't allowed. Add it to ALLOWED_HOSTS, or set APP_PASSWORD", 403)
    if UI_PASSWORD:
        if wrong_passwords.full(request.remote_addr):
            return _too_many(wrong_passwords)
        if not _password_ok():
            if request.authorization:   # no password at all is just a browser that hasn't asked yet
                wrong_passwords.hit(request.remote_addr)
                if wrong_passwords.full(request.remote_addr):
                    log.warning("Too many wrong passwords from %s: locked out for %d minutes", request.remote_addr, wrong_passwords.seconds // 60)
            return Response("Password required", 401, {"WWW-Authenticate": 'Basic realm="Doorbell", charset="UTF-8"'})
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if _from_another_site():
            return _bad("Refused: sent by another website", 403)
        if not api_writes.hit(request.remote_addr):
            return _too_many(api_writes)
    elif request.path.startswith("/api/") and not api_reads.hit(request.remote_addr):
        return _too_many(api_reads)
    if request.path in COSTLY_PATHS and not costly_calls.hit(request.remote_addr):
        return _too_many(costly_calls)
    return None


@app.after_request
def _security_headers(resp):
    if request.path.startswith("/sounds/") or request.path == "/doorbell.mp3":
        return resp   # for speakers: exactly as they have always had it
    resp.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "same-origin"
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if FRAME_ANCESTORS in ("'self'", "'none'"):   # the older header can't name other sites
        resp.headers["X-Frame-Options"] = "SAMEORIGIN" if FRAME_ANCESTORS == "'self'" else "DENY"
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


def _json_body(max_mb=1):
    with contextlib.suppress(AttributeError):   # before Flask 3.1 there is only the app's own limit
        request.max_content_length = max_mb * 1024 * 1024
    try:
        data = request.get_json(force=True)
    except RecursionError:   # thousands of brackets inside each other
        raise BadRequest("That isn't something the app can read") from None
    if data is not None and not isinstance(data, dict):
        raise BadRequest("Expected a JSON object")
    return data or {}


@app.errorhandler(413)
def _too_big(_e):
    return _bad(f"File is too big (max {(request.max_content_length or 0) // (1024 * 1024)} MB)", 413)


@app.errorhandler(HTTPException)
def _http_error(e):
    """The UI shows `error`; what exactly went wrong inside is only in the log."""
    return _bad(e.description, e.code) if request.path.startswith("/api/") else e


# -- webhook + audio --------------------------------------------------------

@app.route("/doorbell", methods=["GET", "POST"])
def webhook():
    if not webhook_calls.hit(request.remote_addr):
        return _too_many(webhook_calls)
    token = bell.store.data["token"]
    if token:
        if wrong_tokens.full(request.remote_addr):
            return _too_many(wrong_tokens)
        supplied = request.args.get("token") or request.headers.get("X-Doorbell-Token") or ""
        if not _same_secret(supplied, token):
            wrong_tokens.hit(request.remote_addr)
            abort(401)
    event = bell.ring(f"Webhook from {request.remote_addr}", sound=request.args.get("sound"))
    if event is None:
        return "OK (duplicate ignored)", 200
    return {"paused": "OK (doorbell is paused)", "silenced": "OK (quiet hours)"}.get(event["status"], "OK"), 200


def _send_sound(name):
    data = bell.sounds.get(name)
    if data is None:
        abort(404)
    resp = send_file(io.BytesIO(data), mimetype=bell.sounds.content_type(name), conditional=True, max_age=0)
    resp.headers["Accept-Ranges"] = "bytes"
    return resp


@app.route("/sounds/<path:name>")
def serve_sound(name):
    return _send_sound(name)


@app.route("/doorbell.mp3")
def legacy_sound():
    return _send_sound(bell.store.data["sound"])


@app.route("/health")
def health():
    speakers = [s.info() for s in bell.speakers.values()]
    online = sum(1 for s in speakers if s["online"])
    if UI_PASSWORD and not _password_ok():   # open to all for monitoring, so without names and addresses
        speakers = [{**s, "name": f"Speaker {n}", "target": None} for n, s in enumerate(speakers, 1)]
    return jsonify({
        "version": VERSION,
        "status": "ok" if online == len(speakers) else ("degraded" if online else "down"),
        "online": f"{online}/{len(speakers)}",
        "paused": bool(bell.paused()),
        "quiet_hours": bell.in_quiet_hours(),
        "speakers": [{k: s[k] for k in ("name", "target", "enabled", "online", "busy")} for s in speakers],
    }), (200 if online or not speakers else 503)


# -- UI ---------------------------------------------------------------------

_page_policy = (None, "")


class PageScripts(HTMLParser):
    """Collects what is inside each <script> of a page."""
    def __init__(self):
        super().__init__()
        self.code, self._inside = [], False

    def handle_starttag(self, tag, attrs):
        self._inside = tag == "script"
        if self._inside:
            self.code.append("")

    def handle_data(self, data):
        if self._inside:
            self.code[-1] += data

    def handle_endtag(self, tag):
        self._inside = False


def _content_policy():
    """Only the page's own scripts may run: each <script> and on…="…" in index.html is allowed by its hash."""
    global _page_policy
    path = os.path.join(STATIC_DIR, "index.html")
    mtime = os.path.getmtime(path)
    if _page_policy[0] != mtime:
        with open(path, encoding="utf-8") as f:   # reads \r\n as \n, as browsers do before hashing
            page = f.read()
        reader = PageScripts()
        reader.feed(page)
        reader.close()
        code = reader.code   # and every on…="…", also of the buttons that the scripts make
        code += [html.unescape(h) for h in re.findall(r'\son[a-z]+="([^"]*)"', page)]
        hashes = sorted({"'sha256-" + base64.b64encode(hashlib.sha256(c.encode()).digest()).decode() + "'" for c in code})
        _page_policy = (mtime, "; ".join([
            "default-src 'none'",
            f"script-src 'unsafe-hashes' {' '.join(hashes)}",
            "style-src 'unsafe-inline'",   # sizes and colours are set in style attributes
            "img-src 'self' data:",        # data: is the glass effect's pictures of the page
            "media-src 'self'", "connect-src 'self'", "manifest-src 'self'",
            "base-uri 'none'", "form-action 'none'", f"frame-ancestors {FRAME_ANCESTORS}",
        ]))
    return _page_policy[1]


@app.route("/")
@app.route("/setup")
def index():
    """One page at two addresses: which one is right depends on whether the app has been set up."""
    wanted = "/setup" if bell.setup_needed else "/"
    if request.path != wanted:
        resp = redirect(wanted, 302)
        resp.headers["Cache-Control"] = "no-store"
        return resp
    resp = send_from_directory(STATIC_DIR, "index.html")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Content-Security-Policy"] = _content_policy()
    return resp


# Built-in copy of the home-screen icon, so it still works if the static/icons folder
# didn't get copied across with an update.
_ICON_PNG = base64.b64decode(
    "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"
)
_ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#3fdc6c"/>
      <stop offset="1" stop-color="#1fb34f"/>
    </linearGradient>
  </defs>
  <!-- Full-bleed square: iOS and Android round the corners themselves -->
  <rect width="1024" height="1024" fill="url(#bg)"/>
  <!-- Bell -->
  <g fill="#ffffff" transform="translate(0 -36)">
    <circle cx="512" cy="262" r="34"/>
    <path d="M512 282c-118 0-198 88-198 204v104c0 44-18 80-50 108l-14 12c-20 18-8 50 19 50h486c27 0 39-32 19-50l-14-12c-32-28-50-64-50-108V486c0-116-80-204-198-204z"/>
    <path d="M430 790a82 82 0 0 0 164 0z"/>
  </g>
</svg>"""


@app.route("/icons/<path:name>")
def icons(name):
    folder = os.path.join(STATIC_DIR, "icons")
    if os.path.isdir(folder) and os.path.basename(name) in os.listdir(folder):
        resp = send_from_directory(folder, os.path.basename(name))
    elif name.endswith(".svg"):
        resp = Response(_ICON_SVG, mimetype="image/svg+xml")
    elif name.endswith(".png"):
        resp = Response(_ICON_PNG, mimetype="image/png")
    else:
        abort(404)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.route("/apple-touch-icon.png")
@app.route("/apple-touch-icon-precomposed.png")
def apple_touch_icon():   # iOS also asks for these at the site root
    return icons("apple-touch-icon.png")


@app.route("/favicon.ico")
def favicon():
    return icons("favicon-32.png")


@app.route("/manifest.webmanifest")
def manifest():
    data = {
        "name": "Doorbell", "short_name": "Doorbell", "start_url": "/", "scope": "/",
        "display": "standalone", "background_color": "#000000", "theme_color": "#000000",
        "icons": [
            {"src": "/icons/icon-192.png?v=3", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/icons/icon-512.png?v=3", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/icons/icon.svg?v=3", "sizes": "any", "type": "image/svg+xml"},
        ],
    }
    return Response(json.dumps(data), mimetype="application/manifest+json")


@app.route("/world-map.json")
def world_map():
    resp = send_from_directory(STATIC_DIR, "world-map.json")
    resp.headers["Cache-Control"] = "private, max-age=604800"
    return resp


@app.route("/api/state")
def api_state():
    return jsonify(bell.state())


@app.route("/api/settings", methods=["PUT"])
def api_settings():
    body = _json_body()
    demo = body.pop("demo", None)
    try:
        clean = validate_settings(body, bell.sounds)
    except ValueError as e:
        return _bad(_reason(e))
    if demo is not None:
        bell.set_demo(bool(demo))
    if not clean:
        return jsonify(bell.state())

    def apply(d):
        for k, v in clean.items():
            if k == "quiet":
                d["quiet"].update(v)
            else:
                d[k] = v
    bell.store.update(apply)
    if "timezone" in clean:
        use_zone(clean["timezone"])
    log.info("Settings changed: %s", ", ".join(clean))
    return jsonify(bell.state())


@app.route("/api/setup", methods=["POST"])
def api_setup():
    if not bell.setup_needed:
        return _bad("The app is already set up", 409)
    try:
        bell.finish_setup(_json_body())
    except ValueError as e:
        return _bad(_reason(e))
    return jsonify(ok=True)


@app.route("/api/reset", methods=["POST"])
def api_reset():
    """{"what": "setup"}: the setup page again, with everything kept. {"what": "everything", "confirm": "ERASE"}: as if newly installed."""
    body = _json_body()
    if body.get("what") == "setup":
        bell.setup_again()
    elif body.get("what") != "everything":
        return _bad("Pick what to reset")
    elif body.get("confirm") != "ERASE":
        return _bad("Type ERASE to confirm")
    else:
        bell.erase()
    return jsonify(ok=True)


@app.route("/api/update")
def api_update():
    return jsonify(updates.status())


@app.route("/api/update/check", methods=["POST"])
def api_update_check():
    return jsonify(updates.check())


BACKUP_FORMAT, BACKUP_VERSION = "doorbell-backup", 1
SECRET_NAME = re.compile(r"pass(word|wd)?|token|secret|api_?key|credential|auth|cookie|e-?mail|target|host", re.I)


def _no_secrets(value):
    """A second pair of eyes: a field that sounds like a secret or an address stops the export."""
    if isinstance(value, list):
        for v in value:
            _no_secrets(v)
    elif isinstance(value, dict):
        for k, v in value.items():
            if SECRET_NAME.search(k):
                raise Refused(f"{k} doesn't belong in a backup")
            _no_secrets(v)
    return value


def _check_backup(b):
    """Every value of a backup is looked at before anything is stored; only what is known gets through."""
    def bad(why):
        raise Refused(f"This backup can't be used: {why}")

    if b.get("format") != BACKUP_FORMAT:
        bad("it wasn't made by this app")
    if type(b.get("version")) is not int or not 1 <= b["version"] <= BACKUP_VERSION:
        bad("it was made by a newer version of the app. Update first")
    data = b.get("data")
    if not isinstance(data, dict):
        bad("it is empty")
    speakers, sounds, seen = [], [], set()
    lists = {k: data.get(k, []) for k in ("speakers", "sounds")}
    if any(not isinstance(v, list) or len(v) > 200 or not all(isinstance(x, dict) for x in v) for v in lists.values()):
        bad("a list is damaged")
    for f in lists["sounds"]:
        name = f.get("name")
        if not isinstance(name, str) or Sounds.clean_name(name) != name:
            bad("the name of a chime is damaged")
        try:
            sound = base64.b64decode(f.get("data"), validate=True)
        except (TypeError, binascii.Error, ValueError):
            bad("a chime is damaged")
        if not 256 <= len(sound) <= MAX_UPLOAD_MB * 1024 * 1024:
            bad("a chime is empty or too big")
        sounds.append((name, sound))
    for sp in lists["speakers"]:
        if not isinstance(sp.get("name"), str):
            bad("the name of a speaker is missing")
        name, volume, chime = clean_target(sp["name"]), sp.get("volume"), sp.get("chime")
        if name.casefold() not in seen:
            seen.add(name.casefold())
            speakers.append({"name": name, "enabled": sp.get("enabled") is not False, "chime": chime if isinstance(chime, str) else None,
                             "volume": None if volume is None else _num(volume, 0, 1, "Volume")})
    settings = data.get("settings", {})
    if not isinstance(settings, dict) or not isinstance(settings.get("quiet", {}), dict):
        bad("the settings are damaged")
    known = (*NUMBER_SETTINGS, "other_apps", "quiet")
    settings = {k: v for k, v in settings.items() if k in known or (k == "sound" and v in [n for n, _ in sounds])}
    everything = type("All", (), {"exists": staticmethod(lambda name: True)})   # its chimes aren't in the library yet
    return {"speakers": speakers, "sounds": sounds, "timezone": valid_zone(data.get("timezone", "")),
            "settings": validate_settings(settings, everything)}


@app.route("/api/backup", methods=["GET", "POST"])
def api_backup():
    if request.method == "GET":
        body = {"format": BACKUP_FORMAT, "version": BACKUP_VERSION, "created": datetime.now().isoformat(timespec="seconds"),
                "data": _no_secrets(bell.backup())}
        return Response(json.dumps(body, indent=1), mimetype="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{BACKUP_FORMAT}-{body["created"][:10]}.json"'})
    try:
        return jsonify(bell.restore(_check_backup(_json_body(MAX_BACKUP_MB))))
    except ValueError as e:
        return _bad(_reason(e))


@app.route("/api/pause", methods=["POST"])
def api_pause():
    try:
        bell.set_pause(_json_body().get("minutes"))
    except ValueError as e:
        return _bad(_reason(e))
    return jsonify(bell.state())


@app.route("/api/test", methods=["POST"])
def api_test():
    body = _json_body()
    sid = body.get("speaker")
    if sid and (not isinstance(sid, str) or sid not in bell.speakers):
        return _bad("Unknown speaker", 404)
    event = bell.ring("Test from the web UI", test=True, speaker_id=sid, sound=body.get("sound"))
    return jsonify(event=event)


@app.route("/api/speakers", methods=["POST"])
def api_add_speaker():
    try:
        spk = bell.add_speaker(_json_body().get("target"))
    except ValueError as e:
        return _bad(_reason(e))
    return jsonify(id=spk.id, state=bell.state())


@app.route("/api/speakers/<sid>", methods=["PATCH", "DELETE"])
def api_speaker(sid):
    try:
        if request.method == "DELETE":
            bell.remove_speaker(sid)
        else:
            bell.update_speaker(sid, _json_body())
    except KeyError:
        return _bad("Unknown speaker", 404)
    except ValueError as e:
        return _bad(_reason(e))
    return jsonify(bell.state())


@app.route("/api/sounds", methods=["POST"])
def api_upload():
    files = request.files.getlist("file")
    if not files:
        return _bad("No file uploaded")
    try:
        names = [bell.sounds.save(f) for f in files]
    except ValueError as e:
        return _bad(_reason(e))
    if not bell.sounds.exists(bell.store.data["sound"]):
        bell.store.set("sound", names[0])
    return jsonify(names=names, state=bell.state())


@app.route("/api/sounds/<path:name>", methods=["DELETE"])
def api_delete_sound(name):
    if name == bell.store.data["sound"]:
        return _bad("That's the current chime. Pick another one first.")
    try:
        bell.sounds.delete(name)
    except ValueError as e:
        return _bad(_reason(e), 404)

    def clear(d):
        for s in d["speakers"]:
            if s.get("sound") == name:
                s["sound"] = None
    bell.store.update(clear)
    return jsonify(bell.state())


@app.route("/api/logs")
def api_logs():
    return jsonify(lines=memlog.since(request.args.get("after", 0, type=int)))


def listen_ports():
    """The port the app gives out, and the others it may be asked for at. On a network of its own (Unraid's br0) or the server's, a
    port mapping does nothing; Unraid then says in TCP_PORT_<port in the container> which one was filled in, so that works as well."""
    ports = [PORT] if _env("PORT", "") else [PORT, DEFAULT_PORT]
    for inside in {PORT, DEFAULT_PORT, OLD_PORT}:
        with contextlib.suppress(ValueError):
            ports.append(int(_env(f"TCP_PORT_{inside}", "0")))
    free = []
    for port in dict.fromkeys(ports):
        if 0 < port < 65536:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.bind(("0.0.0.0", port))
                free.append(port)
            except OSError as e:
                log.warning("Port %d can't be used (%s)", port, e.strerror)
    return free


def main():
    ports = listen_ports()
    if not ports:
        sys.exit("No port could be opened. Set another one in PORT")
    log.info("Doorbell %s on port %s, control panel at %s/", VERSION, " and ".join(map(str, ports)), bell.base_url)
    if bell.setup_needed:
        log.info("Open that address to set the app up")
    elif not bell.store.data["token"]:
        log.info("No webhook token set: anyone on your network can ring /doorbell")
    if not UI_PASSWORD:
        log.info("No APP_PASSWORD set: anyone on your network can open the control panel")
    bell.start()
    updates.start(lambda: bell.store.data["update_check"] and not bell.setup_needed)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        try:
            from waitress import serve
            # a body is read in full before Flask sees it: leave room for a backup, not for gigabytes
            options = {"max_request_body_size": (MAX_BACKUP_MB + 4) * 1024 * 1024}
            if TRUSTED_PROXY or TRUST_PROXY:
                # without the proxy's address anyone could send these headers, so then the Host check doesn't rely on them
                headers = {"x-forwarded-for", "x-forwarded-proto"} | ({"x-forwarded-host"} if TRUSTED_PROXY else set())
                options.update(trusted_proxy=TRUSTED_PROXY or "*", trusted_proxy_count=TRUST_PROXY or 1,
                               clear_untrusted_proxy_headers=True, trusted_proxy_headers=headers)
            serve(app, listen=" ".join(f"0.0.0.0:{p}" for p in ports), threads=12, ident=None, **options)
        except ImportError:
            log.warning("waitress not installed, using Flask's built-in server")
            app.run(host="0.0.0.0", port=ports[0], threaded=True)
    finally:
        bell.stop()


if __name__ == "__main__":
    main()
