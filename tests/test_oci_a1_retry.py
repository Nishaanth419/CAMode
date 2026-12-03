"""deploy/oci-a1-retry.sh: only Always Free A1 shapes, counted against what exists, retried only on capacity.

A fake ``oci`` on PATH answers the usage queries and the launch; Oracle is never called.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "oci-a1-retry.sh"

FAKE_OCI = """#!/bin/sh
echo "$*" >> "$FAKE_DIR/calls"
case "$*" in
  *"compute instance list"*ocpus*) echo "${FAKE_OCPUS:-0}" ;;
  *"compute instance list"*memory-in-gbs*) echo "${FAKE_MEMORY:-0}" ;;
  *"boot-volume list"*) echo "${FAKE_BOOT:-0}" ;;
  *"instance launch"*)
    n=$(cat "$FAKE_DIR/launches" 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" > "$FAKE_DIR/launches"
    if [ "$n" -le "${FAKE_BUSY:-0}" ]; then echo 'ServiceError: {"code": "InternalError", "message": "Out of host capacity."}' >&2; exit 1; fi
    if [ -n "${FAKE_ERROR:-}" ]; then echo "$FAKE_ERROR" >&2; exit 1; fi
    echo "ocid1.instance.oc1.fake" ;;
esac
"""

SHELL = shutil.which("sh") or "/bin/sh"
pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")


@pytest.fixture
def run(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    oci = bin_dir / "oci"
    oci.write_text(FAKE_OCI)
    oci.chmod(0o755)
    key = tmp_path / "id.pub"
    key.write_text("ssh-ed25519 AAAA test\n")

    def run_script(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
        environ = {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "HOME": str(tmp_path), "FAKE_DIR": str(tmp_path),
            "OCI_COMPARTMENT_ID": "ocid1.compartment.fake", "OCI_SUBNET_ID": "ocid1.subnet.fake",
            "OCI_IMAGE_ID": "ocid1.image.fake", "OCI_AVAILABILITY_DOMAIN": "abcd:AP-HYDERABAD-1-AD-1",
            "OCI_SSH_KEY_FILE": str(key), "A1_RETRY_SECONDS": "1", **env,
        }
        # Our own script with a fake oci; the arguments come from the tests.
        return subprocess.run([SHELL, str(SCRIPT), *args], env=environ, capture_output=True, text=True, timeout=30)  # noqa: S603

    run_script.calls = lambda: (tmp_path / "calls").read_text().splitlines() if (tmp_path / "calls").exists() else []
    return run_script


def test_dry_run_asks_for_a_free_a1_shape_and_launches_nothing(run):
    result = run("--dry-run")
    assert result.returncode == 0, result.stderr
    assert "--shape VM.Standard.A1.Flex" in result.stdout
    assert '{"ocpus": 2, "memoryInGBs": 12}' in result.stdout and "--boot-volume-size-in-gbs 50" in result.stdout
    assert not any("instance launch" in call for call in run.calls())


@pytest.mark.parametrize(("env", "message"), [
    ({"A1_OCPUS": "5"}, "above the Always Free 4 OCPUs"),
    ({"A1_MEMORY_GB": "25"}, "above the Always Free 24 GB"),
    ({"A1_BOOT_GB": "20"}, "at least 50"),
    ({"A1_OCPUS": "two"}, "whole number"),
    ({"OCI_SUBNET_ID": ""}, "set OCI_SUBNET_ID"),
])
def test_refuses_anything_outside_the_allowance(run, env, message):
    result = run("--dry-run", **env)
    assert result.returncode == 1 and message in result.stderr
    assert not any("instance launch" in call for call in run.calls())


@pytest.mark.parametrize(("env", "message"), [
    ({"FAKE_OCPUS": "3.0"}, "3 A1 OCPUs in use + 2 would pass the free 4"),
    ({"FAKE_MEMORY": "18"}, "18 GB A1 memory in use + 12 would pass the free 24 GB"),
    ({"FAKE_BOOT": "160"}, "160 GB of boot volumes + 50 would pass the free 200 GB"),
])
def test_counts_what_the_compartment_already_uses(run, env, message):
    result = run(**env)
    assert result.returncode == 1 and message in result.stderr
    assert not any("instance launch" in call for call in run.calls())


def test_retries_only_while_out_of_capacity(run):
    result = run("--max-attempts", "5", FAKE_BUSY="2", FAKE_BOOT="47")
    assert result.returncode == 0, result.stderr
    assert "created ca-mode-a1" in result.stdout and "on attempt 3" in result.stdout
    assert result.stdout.count("no capacity yet") == 2


def test_gives_up_after_max_attempts(run):
    result = run("--max-attempts", "2", FAKE_BUSY="9")
    assert result.returncode == 1 and "no capacity after 2 attempts" in result.stderr


def test_stops_on_any_other_error(run):
    result = run(FAKE_ERROR='ServiceError: {"code": "LimitExceeded"}')
    assert result.returncode == 1 and "retrying will not fix" in result.stderr
    assert sum("instance launch" in call for call in run.calls()) == 1
