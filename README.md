<p align="center"><img src="docs/icon.png" width="104" alt=""></p>

<h1 align="center">Doorbell for UniFi and Google Speakers</h1>

<p align="center">
  <b>Hear your UniFi doorbell on your Google Home and Nest speakers.</b><br>
  Self-hosted in one small Docker container. Made for iPhone and iPad.
</p>

<p align="center">
  <a href="https://github.com/TRENX-TB/Unifi-doorbell-GH/actions/workflows/ci.yml"><img src="https://github.com/TRENX-TB/Unifi-doorbell-GH/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/TRENX-TB/Unifi-doorbell-GH/actions/workflows/codeql.yml"><img src="https://github.com/TRENX-TB/Unifi-doorbell-GH/actions/workflows/codeql.yml/badge.svg" alt="CodeQL"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-blue.svg" alt="Licence: MIT"></a>
</p>

<p align="center">
  <a href="#screenshots">Screenshots</a> · <a href="#quick-start">Quick start</a> · <a href="#settings">Settings</a> ·
  <a href="#security">Security</a> · <a href="#updating">Updating</a> · <a href="#if-something-doesnt-work">Help</a>
</p>

<p align="center"><img src="docs/hero.webp" width="100%" alt="Doorbell on an iPad and on an iPhone: ready, with the speakers and the last rings"></p>

Somebody presses the doorbell, and every Google speaker in the house plays a chime. So you hear the door in every room, with the
speakers you already have and without buying extra chimes. There is nothing to install on your UniFi console or on the speakers. It opens
like an app from your Home Screen, where you choose the speakers, the chime, the volume and the quiet hours.

**Works with:** UniFi doorbells in UniFi Protect · Google Home, Nest and other Google Cast speakers · Home Assistant, smart buttons and
scripts, or anything else that can call a web address · Docker, Docker Compose and Unraid

> An independent hobby project. It isn't made, approved or supported by Google or Ubiquiti, and their names belong to them. It isn't
> connected with Apple either: the Liquid Glass look is recreated here in CSS and JavaScript.

## What it does

