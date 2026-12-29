"""What a person who cloned the repository copies out of it: the first request's code runs, every setting is told of,
and the container is given what the document says and no more."""

import json
import re
import shutil
import subprocess

import pytest
import yaml

from running import ROOT


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_the_first_request_of_the_readme_gives_what_it_says(freight):
    code = {"files": {"count.py": read("examples/count.py")}, "entry": "count:main"}
    note = freight.deliver({"depot": freight.depot.url, "code": code})
    assert note["result"] == {"text": 6} and json.loads(freight.file(note, "counts.json")) == {"text": 6}


def test_every_setting_the_code_reads_is_in_the_document_and_those_of_the_container_too():
    code = "".join(one.read_text(encoding="utf-8") for one in (ROOT / "src").glob("freight*/*.py"))
    known = set(re.findall(r'"((?:FREIGHT|DEPOT|DOCK)[A-Z_]*)"', code)) - {"FREIGHT_HOME="}
    document = read("docs/freight.md")
    assert {"FREIGHT_MEMORY", "FREIGHT_QUEUED", "DOCK_TOKEN", "FREIGHT_REQUEST_SECONDS"} <= known
    assert {one for one in known if f"`{one}`" not in document} == set()
    service = yaml.safe_load(read("compose.yaml"))["services"]["freight"]
    in_container = {"FREIGHT_HOME", "FREIGHT_TOKENS"}  # the image's own, in its volume
    mine = {"FREIGHT", "FREIGHT_TOKEN"}  # a caller's
    assert known - in_container - mine - set(service["environment"]) == {"FREIGHT_SANDBOX"}
    asked = set(re.findall(r"\$\{([A-Z_]+)", read("compose.yaml") + read("docker/depot-here.yaml")
                           + read("docker/dock-here.yaml")))
    told = document + read(".env.example") + read("README.md")
    assert {one for one in asked if one not in told} == set()


def test_the_container_is_given_what_the_document_says_and_no_more():
    services = yaml.safe_load(read("compose.yaml"))["services"]
    freight = services["freight"]
    assert freight["cap_drop"] == ["ALL"] and "cap_add" not in freight and freight["read_only"] is True
    assert not {"privileged", "devices", "network_mode", "pid", "userns_mode", "user"} & set(freight)
    assert set(freight["security_opt"]) == {"no-new-privileges:true", "seccomp:./docker/seccomp.json",
                                            "systempaths=unconfined", "apparmor=unconfined"}
    assert freight["volumes"] == ["data:/data"] and "docker.sock" not in read("compose.yaml")
    assert freight["ports"] == ["${FREIGHT_BIND:-127.0.0.1}:${FREIGHT_PORT:-8002}:8002"]
    added = [one for one in json.loads(read("docker/seccomp.json"))["syscalls"]
             if "added by the freight" in one.get("comment", "")]
    assert [one["names"] for one in added] == [["clone", "mount", "pivot_root", "sethostname", "umount2", "unshare"]]
    for one in services.values():  # Docker keeps a container's whole output unless it is told otherwise
        assert one["logging"] == {"driver": "json-file", "options": {"max-size": "10m", "max-file": "5"}}
    document = read("docs/freight.md")
    assert all(f"`{name}`" in document for name in added[0]["names"])


def test_every_image_is_named_by_its_digest_and_the_service_is_no_root():
    file = read("Dockerfile")
    stages = set(re.findall(r" AS (\w+)", file))
    named = [one for one in re.findall(r"^FROM (\S+)", file, re.MULTILINE) if one not in stages]
    named.append(yaml.safe_load(read("compose.yaml"))["services"]["https"]["image"])
    assert len(named) == 3 and all(re.fullmatch(r"\S+:[\w.-]+@sha256:[0-9a-f]{64}", one) for one in named)
    assert re.findall(r"^USER (\S+)", file[file.index("AS service"):], re.MULTILINE) == ["10001:10001"]


def test_the_unit_of_a_machine_is_one_systemd_takes(tmp_path):
    if shutil.which("systemd-analyze") is None:
        pytest.skip("this machine has no systemd")
    unit = read("systemd/freight.service").replace("/opt/wic-freight/.venv/bin/freight serve", "/bin/true")
    (tmp_path / "freight.service").write_text(unit)
    checked = subprocess.run(["systemd-analyze", "verify", "--man=no", tmp_path / "freight.service"],
                             capture_output=True, text=True, timeout=60)
    assert "freight.service:" not in checked.stderr, checked.stderr
