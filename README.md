# Pipelette

*Pipelette* is French for a chatterbox. This one texts you and calls you.

Pipelette is a self-hosted API for a 4G modem: your servers send one HTTP
request, and you get an SMS or a phone call where a synthetic voice reads the
message out loud.

It targets a **SIMCom SIM7600G-H** on a **Raspberry Pi**, and runs as a single
Docker container.

## Status

Early development. Tokens and settings are in place; no SMS or call yet.

| Step | Content | State |
|---|---|---|
| 1 | Project skeleton, `GET /health`, Docker image, CI | done |
| 2 | Configuration and per-client API tokens | done |
| 3 | Sending SMS (python-gammu) | next |
| 4 | Reading received SMS | planned |
| 5 | Voice calls with text-to-speech (Piper) | planned |
| 6 | Production setup: reverse proxy, TLS, recovery after USB drops | planned |

## Planned API

| Route | Purpose |
|---|---|
| `GET /health` | Service and modem state (done, modem state to come) |
| `GET /whoami` | Check a token: its client, scopes and limits (done) |
| `POST /sms` | Send a text message |
| `GET /sms` | Read received messages |
| `POST /calls` | Call a number and read a text out loud |
| `GET /calls/{id}` | Outcome of a call |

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

Later steps build on [python-gammu](https://github.com/gammu/python-gammu)
(GPL-2.0-or-later) and [Piper](https://github.com/OHF-Voice/piper1-gpl)
(GPL-3.0-or-later).
