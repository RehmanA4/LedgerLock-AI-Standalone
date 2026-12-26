import tomllib
from pathlib import Path


def test_docker_runtime_versions_are_present_in_the_project_lock():
    root = Path(__file__).resolve().parents[1]
    requirements = (root / "deploy/ledgerlock-requirements.txt").read_text(encoding="utf-8")
    docker_pins = {line.split()[0] for line in requirements.splitlines() if line and not line.startswith("#")}
    with (root / "uv.lock").open("rb") as lock:
        project_pins = {f"{item['name']}=={item['version']}" for item in tomllib.load(lock)["package"]}
    assert docker_pins <= project_pins
