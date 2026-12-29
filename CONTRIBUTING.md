# Contributing

Open an issue for a bug or an idea. For a security problem, use the
repository's **Security** tab, **Report a vulnerability**, and never post
personal details in a public issue.

## Every commit: sign off (DCO)

Every commit carries a `Signed-off-by` line with your name and email, added
by `git commit -s`. By it you certify the
[Developer Certificate of Origin](https://developercertificate.org/): you
have the right to submit the change under the project's license.

## Checks

```sh
uv run pytest -n 4                       # the usual tests, about two minutes
uv run pytest -n 4 -m long               # the long ones
uv run scripts/clients.py --check        # the clients of the depot and the dock are what their descriptions give
docker/test.sh                           # the tests of the sandbox, in a container run as the service's is
```

CI runs them all on every push and pull request. The tests need
bubblewrap, and skip nothing on a Linux machine with systemd.
