"""The version of each service: the freight says its own, and works with a depot and a dock whatever they say."""

import tomllib

import httpx2
import pytest

from running import ROOT, long


def test_the_service_says_the_version_of_its_package(freight):
    package = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert httpx2.get(f"{freight.url}/v1/health").headers["Service-Version"] == package


@pytest.mark.parametrize("said", ["0.99.0", *long("7.0.0")])
def test_a_job_runs_whatever_version_the_depot_and_the_dock_say(stopped, said):
    stopped.depot.version = stopped.dock.version = said
    freight = stopped.start()
    health = freight.ask("GET", "/v1/health")
    assert health["depot"] and health["dock"]
    assert freight.ended(freight.ask("POST", "/v1/jobs", freight.request())["id"])["state"] == "done"
