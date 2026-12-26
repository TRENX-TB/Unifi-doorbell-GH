# Security

## Reporting a weakness

Please report it privately: on GitHub, open this repository's **Security** tab and choose **Report a vulnerability**. Don't open a
public issue.

Say what is affected, how to reproduce it and what somebody could do with it. Leave out your own tokens and addresses. This is a
spare-time project, so an answer can take a few days.

## Supported versions

Only the latest version gets fixes.

## What counts

Doorbell is made for a trusted home network. These are known and described in the README:

- Without `UI_PASSWORD`, anyone on the network can open the control panel; without a token, anyone can ring.
- The app speaks plain HTTP. HTTPS is the reverse proxy's job.
- `/health`, the webhook and the sounds answer without a password.
- Somebody who can use the control panel can make the server connect to any address on the Cast port, by adding it as a speaker.

A way around the password or the token, code running in the control panel from outside, or access to files outside the data folder is
always worth a report.
