"""deploy/update.sh: the deploy window, run against a fake `docker` so no container is touched."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "update.sh"

# Stands in for the docker CLI: images and the running container live as files in FAKE_DOCKER_STATE, and
# every call is appended to calls.log.
FAKE_DOCKER = """\
import os, sys
from pathlib import Path

state = Path(os.environ["FAKE_DOCKER_STATE"])
images = state / "images"
args = sys.argv[1:]
with (state / "calls.log").open("a") as log:
    log.write(" ".join(args) + "\\n")

def key(name):
    return name.replace("/", "_").replace(":", "_")

def resolve(name):
    path = images / key(name)
    if path.exists():
        return path.read_text()
    return name if name.startswith("sha256:") else None

running = state / "running"
if args[:2] == ["image", "inspect"]:
    found = resolve(args[-1])
    if found is None:
        sys.exit(1)
    print(found)
elif args[0] == "inspect":
    if "Health" in args[2]:
        print(os.environ.get("FAKE_HEALTH", "healthy"))
    else:
        print(running.read_text())
elif args[0] == "tag":
    (images / key(args[2])).write_text(resolve(args[1]))
elif args[:3] == ["compose", "ps", "-q"]:
    if running.exists():
        print("container1")
elif args[:2] == ["compose", "up"]:
    running.write_text(resolve("ca-mode:current"))
