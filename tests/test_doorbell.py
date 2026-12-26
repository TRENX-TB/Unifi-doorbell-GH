import io, json, os, sys, time
os.environ["SPEAKERS"] = "192.0.2.43,192.0.2.67,Kitchen speaker=0.5"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim
from sim import device, CASTS, DMR
main = sim.boot([device("192.0.2.43", "Hallway"), device("192.0.2.67", "Living Room", volume=0.25, app_id=DMR),
                 device("192.0.2.99", "Kitchen speaker", volume=0.6), device("192.0.2.50", "Office")])
main.START_TIMEOUT_SECONDS = 1.0
bell, c = main.bell, main.app.test_client()
results = []

def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  -> {detail}"))

def state(): return c.get("/api/state").get_json()
def sid(target): return next(s["id"] for s in state()["speakers"] if s["target"] == target)
def settle(t=6):
    end = time.time() + t
    time.sleep(0.2)
    while any(s.busy for s in bell.speakers.values()) and time.time() < end: time.sleep(0.05)
    time.sleep(0.4)
def upload(name, size=4000):
    return c.post("/api/sounds", data={"file": (io.BytesIO(b"ID3" + os.urandom(size)), name)}, content_type="multipart/form-data")

st = state()
check("seed: 3 speakers from env, kitchen by name with vol 0.5", len(st["speakers"]) == 3 and st["speakers"][2]["volume"] == 0.5, st["speakers"])
check("seed: speakers connected (incl. by name)", all(s["online"] for s in st["speakers"]), st["speakers"])
check("discovered: Office listed as not configured", any(d["name"] == "Office" and not d["configured"] for d in st["discovered"]), st["discovered"])

r = c.post("/api/test", json={}).get_json()
check("no sound: test reports nosound", r["event"]["status"] == "nosound", r)

r = upload("Ding Dong!.mp3")
check("upload: sanitised name and auto-selected", r.status_code == 200 and state()["settings"]["sound"] == "Ding_Dong.mp3", r.get_json())
check("upload: rejects non-audio", upload("evil.exe").status_code == 400)
upload("knock.mp3")
r = c.get("/sounds/Ding_Dong.mp3")
check("serve: library sound as audio/mpeg", r.status_code == 200 and r.mimetype == "audio/mpeg")
check("serve: legacy /doorbell.mp3 still works", c.get("/doorbell.mp3").status_code == 200)
check("serve: path traversal blocked", c.get("/sounds/..%2Fsettings.json").status_code == 404)

# test all
r = c.post("/api/test", json={}).get_json(); settle()
ev = bell.history[0]
check("test all: every speaker ok", all(v["status"] == "ok" for v in ev["results"].values()) and len(ev["results"]) == 3, ev["results"])
h = CASTS["192.0.2.43"]
check("test all: hallway 0.8 then restored to 0.3", ("vol", 0.8) in h.log and h.status.volume_level == 0.3, h.log)
k = CASTS["192.0.2.99"]
check("per-speaker volume 0.5 used for kitchen", ("vol", 0.5) in k.log and k.status.volume_level == 0.6, k.log)

# disable
hall = sid("192.0.2.43")
c.patch(f"/api/speakers/{hall}", json={"enabled": False})
h.log.clear()
c.get("/doorbell"); settle()
ev = bell.history[0]
check("disabled speaker skipped on real ring", ev["results"][hall]["status"] == "skip" and not h.log, ev["results"])
c.post("/api/test", json={"speaker": hall}); settle()
check("single test plays even when disabled", ("vol", 0.8) in h.log, h.log)
c.patch(f"/api/speakers/{hall}", json={"enabled": True})

# per speaker sound + per ring sound
c.patch(f"/api/speakers/{hall}", json={"sound": "knock.mp3"})
h.media_controller.calls.clear()
bell._last_ring = 0; c.get("/doorbell"); settle()
check("per-speaker chime override", "knock.mp3" in h.media_controller.calls[-1][1] if h.media_controller.calls and isinstance(h.media_controller.calls[-1], tuple) else False, h.media_controller.calls)
lr = CASTS["192.0.2.67"]; lr.media_controller.calls.clear()
bell._last_ring = 0; c.get("/doorbell?sound=knock.mp3"); settle()
check("?sound= on webhook", any("knock.mp3" in x[1] for x in lr.media_controller.calls if isinstance(x, tuple)), lr.media_controller.calls)

