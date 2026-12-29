# Licenses

The code and documents of this repository are under AGPL-3.0-or-later.

## Dependencies

Every package `uv.lock` can install, with the license it declares, read from
its metadata and, where that is vague or missing, from its license files. All
of them were checked for the versions below, and are compatible with
AGPL-3.0-or-later.

| Package | Version | License |
| --- | --- | --- |
| anyio | 4.16.0 | MIT |
| attrs | 26.1.0 | MIT |
| colorama | 0.4.6 | BSD-3-Clause |
| execnet | 2.1.2 | MIT |
| h11 | 0.16.0 | MIT |
| httpcore2 | 2.18.3 | BSD-3-Clause |
| httpx2 | 2.18.3 | BSD-3-Clause |
| httpx2-jsfetch | 1.0 | BSD-3-Clause |
| hypothesis | 6.179.0 | MPL-2.0 |
| idna | 3.20 | BSD-3-Clause |
| iniconfig | 2.3.1 | MIT |
| jsonschema | 4.26.0 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| numpy | 2.5.4 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause |
| pluggy | 1.6.0 | MIT |
| pygments | 2.21.0 | BSD-2-Clause |
| pytest | 9.1.1 | MIT |
| pytest-xdist | 3.8.0 | MIT |
| pyyaml | 6.0.3 | MIT |
| referencing | 0.37.0 | MIT |
| rpds-py | 2026.9.1 | MIT |
| sortedcontainers | 2.4.0 | Apache-2.0 |
| truststore | 0.10.5 | MIT |
| typing-extensions | 4.16.0 | PSF-2.0 |

hypothesis and sortedcontainers serve the tests alone: the service neither
holds nor needs them. MPL-2.0 names the AGPL among the licenses its files may
be combined with, and no file of hypothesis is marked as an exception.

## Files taken from elsewhere

`docker/seccomp.json` is the default profile of
[moby/profiles](https://github.com/moby/profiles) at the commit
`8c7b0d245fcc96dcb12ded02e1c2a976933cda90`, under Apache-2.0, with one rule
added at its end.

## Images

The container is built from the image of Python on Debian, whose programs
keep their own licenses, with bubblewrap (LGPL-2.0-or-later), a program the
freight starts. The profile `https` runs Caddy (Apache-2.0) beside it. None
of them is in this repository.
