# Pipelette

*Pipelette* is French for a chatterbox. This one texts you and calls you.

Pipelette is a self-hosted API for a 4G modem: your servers send one HTTP
request, and you get an SMS or a phone call where a synthetic voice reads the
message out loud.

It targets a **SIMCom SIM7600G-H** on a **Raspberry Pi**, and runs as a single
Docker container.

## Status

Early development. Sending SMS and voice calls work. Reading received SMS is
not part of version 1.

| Step | Content | State |
|---|---|---|
| 1 | Project skeleton, `GET /health`, Docker image, CI | done |
| 2 | Configuration and per-client API tokens | done |
| 3 | Sending SMS (python-gammu), modem state, limits, journal | done |
| 4 | Reading received SMS | after version 1 |
| 5 | Voice calls with text-to-speech (Piper) | done |
| 6 | Production setup: reverse proxy, TLS, recovery after USB drops | planned |

## API

| Route | Purpose |
|---|---|
| `GET /health` | Tell whether the service is running (done) |
| `GET /whoami` | Check a token: its client, scopes and limits (done) |
| `GET /modem` | Operator, network state and signal of the modem (done) |
| `POST /sms` | Send a text message (done) |
| `POST /calls` | Call a number and read a text out loud (done) |
| `GET /calls/{id}` | Outcome of a call (done) |

Recipients are restricted to an allowlist, and each client gets its own token
with its own rights.

## What you need

- A Raspberry Pi or a PC running a 64-bit Linux, with Docker and its Compose
  plugin, version 2.24 or later (`docker compose version`). The image exists
  for arm64 and amd64.
