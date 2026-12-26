# Doorbell for UniFi and Google speakers

**Hear your UniFi doorbell on your Google Home and Nest speakers.**

Somebody presses the doorbell, and every Google speaker in the house plays a chime. So you hear the door in every room, with the
speakers you already have, and without buying extra chimes.

This is the small Docker app that connects the two. It runs on your home server, such as Unraid or any other Linux machine:

> UniFi doorbell → UniFi Protect → **this app** → your Google speakers

1. Somebody presses your UniFi doorbell.
2. UniFi Protect tells this app.
3. The app plays your chime on all your speakers at once.
4. The speakers go back to their old volume, and your music carries on.

There is nothing to install on your UniFi console or on the speakers. No UniFi doorbell? Anything that can call a web address can ring
it too, such as Home Assistant, a smart button or a script.

You choose the speakers, the chime, the volume and the quiet hours in a web app. It has a **Liquid Glass** design in the style of iOS 27
and adapts to iPhone, iPad and desktop.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/devices-dark.png">
  <img alt="Doorbell on a desktop, an iPad and an iPhone" src="docs/devices-light.png">
</picture>

## Features

- **Made for UniFi doorbells**: one alarm in UniFi Protect connects it, see [Connect your UniFi doorbell](#connect-your-unifi-doorbell)
- **Rings every speaker at once**, then puts the volume back and carries on with the music. Apps such as Spotify can't be restarted from
  outside: they stay paused until you press play, or you can have the chime skip speakers that are using one
- **Liquid Glass control panel** for iPhone, iPad and desktop, see [Design](#design)
- **Everything in one place**: speakers, volumes, tests and an activity log
- **Your own chimes**: upload sounds, and give a speaker its own chime and volume
- **Quiet hours and pause**, for 30 minutes, 8 hours or until you turn it back on
- **A setup page on the first start** finds your speakers and shows how to connect the doorbell
- **Tells you what is going on**: every speaker is online, connecting or offline
- **Backup and reset**: save your speakers, chimes and settings to a file, or start again
- **Demo mode** with pretend speakers, to look around first
- **No cloud and no account**: everything stays on your network. Once a day it asks GitHub whether there is a new version; you can turn
  that off

## Design

The glass is live: the tab bar and buttons bend and blur whatever scrolls behind them, and the tab bar's lens follows your finger.

- **iPhone**: one column with the tab bar floating at the bottom. Add it to the home screen and it opens like an app, with its own icon.
- **iPad**: two columns, with the tab bar at the top.
- **Desktop**: the same wide layout, in any modern browser.

![Home, Speakers and the Liquid Glass settings on an iPhone](docs/screenshot.png)

Under **Settings → Appearance** you can make it your own:

- light or dark, following your device until you choose
- ten accent colours, and coloured or monochrome icons
- the glass, from clear to tinted, with the amount of refraction
- glass quality, from High down to Classic, a plain blur for older devices
- three display sizes

## Quick start

You need:

- a Linux server on the same network as the speakers, with [Docker](https://docs.docker.com/engine/install/) and Docker Compose 2.24 or later
- a UniFi doorbell in UniFi Protect, or anything else that can call a web address
- at least one Google Cast speaker

A simple chime is included. You can upload your own: mp3, m4a, aac, wav, ogg, oga, opus or flac, up to 15 MB.

### Docker Compose

```sh
git clone https://github.com/TRENX-TB/Unifi-doorbell-GH.git
cd Unifi-doorbell-GH
cp .env.example .env        # optional: a password goes in here
docker compose up --build -d
```

Open `http://<server>:24727`. The first time, a setup page asks for:

1. **Speakers**: the ones on your network are already listed.
2. **Chime**: the one included, or your own.
3. **Your doorbell**: the address to paste into UniFi Protect.
4. If you like, **quiet hours**, your **time zone** and a **theme**.

Everything can be changed later.

### Docker without Compose

```sh
docker build -t doorbell:local .
docker run -d --name doorbell --restart unless-stopped \
  --network host --env-file .env \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true \
  -v doorbell-data:/app/data \
  doorbell:local
```

### Unraid

```sh
cd /mnt/user/appdata
git clone https://github.com/TRENX-TB/Unifi-doorbell-GH.git doorbell-src
cd doorbell-src
docker build -t doorbell:latest .
cp unraid/doorbell.xml /boot/config/plugins/dockerMan/templates-user/my-doorbell.xml
```

Then **Docker → Add Container → Template → doorbell**, check the port and the appdata folder, and **Apply**.

**On br0 (a custom network)** the container has an IP address of its own, and Unraid ignores the port mapping. Give it a **Fixed IP
address** that nothing else uses, outside your router's DHCP range, and open `http://THAT-IP:24727`, not your server's address. The
container's log shows the address.

### Connect your UniFi doorbell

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

### Other doorbells

Have your doorbell, Home Assistant or script call the same address with GET or POST.

### Keep the data in a folder

To use a folder instead of a named volume, give it to the container's user and mount it on `/app/data`:

```sh
mkdir -p /path/to/doorbell && chown -R 1000:1000 /path/to/doorbell
docker run ... -v /path/to/doorbell:/app/data ...
```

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

## Settings

Everything is optional. Compose reads these from `.env`; [`.env.example`](.env.example) has the same list with examples.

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

Doorbell is made for a home network. Out of the box **anyone on that network can use it**, as with the button at the door.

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

```sh
docker run --rm -v unifi-doorbell-gh_doorbell-data:/data:ro -v "$PWD":/backup busybox tar czf /backup/doorbell-data.tar.gz -C /data .
```

**Settings → Reset** opens the setup page again with everything kept, or erases everything.

## Updating

**Settings → Software Update** shows whether there is a newer version, and what is new in it. The app can't update itself, on purpose: it
has no rights over Docker.

```sh
git pull
docker compose build --pull
docker compose up -d
```

On Unraid: `git pull`, `docker build --pull -t doorbell:latest .`, then the container's **Edit → Apply** (a restart alone keeps the old
version).

**From a version before 3.3:** your speakers, chimes, token and settings are kept, and there is no setup page. Port 5000 keeps working, so
your doorbell's webhook and bookmarks don't need to change. [CHANGELOG.md](CHANGELOG.md) has all the changes.

### Dependencies

`requirements.in` names the packages the app needs. `requirements.txt` holds the exact versions with their checksums, and is made from
it. Dependabot proposes updates every week, and CI tests and scans each one. To do it yourself, with Python 3.15:

```sh
pip install pip-tools
pip-compile --upgrade --generate-hashes --strip-extras requirements.in
docker compose up --build -d
```

## Development

Needs Python 3.11 or later. There is nothing to build: the server is `main.py`, the page is `static/index.html`. For a release, raise `VERSION` in
`main.py` and add a `## 1.2.3` heading to `CHANGELOG.md`: that is what the update check of other installs reads.

```sh
python -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r requirements.txt
python main.py                                        # http://localhost:24727
for t in tests/test_*.py; do python "$t" || break; done
```

The tests use simulated speakers, so they need no hardware and ring nothing.

## Contributing

Issues and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) says how.

## Licence

[MIT](LICENSE). The glass effect builds on open-source work credited in [THIRD_PARTY.md](THIRD_PARTY.md). Not connected with Google, Apple
or Ubiquiti; their product names belong to them.
