# Pipelette

*Pipelette* is French for a chatterbox. This one texts you and calls you.

Pipelette is a self-hosted API for a 4G modem: your servers send one HTTP
request, and you get an SMS or a phone call where a synthetic voice reads the
message out loud.

It targets a **SIMCom SIM7600G-H** on a **Raspberry Pi**, and runs as a single
Docker container.

## Status

Early development. Only the health route exists so far.

| Step | Content | State |
|---|---|---|
| 1 | Project skeleton, `GET /health`, Docker image, CI | done |
| 2 | Configuration and per-client API tokens | next |
| 3 | Sending SMS (python-gammu) | planned |
| 4 | Reading received SMS | planned |
| 5 | Voice calls with text-to-speech (Piper) | planned |
| 6 | Production setup: reverse proxy, TLS, recovery after USB drops | planned |

## Planned API

| Route | Purpose |
|---|---|
| `GET /health` | Service and modem state |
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
on a Raspberry Pi. The interactive documentation is served at `/docs`. The API only listens on
the host itself by default; see `.env.example` to open it to your network.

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