- A SIMCom SIM7600G-H plugged in by USB, with its antenna.
- A SIM card that does not ask for a PIN (see
  [why and how](#the-sim-card-must-not-ask-for-a-pin)), on a plan that covers
  the SMS and the calls you will send.

## Install

### 1. Get the files

```sh
git clone https://github.com/maxinebotturi/pipelette
cd pipelette
```

This folder holds the Compose files, and will hold your settings, your tokens
and the journal. The program itself is an image that Docker downloads at the
first start.

### 2. Write the settings

```sh
cp .env.example .env
chmod 600 .env
sudo install -d -o 10001 -g 10001 logs
```

In `.env`, name the numbers Pipelette may reach, in international format:

```sh
PIPELETTE_ALLOWED_NUMBERS=+33639980000
```

Nothing can be sent to any other number, whatever the token. The last command
above makes the folder of the journal and gives it to the account of the
service, number 10001.

### 3. Connect the modem

Plug the modem in, and list its ports:

```sh
ls -l /dev/serial/by-id/
```

On a SIM7600 the SMS port is the one ending in `if02-port0`. Give it to
Pipelette in `.env`:

```sh
COMPOSE_FILE=compose.yaml:compose.modem.yaml
PIPELETTE_SMS_PORT=/dev/serial/by-id/usb-...-if02-port0
```

Only one program can use the port at a time: stop anything else that talks to
the modem, such as ModemManager or another SMS tool. To look around without a
modem, skip this step: everything starts, and sending answers with an error.

### 4. Start

```sh
docker compose up -d --wait
curl http://127.0.0.1:8000/health
```

`--wait` returns once the service is ready to answer, which takes a few seconds
on a Raspberry Pi. The interactive documentation is served at `/docs`.

### 5. Create a token

```sh
docker compose run --rm admin token new my-server --scope sms:send --scope calls
```

The token is printed once and never stored. Check it, then check that
Pipelette reaches the modem:

```sh
curl -H "Authorization: Bearer pip_..." http://127.0.0.1:8000/whoami
curl -H "Authorization: Bearer pip_..." http://127.0.0.1:8000/modem
```

### 6. Send a first SMS

```sh
curl -H "Authorization: Bearer pip_..." -H "Content-Type: application/json" \
     -d '{"text": "Hello from Pipelette."}' http://127.0.0.1:8000/sms
```

The message goes to the first allowed number. From here:

- voice calls need a voice and two more ports of the modem: see
  [Setting calls up](#setting-calls-up);
- only the host itself can talk to Pipelette so far: see
  [Reaching it from your other machines](#reaching-it-from-your-other-machines).

## Settings

Settings are environment variables, read from the `.env` file next to
`compose.yaml`. After a change, run `docker compose up -d --wait` again.

| Variable | Purpose | Default |
|---|---|---|
| `PIPELETTE_BIND` | Address the API listens on, on the host | `127.0.0.1` |
| `PIPELETTE_ALLOWED_NUMBERS` | Numbers that may be texted or called, separated by commas | none: nothing can be sent |
| `PIPELETTE_DEFAULT_NUMBER` | Recipient of a request that names none | the first allowed number |
| `PIPELETTE_SMS_PER_HOUR` | Hourly SMS limit of a client without its own | `20` |
| `PIPELETTE_CALLS_PER_HOUR` | Hourly call limit of a client without its own | `5` |
| `PIPELETTE_DOCS` | Serve `/docs` | `true` |

`.env.example` lists them all, with those of the modem and of the calls. The
service refuses to start on an invalid value and names the variable.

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
| `sms:read` | Reserved for reading received messages, which does not exist yet |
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

## The SIM card must not ask for a PIN

A SIM card protected by a PIN locks itself again each time the modem loses
power, and then nothing goes out until somebody types the code. Pipelette does
not enter it: remove the PIN from the card, once.

The simplest way is a phone: put the card in, and turn the SIM lock off in its
settings. It can also be done through the modem, with a serial terminal such
as `minicom -D /dev/ttyUSB2 -b 115200`, where `1234` stands for the current
PIN:

```
AT+CPIN?                 +CPIN: READY     if it says SIM PIN, enter it first: AT+CPIN="1234"
AT+CLCK="SC",0,"1234"    OK               the card stops asking for its PIN
AT+CLCK="SC",2           +CLCK: 0         checks it: 0 means no PIN
```

Three wrong codes block the card until its PUK is entered; on a SIM7600,
`AT+SPIC` tells how many tries are left. Without a PIN, whoever takes the card
can use it in another device: your operator may let you block premium-rate and
international calls to limit what that could cost.

## Journal

Each message asked leaves one line in `logs/pipelette.log`, sent or not: time,
client, last two digits of the number, length. Never the text.

The `logs` folder must belong to the account of the service, number 10001:
this is what `sudo install -d -o 10001 -g 10001 logs` does during the
installation. Otherwise the lines only go to the output of the container
(`docker compose logs`).

To rotate the file with logrotate, save this as `/etc/logrotate.d/pipelette`
with the path of your installation:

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

## Updating

```sh
docker compose pull
docker compose up -d --wait
```

`compose.yaml` asks for the image named `1`, which follows every 1.x version.
Within version 1 the API and the settings only grow: an update does not ask
you to change your settings, your scripts or your Compose files. `GET /health`
tells which version is running.

The image is also published under exact names, such as `1.0.0`. To stay on one
version, write it in place of `1` on the `x-image` line of `compose.yaml`.

## Reaching it from your other machines

By default only the host itself can talk to Pipelette. There are two ways to
open it.

**Directly, in plain HTTP.** Set `PIPELETTE_BIND=0.0.0.0` in `.env` and run
`docker compose up -d --wait` again: the API answers on port 8000 of the host.
Tokens and messages then cross the network in clear, so keep this for a
network you trust, and never forward the port from the Internet.

**Through a reverse proxy, in HTTPS.** This is optional and not part of
Pipelette: any reverse proxy will do, and getting the certificate is up to
you. Leave `PIPELETTE_BIND` alone, so that only the proxy reaches the API, and
let the proxy answer in HTTPS on the same host. For nginx, with a certificate
you already have:

```nginx
server {
    listen 443 ssl;
    server_name sms.example.org;

    ssl_certificate     /etc/ssl/sms.example.org/fullchain.pem;
    ssl_certificate_key /etc/ssl/sms.example.org/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
    }
}
```

## Troubleshooting

**Nothing goes out any more, after a power cut or after the modem lost power.**
The SIM card probably waits for its PIN again. Pipelette says so: "The SIM card
is locked…" is the answer to `POST /sms`, the `detail` of a call, and a line
of the logs. See "The SIM card must not ask for a PIN" above.

**The service is not running after a reboot.** `docker compose ps -a` shows the
container stopped, and `docker compose up -d` brings it back. Docker hands the
modem ports to the container when it starts: if the modem has not appeared yet
at that moment, the container does not start, and Docker does not try again.
It can happen when the host boots faster than the modem.

**The modem was unplugged and plugged back.** Most of the time there is nothing
to do: Pipelette opens the ports for each message, and finds them again. If
errors go on, the ports may have come back under other numbers:
`docker compose restart` gives them to the container again.

**`POST /calls` answers "The modem ports for calls are not connected."** Check
that `COMPOSE_FILE` in `.env` lists the three files, `compose.calls.yaml`
included. When a setting appears twice in `.env`, the last line wins.

**An unanswered call ends as `completed`, and no SMS comes.** A voicemail
picked up: see "Voicemail and ring time".

## Development

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ruff check .
pytest
```

`docker compose up -d --build --wait` builds the image from this folder
instead of downloading the published one.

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