# pause
c.post("/api/pause", json={"minutes": 30})
bell._last_ring = 0; c.get("/doorbell")
check("paused: ring recorded as paused, nothing played", bell.history[0]["status"] == "paused" and state()["paused"])
c.post("/api/pause", json={"minutes": 0})
check("resume", not state()["paused"])

# quiet hours
c.put("/api/settings", json={"quiet": {"enabled": True, "start": "00:00", "end": "23:59", "mode": "silent"}})
bell._last_ring = 0; c.get("/doorbell")
check("quiet silent: silenced", bell.history[0]["status"] == "silenced")
c.put("/api/settings", json={"quiet": {"mode": "lower", "volume": 0.3}})
h.log.clear(); bell._last_ring = 0; c.get("/doorbell"); settle()
check("quiet lower: volume 0.3", ("vol", 0.3) in h.log, h.log)
c.put("/api/settings", json={"quiet": {"enabled": False}})

# validation
check("settings validation rejects bad volume", c.put("/api/settings", json={"chime_volume": 3}).status_code == 400)
check("settings validation rejects bad time", c.put("/api/settings", json={"quiet": {"start": "25:00"}}).status_code == 400)
check("settings validation rejects unknown key", c.put("/api/settings", json={"evil": 1}).status_code == 400)

# token
c.put("/api/settings", json={"token": "abc123"})
bell._last_ring = 0
check("token required on webhook", c.get("/doorbell").status_code == 401 and c.get("/doorbell?token=abc123").status_code == 200)
check("webhook URL in state includes token", state()["webhook"].endswith("?token=abc123"))
c.put("/api/settings", json={"token": ""})

# add / remove speakers
r = c.post("/api/speakers", json={"target": "Office"})
office = r.get_json()["id"]; time.sleep(0.1)
check("add discovered speaker by name: connects immediately", next(s for s in state()["speakers"] if s["id"] == office)["online"])
check("add duplicate rejected", c.post("/api/speakers", json={"target": "office"}).status_code == 400)
c.delete(f"/api/speakers/{office}")
check("remove speaker", all(s["id"] != office for s in state()["speakers"]))
r = c.post("/api/speakers", json={"target": "192.0.2.77"})
check("add unknown IP: added, polled as known host", "192.0.2.77" in bell.browser.host_browser.hosts and not next(s for s in state()["speakers"] if s["target"] == "192.0.2.77")["online"])
c.delete(f"/api/speakers/{r.get_json()['id']}")

# media resume still works
s = lr.media_controller.status
s.content_id = "http://nas/song.mp3"; s.content_type = "audio/mpeg"; s.stream_type = "BUFFERED"; s.player_state = "PLAYING"; s.current_time = 60; s.media_metadata = {"title": "Song"}
lr.app_id = DMR
bell._last_ring = 0; c.get("/doorbell"); settle()
ev = bell.history[0]
check("media resumed and reported", "Resumed Song" in ev["results"][sid("192.0.2.67")]["detail"] and lr.media_controller.status.content_id == "http://nas/song.mp3", ev["results"])

# sounds delete rules
check("cannot delete active sound", c.delete("/api/sounds/Ding_Dong.mp3").status_code == 400)
r = c.delete("/api/sounds/knock.mp3")
check("delete other sound clears speaker override", r.status_code == 200 and all(x["sound"] is None for x in r.get_json()["speakers"]), r.get_json())

# persistence
saved = json.load(open(main.SETTINGS_FILE))
check("settings persisted to disk", saved["sound"] == "Ding_Dong.mp3" and len(saved["speakers"]) == 3)
store2 = main.Store(main.SETTINGS_FILE)
check("settings reload", store2.data["speakers"][2]["target"] == "Kitchen speaker")

check("logs endpoint", len(c.get("/api/logs").get_json()["lines"]) > 5)
check("health", c.get("/health").get_json()["online"] == "3/3")
check("index served", c.get("/").status_code == 200)
check("health reports the running version", c.get("/health").get_json().get("version") == main.VERSION, c.get("/health").get_json())
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