- **Made for UniFi doorbells:** one alarm in UniFi Protect connects it, see [Connecting your UniFi doorbell](#connecting-your-unifi-doorbell).
- **Rings every speaker at once**, then puts the volume back and carries on with the music. Apps such as Spotify can't be restarted from
  outside: they stay paused until you press play, or you can have the chime skip speakers that are using one.
- **Everything in one place:** speakers, volumes, tests and an activity log.
- **Your own chimes:** upload sounds, and give a speaker its own chime and volume.
- **Quiet hours and pause**, for 30 minutes, 8 hours or until you turn it back on.
- **Tells you what is going on:** every speaker is online, connecting or offline.
- **No cloud and no account:** everything stays on your network. Once a day the app asks GitHub whether there is a new version; you can turn
  that off.
- **A setup page** on the first start finds your speakers and shows how to connect the doorbell.
- **Made for iPhone and iPad:** a floating tab bar at the bottom on a phone; tabs along the top and two columns on an iPad or computer. Add it
  to your Home Screen and it opens like an app.
- **Liquid Glass:** see-through bars, buttons and menus in the style of iOS 27, in Light, Dark and Colourful, with ten accent colours. Under
  **Appearance** you choose how clear the glass is, simpler glass for older devices, coloured or monochrome icons, and the size.
- **Backup and reset:** save your speakers, chimes and settings to a file, or start again.
- **Tells you about new versions** (and can be told not to). It never updates itself.
- **Demo Mode** with pretend speakers, to look around first.

## Screenshots

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/iphone-small.webp">
    <img src="docs/iphone.webp" width="100%" alt="Four iPhones: the speakers, the chimes, the last rings, and the settings">
  </picture><br>
  <sub>On an iPhone: Speakers, Chimes, Activity and Settings</sub>
</p>

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/ipad-small.webp">
    <img src="docs/ipad.webp" width="100%" alt="Two iPads: the last rings in the dark theme and the settings in the light theme">
  </picture><br>
  <sub>On an iPad: Activity and Settings</sub>
</p>

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/details-small.webp">
    <img src="docs/details.webp" width="100%" alt="Four iPhones: a speaker's own page; quiet hours; the webhook for the doorbell; the accent colours and the glass">
  </picture><br>
  <sub>Up close: a speaker's own page, quiet hours, the doorbell's address, and the look of the glass</sub>
</p>

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/themes-small.webp">
    <img src="docs/themes.webp" width="100%" alt="The app in four looks: light with a green, dark with a green, light with an indigo and dark with an orange accent colour">
  </picture><br>
  <sub>Light and Dark, each with any of the ten accent colours</sub>
</p>

<p align="center"><sub>All pictures show made-up data.</sub></p>

## What you need

- [Docker](https://docs.docker.com/engine/install/) with Compose 2.24 or newer, on a Linux server in the same network as the speakers
- A UniFi doorbell in UniFi Protect, or anything else that can call a web address
- At least one Google Cast speaker

A simple chime is included. You can upload your own: mp3, m4a, aac, wav, ogg, oga, opus or flac, up to 15 MB.

No speaker at hand? Demo Mode needs nothing.

## Quick start

### Docker Compose

```bash
git clone https://github.com/TRENX-TB/Unifi-doorbell-GH.git
cd Unifi-doorbell-GH
cp .env.example .env        # optional: a password goes in here
docker compose up -d --build
```

Open `http://YOUR-SERVER:24727`.

### Docker without Compose

```bash
cp .env.example .env        # optional settings go in here
docker build -t doorbell:local .
docker run -d --name doorbell --restart unless-stopped \
  --network host --env-file .env \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true \
  -v doorbell-data:/app/data \
  doorbell:local
```

### Unraid

In Unraid's terminal, once:

```bash
curl -fsSL -o /boot/config/plugins/dockerMan/templates-user/my-doorbell.xml \
  https://raw.githubusercontent.com/TRENX-TB/Unifi-doorbell-GH/main/unraid/doorbell.xml
```

Then **Docker → Add Container → Template → doorbell**, check the port and the appdata folder, and **Apply**. Unraid downloads the
ready-made image, `ghcr.io/trenx-tb/doorbell:latest`. Nothing has to be built.

**On br0 (a custom network)** the container has an IP address of its own, and Unraid ignores the port mapping. Give it a **Fixed IP
address** that nothing else uses, outside your router's DHCP range, and open `http://THAT-IP:24727`, not your server's address. The
container's log shows the address.

### Without host networking

Docker Desktop on macOS and Windows, or a server where you don't want host networking, needs a published port. Create
`compose.override.yaml`:

```yaml
services:
  doorbell:
    network_mode: !reset null
    ports: ["24727:24727"]
```

Speakers can't be found by themselves this way. Add them by IP address in the setup, and check that **This Server's Address** is your
server's own address on the network, because the speakers fetch the chime from there.

### The first start

A setup page shows the speakers it found on your network, or starts the demo. Then you choose the chime and get the address for UniFi Protect.
Quiet hours, the time zone and the theme are optional. Everything can be changed later.

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/setup-small.webp">
    <img src="docs/setup.webp" width="100%" alt="Four steps of the setup on an iPhone: Welcome, Speakers, Your Doorbell, and Theme">
  </picture><br>
  <sub>The setup page: Welcome, your speakers, your doorbell, and the theme</sub>
</p>

### On your iPhone and iPad

Open the app in Safari and choose **Share → Add to Home Screen**. On Android it's **Install app** in the browser's menu.

## Connecting your UniFi doorbell

> UniFi doorbell → UniFi Protect → **this app** → your Google speakers

When somebody presses the doorbell, UniFi Protect calls an address of this app. The app plays your chime on all your speakers at once; then
they go back to their old volume, and your music carries on.

The setup page shows the address; later you find it under **Settings → Webhook**. The token in it is there because without one anyone
on your network can ring. It looks like this:

```
http://<server>:24727/doorbell?token=<your token>
```

Then, in UniFi Protect:

1. Open the **Alarm Manager** and create an alarm.
2. As the trigger, choose the doorbell **ring**, under **Activity**.
3. As the scope, choose your doorbell.
4. As the action, choose **Webhook**, then **Custom Webhook**, and paste the address.
5. Save it and press your doorbell. The ring shows up under **Activity** in Doorbell.

The names can differ a little between versions of UniFi Protect. The standard GET request is fine, and POST works too. To keep the token
out of the address, and so out of proxy logs, add the header `X-Doorbell-Token: <your token>` in the webhook's advanced settings
instead.

**Another doorbell?** Have your doorbell, Home Assistant or script call the same address with GET or POST. With `&sound=` and
the file name of a chime at the end it plays that one, for example for the back door.

## Settings

All optional. With Compose they go in `.env`; with `docker run`, use `-e NAME=value`. [`.env.example`](.env.example) has the same list with
examples.

**Read at every start**

| Variable | Default | What it does |
| --- | --- | --- |
| `TZ` | `Etc/UTC` | Time zone for quiet hours and the log, until you choose one in the app |
| `PORT` | `24727` | Port of the control panel and the webhook, above 1023. Installs from before 3.3 also keep 5000 |
| `APP_PASSWORD`, `APP_USERNAME` | none, `admin` | Ask for a login to open the control panel. Recommended |
| `ALLOWED_HOSTS` | none | Host names the control panel answers to, separated by commas (`*` = any). IP addresses and local names always work |
| `TRUST_PROXY` | `0` | How many reverse proxies stand in front of it |
| `TRUSTED_PROXY` | none | Stricter: the address of your reverse proxy, so that only its `X-Forwarded-*` headers are believed |
| `FRAME_ANCESTORS` | `self` | Who may embed the control panel: `self`, `none` or a list of addresses |
| `DATA_DIR` | `/app/data` in Docker, else `data` next to `main.py` | Folder for settings and sounds. `compose.yaml` sets it |

**Only for the first start**, instead of the setup page. After that the control panel is in charge.

| Variable | Default | What it does |
| --- | --- | --- |
| `SPEAKERS` | none | Speakers by address or name, separated by commas, each with an optional volume: `192.0.2.10,Kitchen speaker=0.5` |
| `HOST_IP` | `auto` | Address the speakers fetch the chime from |
| `DOORBELL_TOKEN` | none | Secret for the webhook. Make one with `openssl rand -hex 16` |
| `CHIME_VOLUME` | `0.8` | Volume of the chime, 0 to 1 |
| `SOUND_FILE` | `doorbell.mp3` | File name of the chime |
| `QUIET_HOURS` | none | For example `22:00-07:00` |
| `QUIET_VOLUME` | `0.4` | Volume during quiet hours |
| `DEBOUNCE_SECONDS` | `3` | Presses this soon after the last one are ignored |
| `OTHER_APPS` | `interrupt` | For a speaker playing from an app such as Spotify: `interrupt` it or `skip` the speaker |
| `RESUME_REWIND_SECONDS` | `2` | How much earlier music starts again after the chime |
| `MAX_CHIME_SECONDS` | `30` | Longest time a chime may play |

## Security

The app is made for a home network. Out of the box **anyone on that network can use it**, as with the button at the door.

- **Ask for a password:** set `APP_PASSWORD`. The browser then asks for it, with the name in `APP_USERNAME` (`admin`). After 10 wrong
  tries an address is locked out for 5 minutes.
- **Protect the webhook:** set a token under **Settings → Webhook**. The webhook, the sounds and `/health` stay open even with a
  password, because doorbells and speakers can't log in.
- **From outside your home**, use a VPN, or a reverse proxy with HTTPS and a login. Don't forward the port to the internet.
- **Behind a reverse proxy**, put the name you open it at in `ALLOWED_HOSTS` and set `TRUST_PROXY=1`. An unknown name is refused,
  because a website could otherwise point its own name at your server. Keep the host IP a local address, since speakers can't always
  reach the proxy.
- **Your webhook token** is kept in `settings.json`, unencrypted. Keep that file, and copies of it, to yourself. **Export Backup** in the
  app leaves the token out.

[SECURITY.md](SECURITY.md) has the details, and how to report a problem.

## Your data

Everything is in the `doorbell-data` volume, or the folder you chose: `settings.json` and your chimes.

**Settings → Export Backup** saves your speakers' names, chimes and settings as a file that you can import on another server. It never
holds the token or any address. Importing only adds what isn't there yet.

To copy all of it, the token included:

```bash
docker run --rm -v unifi-doorbell-gh_doorbell-data:/data:ro -v "$PWD":/backup busybox tar czf /backup/doorbell-data.tar.gz -C /data .
```

The app runs as the user `1000:1000`, not as root (with Unraid's template as `99:100`). A volume needs nothing. **A folder of your own must belong to that user**, and goes on
`/app/data`:

```bash
mkdir -p /path/to/doorbell && chown -R 1000:1000 /path/to/doorbell
docker run ... -v /path/to/doorbell:/app/data ...
```

**Settings → Reset** opens the setup page again with everything kept, or erases everything.

## Updating

**Settings → Software Update** shows whether there is a newer version, and what is new in it. The app can't update itself, on purpose: it
has no rights over Docker.

```bash
git pull
docker compose build --pull
docker compose up -d
```

On Unraid: **Docker → Check for Updates**, then **apply update** next to doorbell. If you built the image yourself before, change
**Repository** to `ghcr.io/trenx-tb/doorbell:latest` once, under the container's **Edit**. Your data stays where it is.

**From a version before 3.3:** your speakers, chimes, token and settings are kept, and there is no setup page. Port 5000 keeps working, so
your doorbell's webhook and bookmarks don't need to change. [CHANGELOG.md](CHANGELOG.md) has all the changes.

**Its dependencies:** Dependabot proposes updates every week for the Python packages, the base image and the GitHub Actions, and CI tests and
scans each one. `requirements.in` names the packages the app needs; `requirements.txt` holds the exact versions with their checksums, and is
made from it. By hand, with Python 3.15:

```bash
pip install pip-tools
pip-compile --upgrade --generate-hashes --strip-extras requirements.in
docker compose up -d --build
```

## If something doesn't work

- **The page doesn't open.** The container's log says which address to open. On br0 that is the container's own address, not your server's.
- **"This address isn't allowed."** You opened the app by a name it doesn't know. Add it to `ALLOWED_HOSTS`, or set a password.
- **"Doorbell can't write to its data folder."** The line below it in the log is the command that puts it right, see [Your data](#your-data).
- **No speakers are found.** They answer by multicast, which only reaches a container on the host's network or with an address of its own in the
  same network. Otherwise add each speaker by its IP address.
- **The speakers are online but stay silent.** They fetch the chime from your server. Check the address under **Settings → Server → Host IP**,
  and that a firewall lets port 24727 in.
- **Nothing happens when somebody rings.** **Activity** lists every ring. If it isn't there, UniFi Protect didn't reach the app: check the address
  and the token in the alarm. A **Quiet Ring** came during quiet hours, a **Missed Ring** while the doorbell was paused.
- **Something else?** Look at **Activity → Live Log**, and [open an issue](https://github.com/TRENX-TB/Unifi-doorbell-GH/issues) with your version
  and what it says. Take out names, addresses and your token first.

## API

Scripts and Home Assistant can use what the page uses. With a password set, send it as HTTP Basic (`curl -u admin:PASSWORD`); the first two
need none.

| Method | Path | |
|---|---|---|
| GET, POST | `/doorbell?token=TOKEN` | ring. `&sound=NAME.wav` plays another chime; the token can also go in the header `X-Doorbell-Token` |
| GET | `/health` | the version, and which speakers are online. The status is 503 while none of them is |
| GET | `/api/state` | everything the page shows: speakers with their ids, chimes, rings, settings |
| POST | `/api/test` | `{}` tests every speaker, `{"speaker": "ID"}` one |
| POST | `/api/pause` | `{"minutes": 30}`; `-1` is until it is turned back on, `0` turns it back on |
| PUT | `/api/settings` | for example `{"chime_volume": 0.5}` |
| GET | `/api/backup` | the backup file |

## How it is put together

```
main.py                 the server: speakers, rings, settings and the API, in Python
static/                 the page (index.html), its icons and the time zone map
tests/                  tests with simulated speakers, so they need no hardware and ring nothing
unraid/                 template for Unraid
Dockerfile, compose.yaml, .env.example
```

There is nothing to build. With Python 3.11 or newer:

```bash
python -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r requirements.txt
python main.py                                        # http://localhost:24727
for t in tests/test_*.py; do python "$t" || break; done
```

For a release, raise `VERSION` in `main.py` and add a `## 1.2.3` heading to `CHANGELOG.md`: that is what the update check of other installs
reads.

## Sources and dependencies

**Libraries the app uses** (exact versions are in `requirements.txt`)

| | For | Licence |
|---|---|---|
| [PyChromecast](https://github.com/home-assistant-libs/pychromecast) | finding the speakers and playing on them | MIT |
| [Flask](https://github.com/pallets/flask) | the web pages and API | BSD-3-Clause |
| [waitress](https://github.com/Pylons/waitress) | the web server | ZPL-2.1 |

**In the image:** [Python](https://github.com/docker-library/python) on [Debian](https://www.debian.org). The page itself uses no libraries.

**Projects and services it builds on**

- [Natural Earth](https://www.naturalearthdata.com) and the [time zone database](https://www.iana.org/time-zones): the time zone map, both
  public domain
- [liquid_prism](https://github.com/rehmatsg/liquid_prism), [liquid_glass_widgets](https://github.com/sdegenaar/liquid_glass_widgets)
  and [liquidum](https://github.com/mohamedalsamrai/liquidum): the glass effect

## Contributing

Bug reports, fixes and ideas are welcome: [CONTRIBUTING.md](CONTRIBUTING.md) says how. [CHANGELOG.md](CHANGELOG.md) has all the changes.

## Licence

[MIT](LICENSE). The glass effect builds on three open-source projects, credited in [THIRD_PARTY.md](THIRD_PARTY.md): keep that file
with the app.
