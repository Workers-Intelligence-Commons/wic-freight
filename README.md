# wic-freight

The freight is a service that runs code on a snapshot of a depot. A request
sends the code. The freight runs it in a sandbox without network, gives it
what it asks of the snapshot, and leaves what it writes on a dock. The same
request gives the same delivery, which is made once. A job cut short
resumes where it was.

`openapi.yaml` describes everything another program may ask of it, and
[docs/freight.md](docs/freight.md) says what a request, a delivery and the
exchange with the code are.

## What it needs

- Linux. With Docker: its Compose plugin. Without Docker:
  [bubblewrap](https://github.com/containers/bubblewrap), the package
  `bubblewrap` of most distributions, and
  [uv](https://docs.astral.sh/uv/), which installs Python 3.14 when it is
  missing.
- A running [wic-depot](https://github.com/Workers-Intelligence-Commons/wic-depot)
  that holds a snapshot. The public one works.
- A running [wic-dock](https://github.com/Workers-Intelligence-Commons/wic-dock)
  and a token it takes writes with.

Copy `.env.example` to `.env` and give `DEPOT`, `DOCK` and `DOCK_TOKEN`:

```sh
cp .env.example .env
chmod 600 .env
```

## Start it with Docker

```sh
docker compose up -d --wait
(umask 077; docker compose exec freight freight token me > token)
curl -i http://127.0.0.1:8002/v1/health
```

The second command gives the caller `me` a token and keeps it in the file
`token`. The freight itself keeps only its SHA-256. The third answers with
the freight's version, and `true` for each thing a job needs: the sandbox,
the depot and the dock.

The service starts again by itself after a crash or a restart of the
machine, and keeps its queue and its tokens in the volume `data`.

### A depot or a dock on the same machine

In a container, `127.0.0.1` is the container itself. A depot or a dock run
by its own compose file on the same machine is reached through its Docker
network, by its service's name. In `.env`:

```
COMPOSE_FILE=compose.yaml:docker/depot-here.yaml:docker/dock-here.yaml
DEPOT=http://depot:8000
DOCK=http://dock:8001
```

Name only the file of the one that is on this machine. Each expects the
network `wic-depot` or `wic-dock`: `docker network ls` shows the networks,
and `DEPOT_NETWORK` or `DOCK_NETWORK` names another one.

A program in a container of its own joins the network `wic-freight` and asks
`http://freight:8002`.

## Start it without Docker

```sh
export FREIGHT_HOME="$HOME/freight/home" FREIGHT_TOKENS="$HOME/freight/tokens"
mkdir -p "$HOME/freight"
uv sync --locked --no-dev
uv run --no-sync freight sandbox
(umask 077; uv run --no-sync freight token me > token)
uv run --no-sync freight serve
```

`freight sandbox` says whether the sandbox confines a program on this
machine, and what holds each limit. On Ubuntu, bubblewrap also needs the
AppArmor profile [docs/freight.md](docs/freight.md#the-sandbox) names.

## A first request

[examples/count.py](examples/count.py) counts the texts of each kind in the
depot's latest snapshot. This makes a request of it, sends it, asks where its
job is, and reads the deliveries. In the request, `depot` is the address
`DEPOT` gives, or the depot's name:

```sh
python3 -c '
import json
code = {"files": {"count.py": open("examples/count.py").read()}, "entry": "count:main"}
print(json.dumps({"depot": "http://depot:8000", "code": code}))' > request.json
curl -s -H "Authorization: Bearer $(cat token)" -d @request.json http://127.0.0.1:8002/v1/jobs
curl -s -H "Authorization: Bearer $(cat token)" "http://127.0.0.1:8002/v1/jobs?limit=1"
curl -s http://127.0.0.1:8002/v1/deliveries
```

The delivery is there once the job's `state` is `done`. Its `result` holds the
counts, and its `files` say under which `key` the dock holds each file.

The `freight` command does the same from a terminal. `FREIGHT` gives the
service's address and `FREIGHT_TOKEN` the caller's token.
`uv run freight --help` lists the commands:

```sh
export FREIGHT=http://127.0.0.1:8002
FREIGHT_TOKEN="$(cat token)" uv run --no-sync freight request request.json --wait
```

## On a server, for other machines

The service speaks HTTP, where a token can be read on the way. It listens to
its own machine alone, and other machines reach it through a server that
speaks HTTPS.

With Docker, that server is Caddy, which gets its certificate by itself. The
machine needs a name that points at it, and its ports 80 and 443 open. Give
the name in `.env`:

```
DOMAIN=freight.example.org
```

```sh
docker compose --profile https up -d --wait
curl -i https://freight.example.org/v1/health
```

`DEPOT` and `DOCK` are `https://` addresses when they are on another
machine: the dock's token goes there with each write. The freight warns when
it starts if one of them would be reached unencrypted.

Anyone who reaches the service may read the deliveries and what they read.
Asking for work takes a token.

### On a server without Docker

[systemd/freight.service](systemd/freight.service) runs the freight as a
user of its own, and gives it the control group that holds the memory of
what it runs:

```sh
sudo useradd --system --home-dir /var/lib/freight freight
sudo git clone https://github.com/Workers-Intelligence-Commons/wic-freight /opt/wic-freight
cd /opt/wic-freight
sudo env UV_PYTHON_INSTALL_DIR=/opt/python uv sync --locked --no-dev
sudo install -m 600 .env.example /etc/freight.env
sudo cp systemd/freight.service /etc/systemd/system/
```

Fill `/etc/freight.env`, then:

```sh
sudo systemctl enable --now freight
sudo -u freight FREIGHT_TOKENS=/var/lib/freight/tokens .venv/bin/freight token me
```

Put a server that speaks HTTPS in front of `127.0.0.1:8002`.

### Tokens

Each caller has its own. One given or taken away counts at once:

```sh
docker compose exec freight freight token ada
docker compose exec freight freight token ada --remove
```

### Backup

The deliveries are on the dock, and its backup is theirs. The freight keeps
only its callers' tokens, the jobs that wait and what it saw of the depot's
erasures. Stop it for the moment of a copy, since a job that runs then
resumes:

```sh
docker compose stop freight
docker compose run --rm --no-deps -T --entrypoint tar freight -C /data -cz . > freight-backup.tar.gz
docker compose start freight
```

To put it back, on this machine or another, with the freight stopped:

```sh
docker compose run --rm --no-deps -T --entrypoint tar freight -C /data -xz < freight-backup.tar.gz
```

Without Docker, copy the folder `FREIGHT_HOME` and the file
`FREIGHT_TOKENS` in the same way.

### Update

```sh
git pull
docker compose up -d --build --wait
```

Without Docker: `git pull`, `uv sync --locked --no-dev`, then restart the
service. A job that ran resumes, and a queue filled before stays.

## Tests

```sh
uv run pytest
```

[CONTRIBUTING.md](CONTRIBUTING.md) says which other checks there are.
