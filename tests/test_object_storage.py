"""Object storage for snapshots and reports (#65).

Runs the whole vitals_report role (tests/fixtures/object_storage.yml) against
an S3 server that moto runs on 127.0.0.1, through the real amazon.aws modules.

Every run gets an inventory directory of its own, and that directory is all
the local state a control node has: snapshots, reports and archives all land
under it. A run in a fresh directory is therefore a run on a fresh pipeline
runner, and the only way anything gets from one run to the next is through the
bucket. That is the property the issue asks for: a baseline taken in one
pipeline run is there for the postcheck in another.

The runs are slow (each is a full ansible-playbook of the report role), so
independent ones start together and the tests only read their outcomes.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import boto3
import pytest
from moto.server import ThreadedMotoServer

from test_templates import REPO_ROOT, _ansible_playbook_bin, _base_env

PLAYBOOK = REPO_ROOT / "tests" / "fixtures" / "object_storage.yml"
GOLDEN_RESULT = REPO_ROOT / "tests" / "golden" / "rocky_healthy.json"
BUCKET = "linux-vitals-evidence"
PREFIX = "lv/evidence"
CREDENTIALS = {"aws_access_key_id": "testing", "aws_secret_access_key": "testing"}


def _result(name: str, *, failing: bool) -> dict:
    result = json.loads(GOLDEN_RESULT.read_text(encoding="utf-8"))
    result["hostname"] = name
    if failing:
        result["final_status"] = "Fail"
        result["findings"] = [
            {"id": "ram_critical", "message": "RAM usage is critical", "severity": "critical"}
        ]
    else:
        result["final_status"] = "Pass"
        result["findings"] = []
    return result


@dataclass
class Run:
    returncode: int
    output: str
    inventory_dir: Path

    def report(self) -> dict:
        path = self.inventory_dir / "reports" / "linux_vitals_report.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def local_snapshots(self, maintenance_id: str) -> list[str]:
        root = self.inventory_dir / "reports" / "snapshots" / maintenance_id
        return sorted(str(path.relative_to(root)) for path in root.rglob("*") if path.is_file())


class Fleet:
    """Starts playbook runs, each in an inventory directory of its own."""

    def __init__(self, base: Path, endpoint: str) -> None:
        self.base = base
        self.endpoint = endpoint
        self.started: dict[str, tuple[subprocess.Popen[str], Path]] = {}

    def start(self, name: str, hosts: dict[str, dict], **extra_vars: object) -> None:
        inventory_dir = self.base / name
        inventory_dir.mkdir(parents=True)
        controller = {"ansible_connection": "local", "ansible_python_interpreter": sys.executable}
        inventory = {
            "all": {
                # Delegated tasks run here, so amazon.aws gets this Python and
                # its boto3, not whatever interpreter discovery would find.
                "hosts": {"localhost": controller},
                "children": {
                    "storage_fleet": {
                        "hosts": {
                            host: {**controller, "fixture_result": result}
                            for host, result in hosts.items()
                        }
                    }
                },
            }
        }
        (inventory_dir / "hosts.yml").write_text(json.dumps(inventory), encoding="utf-8")
        variables = {
            "linux_vitals_storage_enabled": True,
            "linux_vitals_storage_bucket": BUCKET,
            "linux_vitals_storage_prefix": f"/{PREFIX}/",
            "linux_vitals_storage_endpoint_url": self.endpoint,
            "linux_vitals_storage_region": "us-east-1",
            **extra_vars,
        }
        env = _base_env(inventory_dir)
        for name_ in list(env):
            if name_.startswith("AWS_"):
                del env[name_]
        env.update(
            AWS_ACCESS_KEY_ID="testing",
            AWS_SECRET_ACCESS_KEY="testing",
            # Never fall through to a real profile or the instance metadata
            # service on a developer's machine or a cloud runner.
            AWS_CONFIG_FILE=os.devnull,
            AWS_SHARED_CREDENTIALS_FILE=os.devnull,
            AWS_EC2_METADATA_DISABLED="true",
        )
        process = subprocess.Popen(
            [
                _ansible_playbook_bin(),
                "-i",
                str(inventory_dir / "hosts.yml"),
                str(PLAYBOOK),
                "-e",
                json.dumps(variables),
            ],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.started[name] = (process, inventory_dir)

    def wait(self) -> dict[str, Run]:
        finished = {}
        for name, (process, inventory_dir) in self.started.items():
            output, _ = process.communicate(timeout=900)
            finished[name] = Run(process.returncode, output, inventory_dir)
        self.started = {}
        return finished


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def s3(tmp_path_factory: pytest.TempPathFactory):
    port = _free_port()
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=port, verbose=False)
    server.start()
    endpoint = f"http://127.0.0.1:{port}"
    client = boto3.client("s3", endpoint_url=endpoint, region_name="us-east-1", **CREDENTIALS)
    client.create_bucket(Bucket=BUCKET)
    try:
        yield endpoint, client
    finally:
        server.stop()


def _keys(client, prefix: str = "") -> list[str]:
    pages = client.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=prefix)
    return sorted(item["Key"] for page in pages for item in page.get("Contents", []))


@pytest.fixture(scope="module")
def runs(s3, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Run]:
    endpoint, client = s3
    fleet = Fleet(tmp_path_factory.mktemp("control-nodes"), endpoint)

    # Keys no run of this collection would write, beside one it would. Only
    # the baseline of a host in the play, and only well-formed manifests, may
    # be fetched.
    stray = {
        f"{PREFIX}/snapshots/w-stray/baseline/web-01.json": json.dumps(
            {**_result("web-01", failing=False), "captured_at": "2026-12-05T00:00:00Z"}
        ),
        f"{PREFIX}/snapshots/w-stray/baseline/stranger.json": "{}",
        f"{PREFIX}/snapshots/w-stray/baseline/notes.txt": "not a snapshot",
        f"{PREFIX}/snapshots/w-stray/postcheck/.shards/bad name.json": "{}",
        f"{PREFIX}/snapshots/w-stray/postcheck/.shards/nested/inner.json": "{}",
        f"{PREFIX}/snapshots/w-stray/postcheck/.shards/.hidden.json": "{}",
        f"{PREFIX}/snapshots/w-stray-other/baseline/web-01.json": "{}",
    }
    for key, body in stray.items():
        client.put_object(Bucket=BUCKET, Key=key, Body=body.encode())

    # First wave: everything that depends on nothing else.
    fleet.start(
        "baseline",
        {"web-01": _result("web-01", failing=False), "web-02": _result("web-02", failing=True)},
        linux_vitals_phase="baseline",
        linux_vitals_maintenance_id="w-window",
        linux_vitals_archive_timestamp="20261205T010000Z",
    )
    fleet.start(
        "shard-recorded",
        {"web-01": _result("web-01", failing=False), "web-02": _result("web-02", failing=False)},
        linux_vitals_phase="baseline",
        linux_vitals_maintenance_id="w-shards",
        linux_vitals_snapshot_shard="east",
        linux_vitals_storage_upload_reports=False,
    )
    fleet.start(
        "stray",
        {"web-01": _result("web-01", failing=False)},
        linux_vitals_phase="postcheck",
        linux_vitals_maintenance_id="w-stray",
        linux_vitals_storage_upload_reports=False,
    )
    fleet.start(
        "missing-bucket",
        {"web-01": _result("web-01", failing=False)},
        linux_vitals_storage_bucket="no-such-bucket-here",
    )
    fleet.start(
        "no-bucket",
        {"web-01": _result("web-01", failing=False)},
        linux_vitals_storage_bucket="",
    )
    finished = fleet.wait()

    # Second wave: fresh control nodes that only have the bucket to go on.
    fleet.start(
        "postcheck",
        {"web-01": _result("web-01", failing=True), "web-02": _result("web-02", failing=False)},
        linux_vitals_phase="postcheck",
        linux_vitals_maintenance_id="w-window",
        linux_vitals_archive_timestamp="20261205T050000Z",
        linux_vitals_archive_json_reports=True,
    )
    fleet.start(
        "shard-conflict",
        {"web-01": _result("web-01", failing=False), "web-03": _result("web-03", failing=False)},
        linux_vitals_phase="baseline",
        linux_vitals_maintenance_id="w-shards",
        linux_vitals_snapshot_shard="east",
        linux_vitals_storage_upload_reports=False,
    )
    finished.update(fleet.wait())
    return finished


def _host(report: dict, name: str) -> dict:
    return next(host for host in report["hosts"] if host["hostname"] == name)


def test_the_baseline_run_stores_snapshots_manifest_and_reports(runs, s3) -> None:
    _, client = s3
    assert runs["baseline"].returncode == 0, runs["baseline"].output[-3000:]
    stored = _keys(client, f"{PREFIX}/snapshots/w-window/baseline/")
    assert stored == [
        f"{PREFIX}/snapshots/w-window/baseline/.shards/default.json",
        f"{PREFIX}/snapshots/w-window/baseline/web-01.json",
        f"{PREFIX}/snapshots/w-window/baseline/web-02.json",
    ]
    reports = _keys(client, f"{PREFIX}/reports/")
    assert f"{PREFIX}/reports/linux_vitals_report-20261205T010000Z.html" in reports
    assert f"{PREFIX}/reports/linux_vitals_report-20261205T010000Z.json" in reports
    snapshot = json.loads(
        client.get_object(Bucket=BUCKET, Key=f"{PREFIX}/snapshots/w-window/baseline/web-02.json")["Body"].read()
    )
    assert snapshot["final_status"] == "Fail"
    assert snapshot["captured_at"]


def test_a_postcheck_on_a_fresh_control_node_compares_against_the_stored_baseline(runs) -> None:
    run = runs["postcheck"]
    assert run.returncode == 0, run.output[-3000:]
    report = run.report()
    assert report["summary"]["comparison_active"] is True
    assert report["summary"]["regressed_count"] == 1
    web01 = _host(report, "web-01")["comparison"]
    assert web01["baseline_available"] is True
    assert (web01["status_before"], web01["status_after"]) == ("Pass", "Fail")
    web02 = _host(report, "web-02")["comparison"]
    assert (web02["status_before"], web02["status_after"]) == ("Fail", "Pass")


def test_the_postcheck_stores_its_own_phase_and_archived_reports(runs, s3) -> None:
    _, client = s3
    assert _keys(client, f"{PREFIX}/snapshots/w-window/postcheck/") == [
        f"{PREFIX}/snapshots/w-window/postcheck/.shards/default.json",
        f"{PREFIX}/snapshots/w-window/postcheck/web-01.json",
        f"{PREFIX}/snapshots/w-window/postcheck/web-02.json",
    ]
    reports = _keys(client, f"{PREFIX}/reports/")
    # Each run adds its own pair; the postcheck replaced nothing the baseline
    # stored.
    for stamp in ("20261205T010000Z", "20261205T050000Z"):
        assert f"{PREFIX}/reports/linux_vitals_report-{stamp}.html" in reports
        assert f"{PREFIX}/reports/linux_vitals_report-{stamp}.json" in reports
    stored = json.loads(
        client.get_object(Bucket=BUCKET, Key=f"{PREFIX}/reports/linux_vitals_report-20261205T050000Z.json")[
            "Body"
        ].read()
    )
    assert stored["maintenance"]["phase"] == "postcheck"


def test_the_postcheck_fetched_only_what_it_reads(runs) -> None:
    assert runs["postcheck"].local_snapshots("w-window") == [
        "baseline/web-01.json",
        "baseline/web-02.json",
        "postcheck/.shards/default.json",
        "postcheck/web-01.json",
        "postcheck/web-02.json",
    ]


def test_a_shard_recorded_on_one_control_node_is_enforced_on_another(runs) -> None:
    assert runs["shard-recorded"].returncode == 0, runs["shard-recorded"].output[-3000:]
    run = runs["shard-conflict"]
    assert run.returncode != 0
    assert "Snapshot shard 'east'" in run.output
    assert "web-03" in run.output


def test_the_refused_shard_left_the_stored_manifest_and_snapshots_alone(runs, s3) -> None:
    _, client = s3
    assert _keys(client, f"{PREFIX}/snapshots/w-shards/") == [
        f"{PREFIX}/snapshots/w-shards/baseline/.shards/east.json",
        f"{PREFIX}/snapshots/w-shards/baseline/web-01.json",
        f"{PREFIX}/snapshots/w-shards/baseline/web-02.json",
    ]
    manifest = json.loads(
        client.get_object(Bucket=BUCKET, Key=f"{PREFIX}/snapshots/w-shards/baseline/.shards/east.json")[
            "Body"
        ].read()
    )
    assert manifest["hosts"] == ["web-01", "web-02"]


def test_keys_this_collection_would_not_write_are_never_fetched(runs) -> None:
    run = runs["stray"]
    assert run.returncode == 0, run.output[-3000:]
    assert run.local_snapshots("w-stray") == [
        "baseline/web-01.json",
        "postcheck/.shards/default.json",
        "postcheck/web-01.json",
    ]
    assert _host(run.report(), "web-01")["comparison"]["baseline_available"] is True


def test_a_failed_upload_fails_the_run_after_the_reports_are_written(runs) -> None:
    run = runs["missing-bucket"]
    assert run.returncode != 0
    assert "Object storage did not take" in run.output
    assert "no-such-bucket-here" in run.output
    assert (run.inventory_dir / "reports" / "linux_vitals_report.html").is_file()
    assert run.report()["summary"]["servers_checked"] == 1


def test_storage_switched_on_without_a_bucket_fails_before_any_report(runs) -> None:
    run = runs["no-bucket"]
    assert run.returncode != 0
    assert "linux_vitals_storage_bucket must name a bucket" in run.output
    assert not (run.inventory_dir / "reports" / "linux_vitals_report.html").exists()
