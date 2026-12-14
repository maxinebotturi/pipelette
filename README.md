# Pipelette

*Pipelette* is French for a chatterbox. This one texts you and calls you.

Pipelette is a self-hosted API for a 4G modem: your servers send one HTTP
request, and you get an SMS or a phone call where a synthetic voice reads the
message out loud.

It targets a **SIMCom SIM7600G-H** on a **Raspberry Pi**, and runs as a single
Docker container.

## Status

Early development. Sending SMS and voice calls work; reading SMS is next.

| Step | Content | State |
|---|---|---|
| 1 | Project skeleton, `GET /health`, Docker image, CI | done |
| 2 | Configuration and per-client API tokens | done |
| 3 | Sending SMS (python-gammu), modem state, limits, journal | done |
| 4 | Reading received SMS | later |
| 5 | Voice calls with text-to-speech (Piper) | done |
| 6 | Production setup: reverse proxy, TLS, recovery after USB drops | planned |

## API

| Route | Purpose |
|---|---|
| `GET /health` | Service and modem state (done, modem state to come) |
| `GET /whoami` | Check a token: its client, scopes and limits (done) |
| `GET /modem` | Operator, network state and signal of the modem (done) |
| `POST /sms` | Send a text message (done) |
| `GET /sms` | Read received messages |
| `POST /calls` | Call a number and read a text out loud (done) |
| `GET /calls/{id}` | Outcome of a call (done) |

Recipients are restricted to an allowlist, and each client gets its own token
with its own rights.

## Run it

```sh
git clone https://github.com/maxinebotturi/pipelette
cd pipelette
docker compose up -d --build --wait
curl http://127.0.0.1:8000/health
```

`--wait` returns once the service is ready to answer, which takes a few seconds
on a Raspberry Pi. The interactive documentation is served at `/docs`. The API
only listens on the host itself by default.

## Settings

Settings are environment variables, read from a `.env` file next to
`compose.yaml`. Copy `.env.example` to `.env` and adjust it, then run
`docker compose up -d --wait` again.

| Variable | Purpose | Default |
|---|---|---|
| `PIPELETTE_BIND` | Address the API listens on, on the host | `127.0.0.1` |
| `PIPELETTE_ALLOWED_NUMBERS` | Numbers that may be texted or called, separated by commas | none: nothing can be sent |
| `PIPELETTE_DEFAULT_NUMBER` | Recipient of a request that names none | the first allowed number |
| `PIPELETTE_SMS_PER_HOUR` | Hourly SMS limit of a client without its own | `20` |
| `PIPELETTE_CALLS_PER_HOUR` | Hourly call limit of a client without its own | `5` |
| `PIPELETTE_DOCS` | Serve `/docs` | `true` |

The service refuses to start on an invalid value and names the variable.

## Tokens

Each client (a server, a script) gets its own token, limited to what it needs.

```sh
# Create a client. The token is printed once and never stored.
docker compose run --rm admin token new backup-nas --scope sms:send

docker compose run --rm admin token list
docker compose run --rm admin token revoke backup-nas
```

| Scope | Allows |
|---|---|
| `sms:send` | Sending text messages |
| `sms:read` | Reading received messages |
| `calls` | Placing voice calls |

Repeat `--scope` to grant several. `--sms-per-hour` and `--calls-per-hour` give
a client its own limits.

A client sends its token with every request:

```sh
curl -H "Authorization: Bearer pip_..." http://127.0.0.1:8000/whoami
```

How it is kept safe:

- `config/clients.toml` holds a SHA-256 of each token, never the token.
- The service mounts `config/` read-only; only the `admin` command, started on
  demand and without network, writes to it.
- Creating or revoking a token takes effect at once, without a restart.
- If the file is ever invalid, every token is refused until it is fixed.

## Sending an SMS

```sh
curl -H "Authorization: Bearer pip_..." -H "Content-Type: application/json" \
     -d '{"text": "Backup done."}' http://127.0.0.1:8000/sms
```

`to` is optional: without it the message goes to the default number. The
answer comes once the modem has taken the message.

| Answer | Meaning |
|---|---|
| 200 | Sent. `parts` tells how many SMS the text took |
| 401, 403 | No valid token, token without `sms:send`, or recipient not allowed |
| 422 | Empty text, malformed number, or text longer than 4 SMS |
| 429 | Hourly limit of the client reached; `Retry-After` gives the wait |
| 503 | The modem could not send; `detail` says why. Nothing is retried |

One SMS holds 160 characters, or 70 as soon as one character is outside the
basic GSM alphabet (emoji, "ê", "ç"...). Longer texts are cut into up to 4 SMS.

## Voice calls

```sh
curl -H "Authorization: Bearer pip_..." -H "Content-Type: application/json" \
     -d '{"text": "The certificate was renewed."}' http://127.0.0.1:8000/calls
```

