# Security

## Reporting a problem

Please **don't open a public issue** for a security problem. On this repository's page choose **Security → Report a vulnerability**:
only the maintainers see it. Say what is affected, how to reproduce it and which version you run (`/health` shows it).
Leave out your own tokens and addresses. This is a hobby project, so please allow some time for an answer.

Only the latest version gets fixes.

## Before you share a log or a screenshot

The log and the control panel show the names and addresses of your speakers, and **Settings → Webhook** shows your token. Never share
`settings.json`: it holds the token too.

## What the app protects against, and what it doesn't

It is made for a home network, not for the open internet.

| | |
| --- | --- |
| Strangers on your network | Anyone who can open the control panel can use it, unless you set `APP_PASSWORD`, and anyone can ring, unless you set a webhook token. The login is HTTP Basic: use it with HTTPS (a reverse proxy) wherever others could listen in. |
| What stays open | The webhook, the sounds, `/health` and the icons answer without the password, because doorbells, speakers and monitoring can't log in. With a password set, `/health` leaves out the speakers' names and addresses. |
| Other websites in your browser | Their requests are refused (`Origin` and `Sec-Fetch-Site` are checked), and so are names the app doesn't know (`ALLOWED_HOSTS`), which stops DNS rebinding. With a password and an empty `ALLOWED_HOSTS`, any name gets as far as the login. |
| The data folder | `settings.json` holds the webhook token **unencrypted**, because the app has to compare it. A new file can only be read by its owner. Keep backups of it private. |
| Code injected into the page | Names from speakers and files are escaped, and the page's Content Security Policy only lets its own scripts run. |
| Flooding | 300 changes and 120 rings a minute from one address, 15 MB per sound and 500 MB in all. 10 wrong passwords lock an address out for 5 minutes, 10 wrong tokens for up to a minute. |
| Reverse proxies | `TRUST_PROXY` believes the visitor's address from anyone who can reach the port, so only use it when the proxy is in front. `TRUSTED_PROXY` believes one address only. |
| The app as a stepping stone | Whoever can use the control panel can make the server connect to any address on the Cast port, by adding it as a speaker. |

The app serves plain HTTP. If you put it behind HTTPS, set `Strict-Transport-Security` there.

A way around the password or the token, code running in the control panel from outside, or access to files outside the data folder is
always worth a report.
