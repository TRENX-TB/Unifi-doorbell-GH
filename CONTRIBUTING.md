# Contributing

Bug reports, fixes and ideas are welcome.

## Reporting a bug

Open an issue with the version (Settings → Version), what you did, what happened, and the lines around it from **Activity → Live Log**.
Remove names, addresses and your token from anything you paste. Security problems go to [SECURITY.md](SECURITY.md) instead.

## Working on it

["How it is put together"](README.md#how-it-is-put-together) in the README says how to run it and its tests. They use simulated speakers, so they need no
hardware and ring nothing.

## Pull requests

- For anything larger than a fix, open an issue first.
- Keep each one to a single subject, and say why it is needed.
- The tests pass, and a change to how the server behaves comes with a test.
- No new package and no request to an outside service without discussing it first.
- Settings, saved data, addresses and the API keep working for people who update.
- Nothing personal in code, tests or pictures: use `192.0.2.10` and names like Kitchen.
