# Changelog

Pipelette follows [semantic versioning](https://semver.org). Within version 1
the API and the settings only grow: what works with one 1.x version keeps
working with the next.

## 1.0.0

First stable version.

- **SMS**: `POST /sms` sends a text message, accents included, cut into up to
  four SMS.
- **Voice calls**: `POST /calls` calls a number, and a synthetic voice (Piper)
  reads the text out loud. `GET /calls/{id}` tells how the call went. When
  nobody picks up, the text is sent by SMS instead.
- **Tokens**: one per client, with its own rights (`sms:send`, `calls`) and
  its own hourly limits. Only a hash of each token is stored.
- **Safeguards**: recipients are restricted to an allowlist, and a journal
  keeps one line per message asked, without its text and with the number
  masked.
- **Monitoring**: `GET /health`, `GET /modem` and `GET /whoami`.
- **Image**: published for arm64 (Raspberry Pi) and amd64 as
  `ghcr.io/maxinebotturi/pipelette`, under the names `1.0.0`, `1.0`, `1` and
  `latest`.

Not in version 1: reading received SMS.

Developed and tested on a Raspberry Pi 3 B+ with a SIMCom SIM7600G-H.