The modem calls the default number, or `to`, and a synthetic voice reads the
text twice. The answer comes at once, with status 202 and an `id`: the call
itself takes up to a minute. Ask how it went with:

```sh
curl -H "Authorization: Bearer pip_..." http://127.0.0.1:8000/calls/THE_ID
```

| `status` | Meaning |
|---|---|
| `queued` | Waiting for its turn: calls are made one at a time |
| `preparing` | The voice is being made |
| `calling` | Ringing, or speaking |
| `completed` | Picked up. `detail` tells if the call was cut before the end |
| `no_answer` | Refused, busy, or not picked up in time |
| `failed` | The voice or the modem was in trouble; `detail` says why |

When a call ends in `no_answer` or `failed`, the text is sent by SMS instead,
and `sms_fallback` tells whether that worked. A voicemail changes this: see
"Voicemail and ring time" below.

The token needs the `calls` scope. Refusals at the door: 422 for an empty text
or one longer than 400 characters, 403 for a recipient not allowed, 429 once
the hourly limit is reached or when more than five calls are waiting, 503 when
no voice is installed or the modem is not connected.

While a call is in progress the modem does nothing else: an SMS asked at that
moment waits for the call to end.

### Voicemail and ring time

A voicemail that picks up counts as picked up: the modem cannot tell the
difference. The voice then talks over the greeting, the call ends as
`completed`, and no SMS is sent.

So Pipelette has to give up before the voicemail of the person called picks
up, which operators usually set between 15 and 30 seconds of ringing. This is
why a call is given up after 15 seconds by default
(`PIPELETTE_CALL_RING_SECONDS`). The count starts when the modem dials, a few
seconds before the phone rings: about ten seconds are left to pick up.

- To leave more time, first lengthen the voicemail delay of the phone called
  (many operators allow up to 30 seconds), then raise the setting, keeping it
  a few seconds below that delay.
- A declined call usually goes to the voicemail at once: it ends as
  `completed`, without SMS.

### Setting calls up

Calls need a [Piper](https://github.com/OHF-Voice/piper1-gpl) voice and two
more ports of the modem.

```sh
# List the voices, then download one into ./voices
docker compose run --rm voice-download
docker compose run --rm voice-download fr_FR-siwis-medium
```

Then, in `.env`:

```sh
COMPOSE_FILE=compose.yaml:compose.modem.yaml:compose.calls.yaml
PIPELETTE_CALL_PORT=/dev/serial/by-id/usb-...-if03-port0
PIPELETTE_AUDIO_PORT=/dev/serial/by-id/usb-...-if04-port0
PIPELETTE_VOICE=fr_FR-siwis-medium
```

On a SIM7600 the commands of a call go through the port ending in
`if03-port0` and its sound through `if04-port0`. Run
`docker compose up -d --wait` again; the service logs say whether calls are
ready. `.env.example` lists the other settings: how many times the message is
said, how loud, how long the phone may ring.

Making the voice takes a few seconds on a Raspberry Pi 3, and Piper is loaded
for each call only, so that its memory is free the rest of the time.

## Connecting the modem

Add to `.env`, then run `docker compose up -d --wait`:

```sh
COMPOSE_FILE=compose.yaml:compose.modem.yaml
PIPELETTE_SMS_PORT=/dev/serial/by-id/usb-...-if02-port0
```

`ls -l /dev/serial/by-id/` lists the ports; on a SIM7600 the SMS port ends in
`if02-port0`. Only one program can use it at a time. `GET /modem` tells whether
Pipelette reaches the modem. If the modem is unplugged and plugged back, restart
the container so that it gets the port again.

## Journal

Each message asked leaves one line in `logs/pipelette.log`, sent or not: time,
client, last two digits of the number, length. Never the text.

```sh
sudo install -d -o 10001 -g 10001 logs
```

The folder must belong to the account of the service, number 10001. To rotate
the file with logrotate, save this as `/etc/logrotate.d/pipelette` with the
path of your installation:

```
/opt/pipelette/logs/pipelette.log {
    monthly
    rotate 12
    compress
    delaycompress
    missingok
    notifempty
    create 0640 10001 10001
}
```

The service notices the new file by itself; no restart is needed.

## Development

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ruff check .
pytest
```

## License

Copyright (C) 2026 Maxine Botturi

Pipelette is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. It comes with no warranty. See [LICENSE](LICENSE) for the full text.

Pipelette uses [python-gammu](https://github.com/gammu/python-gammu)
(GPL-2.0-or-later) and, for voice calls,
[Piper](https://github.com/OHF-Voice/piper1-gpl) (GPL-3.0-or-later). Voices
are downloaded separately and come with their own licenses.
