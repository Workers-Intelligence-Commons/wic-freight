# wic-freight

The freight is a service that runs code on a snapshot of a depot. A request
sends the code. The freight runs it in a sandbox without network, gives it
what it asks of the snapshot, and leaves what it writes on a dock. The same
request gives the same delivery, which is made once. A job cut short
resumes where it was.

`openapi.yaml` describes everything another program may ask of it, and
[docs/freight.md](docs/freight.md) says what a request, a delivery and the
exchange with the code are.

## Running it

It needs Linux with [bubblewrap](https://github.com/containers/bubblewrap)
for its sandbox, a running
[wic-depot](https://github.com/Workers-Intelligence-Commons/wic-depot) and a running
[wic-dock](https://github.com/Workers-Intelligence-Commons/wic-dock).

```
freight serve [--host H] [--port P]
```

Its settings come from the environment, else from the `.env` file of the
working folder. [docs/freight.md](docs/freight.md#settings) lists them.

## Asking it from a terminal

`FREIGHT` gives the service's address and `FREIGHT_TOKEN` the caller's
token. `freight --help` lists the commands.

## Tests

```
uv run pytest
```