"""

IMAGE = "ghcr.io/nishaanth419/camode:prod"


@pytest.fixture
def deploy(tmp_path: Path):
    """A deploy folder, a fake docker and sleep on PATH, and a runner for update.sh."""
    state = tmp_path / "docker"
    (state / "images").mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(f"#!{sys.executable}\n{FAKE_DOCKER}")
    docker.chmod(0o755)
    sleep = bin_dir / "sleep"
    sleep.write_text("#!/bin/sh\nexit 0\n")
    sleep.chmod(0o755)
    folder = tmp_path / "app"
    folder.mkdir()

    def image(name: str, image_id: str) -> None:
        (state / "images" / name.replace("/", "_").replace(":", "_")).write_text(image_id)

    def run(*args: str, env_file: str = "", **env: str) -> subprocess.CompletedProcess[str]:
        (folder / ".env").write_text(env_file)
        environment = {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "CA_MODE_DEPLOY_DIR": str(folder),
            "CA_MODE_UPDATE_STATE": str(tmp_path / "update"),
            "CA_MODE_IMAGE": IMAGE,
            "CA_MODE_NO_PULL": "1",
            "FAKE_DOCKER_STATE": str(state),
            **env,
        }
        return subprocess.run(  # noqa: S603 - a fixed script with arguments from these tests
            ["/bin/sh", str(SCRIPT), *args], env=environment, capture_output=True, text=True, timeout=30, check=False,
        )

    def calls() -> str:
        log = state / "calls.log"
        return log.read_text() if log.exists() else ""

    def running(image_id: str) -> None:
        (state / "running").write_text(image_id)

    return type("Deploy", (), {
        "run": staticmethod(run), "image": staticmethod(image), "calls": staticmethod(calls),
        "running": staticmethod(running), "state": state,
    })


@pytest.mark.parametrize(("window", "now", "status"), [
    ("02:00-05:00", "02:00", 0),
    ("02:00-05:00", "04:59", 0),
    ("02:00-05:00", "05:00", 1),
    ("02:00-05:00", "01:59", 1),
    ("02:00-05:00", "14:30", 1),
    ("22:00-02:00", "23:30", 0),
    ("22:00-02:00", "00:00", 0),
    ("22:00-02:00", "01:59", 0),
    ("22:00-02:00", "02:00", 1),
    ("22:00-02:00", "12:00", 1),
    ("00:00-23:59", "08:09", 0),
    ("", "12:00", 0),
    ("2:00-5:00", "03:00", 2),
    ("25:00-03:00", "02:00", 2),
    ("02:00-02:00", "02:00", 2),
    ("02:00", "02:00", 2),
    ("02:00-05:60", "03:00", 2),
])
def test_check_window(deploy, window: str, now: str, status: int) -> None:
    result = deploy.run("--check-window", CA_MODE_DEPLOY_WINDOW=window, CA_MODE_NOW=now)

    assert result.returncode == status, result.stdout + result.stderr
    if status == 0:
        assert result.stdout.startswith("open")
    elif status == 1:
        assert result.stdout.startswith("closed")


def test_check_window_reads_the_env_file_and_its_time_zone(deploy) -> None:
    env_file = "CA_MODE_DEPLOY_WINDOW='03:00-04:00'\nCA_MODE_DEPLOY_TZ=UTC\n"

    inside = deploy.run("--check-window", env_file=env_file, CA_MODE_NOW="03:30")
    outside = deploy.run("--check-window", env_file=env_file, CA_MODE_NOW="04:00")

    assert (inside.returncode, inside.stdout.strip()) == (0, "open (03:00-04:00 UTC)")
    assert (outside.returncode, outside.stdout.strip()) == (1, "closed (03:00-04:00 UTC)")


def test_an_empty_window_in_the_environment_overrides_the_env_file(deploy) -> None:
    result = deploy.run(
        "--check-window", env_file="CA_MODE_DEPLOY_WINDOW=03:00-04:00\n", CA_MODE_DEPLOY_WINDOW="", CA_MODE_NOW="12:00",
    )

    assert (result.returncode, result.stdout.strip()) == (0, "open")


def test_an_unknown_time_zone_is_refused(deploy) -> None:
    result = deploy.run("--check-window", CA_MODE_DEPLOY_WINDOW="02:00-05:00", CA_MODE_DEPLOY_TZ="Mars/Olympus")

    assert result.returncode == 2
    assert "not a known time zone" in result.stdout


def test_the_real_clock_is_used_without_an_override(deploy) -> None:
    result = deploy.run("--check-window", CA_MODE_DEPLOY_WINDOW="00:00-23:59", CA_MODE_DEPLOY_TZ="Asia/Kolkata")

    assert result.returncode in (0, 1)
    assert result.stdout.endswith("(00:00-23:59 Asia/Kolkata)\n")


def test_outside_the_window_a_new_image_waits(deploy) -> None:
    deploy.image(IMAGE, "sha256:new")
    deploy.image("ca-mode:current", "sha256:old")
    deploy.running("sha256:old")

    result = deploy.run(CA_MODE_DEPLOY_WINDOW="02:00-05:00", CA_MODE_NOW="14:00")

    assert result.returncode == 0, result.stdout
    assert "sha256:new is waiting for the deploy window (02:00-05:00 Asia/Kolkata)" in result.stdout
    assert "backup" not in deploy.calls()
    assert "compose up" not in deploy.calls()
    assert (deploy.state / "running").read_text() == "sha256:old"


def test_inside_the_window_a_new_image_is_deployed(deploy) -> None:
    deploy.image(IMAGE, "sha256:new")
    deploy.image("ca-mode:current", "sha256:old")
    deploy.running("sha256:old")

    result = deploy.run(CA_MODE_DEPLOY_WINDOW="02:00-05:00", CA_MODE_NOW="03:00")

    assert result.returncode == 0, result.stdout
    assert "healthy on sha256:new" in result.stdout
    assert "compose exec -T app python -m scripts.backup now" in deploy.calls()
    assert (deploy.state / "running").read_text() == "sha256:new"


def test_deploy_now_skips_the_window(deploy) -> None:
    deploy.image(IMAGE, "sha256:new")
    deploy.running("sha256:old")

    result = deploy.run(CA_MODE_DEPLOY_WINDOW="02:00-05:00", CA_MODE_NOW="14:00", CA_MODE_DEPLOY_NOW="1")

    assert result.returncode == 0, result.stdout
    assert (deploy.state / "running").read_text() == "sha256:new"


def test_without_a_window_every_image_is_deployed_at_once(deploy) -> None:
    deploy.image(IMAGE, "sha256:new")
    deploy.running("sha256:old")

    result = deploy.run(CA_MODE_NOW="14:00")

    assert result.returncode == 0, result.stdout
    assert (deploy.state / "running").read_text() == "sha256:new"


def test_a_first_start_is_never_held_back(deploy) -> None:
    deploy.image(IMAGE, "sha256:new")

    result = deploy.run(CA_MODE_DEPLOY_WINDOW="02:00-05:00", CA_MODE_NOW="14:00")

    assert result.returncode == 0, result.stdout
    assert "backup" not in deploy.calls()
    assert (deploy.state / "running").read_text() == "sha256:new"


def test_going_back_from_a_bad_image_is_never_held_back(deploy) -> None:
    deploy.image(IMAGE, "sha256:bad")
    deploy.image("ca-mode:previous", "sha256:good")
    deploy.running("sha256:bad")
    (deploy.state.parent / "update").mkdir()
    (deploy.state.parent / "update" / "bad").write_text("sha256:bad\n")

    result = deploy.run(CA_MODE_DEPLOY_WINDOW="02:00-05:00", CA_MODE_NOW="14:00")

    assert result.returncode == 1
    assert "going back to the previous image" in result.stdout
    assert (deploy.state / "running").read_text() == "sha256:good"


def test_a_window_that_cannot_be_read_fails_the_run_before_any_docker_call(deploy) -> None:
    deploy.image(IMAGE, "sha256:new")
    deploy.running("sha256:old")

    result = deploy.run(CA_MODE_DEPLOY_WINDOW="2am-5am")

    assert result.returncode == 1
    assert "is not HH:MM-HH:MM" in result.stdout
    assert deploy.calls() == ""
