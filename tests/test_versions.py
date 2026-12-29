"""The version of each service: the freight says its own, the one of its package and of its description, and relies on
a depot or a dock only once it said one that suits."""

import tomllib

import httpx2
import pytest

from freight import versions
from running import ROOT, Refusal, long


def test_the_service_says_the_version_of_its_package_and_of_its_description(freight):
    package = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    answer = httpx2.get(f"{freight.url}/v1/health")
    assert answer.headers["Service-Version"] == package == freight.description.document["info"]["version"]
    assert set(answer.json()) >= {"depot", "dock"}


@pytest.mark.parametrize("known, said, suits", [
    ("0.1.0", "0.1.0", True), ("0.1.0", "0.1.9", True), ("0.1.0", "0.2.0", False), ("0.1.0", "1.1.0", False),
    ("0.1.0", "0.10.0", False), ("1.2.0", "1.9.3", True), ("1.2.0", "2.2.0", False), ("1.2.0", "0.2.0", False),
    ("0.1.0", None, False), ("0.1.0", "", False), ("0.1.0", "0.1", False), ("0.1.0", "one", False),
    ("0.1.0", "0.1.0 or so", False)])
def test_which_versions_suit(monkeypatch, known, said, suits):
    monkeypatch.setattr(versions, "described", lambda name: known)
    if suits:
        versions.check("depot", said)
        return
    with pytest.raises(versions.WrongVersion) as wrong:
        versions.check("depot", said)
    told = str(wrong.value)
    assert "depot" in told and known in told and (said or "no version") in told


@pytest.mark.parametrize("said", ["0.2.0", *long(None)])
@pytest.mark.parametrize("service", ["depot", "dock"])
def test_a_service_of_another_version_is_not_relied_on_and_a_job_waits_for_the_right_one(stopped, service, said):
    freight = stopped.start(FREIGHT_RETRY_SECONDS="0.2")
    right = getattr(freight, service).version
    held = freight.depot.hold("findCredits")
    job = freight.ask("POST", "/v1/jobs", freight.request())["id"]
    assert held.reached.wait(60)
    freight.stop()
    held.release.set()
    getattr(freight, service).version = said
    getattr(freight, service).asked.clear()
    freight.start()
    freight.wait_said(f"the {service}")
    health = freight.ask("GET", "/v1/health")
    assert (health["depot"], health["dock"]) == (service != "depot", service != "dock")
    with pytest.raises(Refusal) as refused:
        freight.ask("POST", "/v1/jobs", freight.request(read=1))
    assert (refused.value.code, refused.value.said["status"]) == ("incompatible", 502)
    assert service in refused.value.detail and "0.1.0" in refused.value.detail
    assert {one for one, _ in getattr(freight, service).asked} == {"getHealth"}  # nothing else was asked of it
    freight.wait_said(f"no job runs: the {service}")
    getattr(freight, service).version = right
    assert freight.ended(job)["state"] == "done"
