# Changelog

## 3.4.0

- **A Colourful theme**, next to Light and Dark, in the settings and in the setup. The page takes a soft shade of your accent colour, in all
  ten colours, and the buttons and icons are toned down to match. It has a Light and a Dark style.
- While a speaker is offline, or the server can't be reached, the Colourful page fades to grey, and back when all is well.
- Dark Mode's switch became the Theme row. What you chose before is kept.

## 3.3.2

- **A simpler top bar:** the moon button is gone. It looked like a theme switch but paused the doorbell, and the Home page already does that.
  Dark Mode is under Settings, as before.
- **No more haptics:** the vibration, and its switch in the settings, are removed.

## 3.3.1

- Security tidy-up after the first code scan: only the app's own messages can reach the browser when something goes wrong, and file names
  from outside are only compared with the files that are there. None of what the scan found could be abused in our tests.

## 3.3.0

- **A setup page on the first start:** it finds your speakers, has a chime ready, and shows the address and the steps for UniFi Protect.
  Quiet hours, the time zone and the theme are optional. People who update never see it.
- **Connecting isn't Offline any more.** A speaker says Connecting while the app is still trying, and Offline when it hasn't answered
  for 45 seconds. One that is off keeps its name.
- **Time zone:** choose it on a map or from a list. Quiet hours follow at once, without a restart. Until you choose one, the container's
  TZ is used, as before.
- **Software Update** (Settings): shows whether there is a newer version and what is new. Your server looks once a day; you can turn
  that off.
- **Backup:** save your speakers, chimes and settings to a file and import them here or on another server. Never with the token or an
  address.
- **Reset:** start the setup again with everything kept, or erase everything.
- **Demo Mode** with pretend speakers, in the setup and in the settings.
- **A simple chime is included**, so a new install can ring straight away.
- **The port of new installs is 24727** instead of 5000, which many other apps use.
- **Unraid:** a template, and br0 works, with the port you fill in there as well.
- Fixed: a damaged settings.json could stop the app from starting. Now it starts with a copy kept, and only what is damaged is lost.
- Fixed: a power cut while saving could leave an empty settings.json.
- Fixed: very large numbers or deeply nested data sent to the app gave an internal error.
- Fixed: after the server got a new IP address, speakers were sent to the old one until a restart.

**Updating from an earlier version**

- Your speakers, chimes, token and settings are kept.
- The app still answers on port 5000, so your doorbell's webhook and bookmarks don't need to change.

## 3.2.0

- A user name for the login (APP_USERNAME, APP_PASSWORD); the older UI_PASSWORD still works.
- TRUST_PROXY, and `*` in ALLOWED_HOSTS.
- 10 wrong passwords lock an address out for 5 minutes.

## 3.1.0

- The first public version, with Docker files, tests and protection against other websites, password guessing and oversized uploads.
