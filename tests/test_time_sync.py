"""Time synchronisation state and offset (#83).

`time_sync_absent` and `time_sync_inactive` check that a daemon is running.
This checks what it says: `time_unsynchronised` when it reports no selected
source, `time_offset_high` when the offset crosses a threshold, and
`time_unsynchronised` as `unknown` when no tool could answer (#62).

The probe script runs as written, under `sh -c`, against stand-in `chronyc`,
`ntpq` and `timedatectl` binaries on a PATH holding nothing else. The facts
and findings tasks run through ansible-playbook over seeded probe output. The
golden fixtures (`tests/fixtures/state/time_sync_*.yml`) cover whole hosts;
these pin the edges: which tool is asked, the units and sign of the offset,
inclusive thresholds, and every way a query can fail.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from scan_tasks import discovery_tasks, scan_task
from test_discovery_facts import _run_playbook
from test_templates import PLAYBOOK, REPO_ROOT, _ansible_playbook_bin, _base_env

PROBE_TASK = "Collect time synchronisation state"
FACT_TASK = "Evaluate time synchronisation state and offset"
FINDINGS_TASK = "Build the time synchronisation findings"
SCAN_DEFAULTS = yaml.safe_load(
    (REPO_ROOT / "roles" / "vitals_scan" / "defaults" / "main.yml").read_text(encoding="utf-8")
)
THRESHOLDS = {
    key: value for key, value in SCAN_DEFAULTS.items() if key.startswith("linux_vitals_time_offset_")
}

CHRONY_SYNCED = """\
Reference ID    : C0A80A01 (10.0.0.1)
Stratum         : 3
Ref time (UTC)  : Sat Sep 26 13:58:40 2026
System time     : 0.000012345 seconds slow of NTP time
Last offset     : -0.000004211 seconds
RMS offset      : 0.000020113 seconds
Frequency       : 12.457 ppm fast
Residual freq   : -0.001 ppm
Skew            : 0.018 ppm
Root delay      : 0.001234567 seconds
Root dispersion : 0.000456789 seconds
Update interval : 64.3 seconds
Leap status     : Normal"""

CHRONY_UNSYNCED = """\
Reference ID    : 00000000 ()
Stratum         : 0
Ref time (UTC)  : Thu Jan 01 00:00:00 1970
System time     : 0.000000000 seconds fast of NTP time
Last offset     : +0.000000000 seconds
RMS offset      : 0.000000000 seconds
Frequency       : 0.000 ppm slow
Residual freq   : +0.000 ppm
Skew            : 0.000 ppm
Root delay      : 1.000000000 seconds
Root dispersion : 1.000000000 seconds
Update interval : 0.0 seconds
Leap status     : Not synchronised"""

# ntpq's separator row is 78 "=" characters. It is built rather than written
# out, because a line of them reads as a merge conflict marker to some tools.
NTPQ_HEADER = (
    "     remote           refid      st t when poll reach   delay   offset  jitter\n"
    + "=" * 78
)
NTPQ_SELECTED = NTPQ_HEADER + """
*192.0.2.10      .GPS.            1 u   33   64  377    0.512   -0.143   0.021
+192.0.2.11      192.0.2.10       2 u   12   64  377    0.611    0.087   0.034"""
NTPQ_NO_PEER = NTPQ_HEADER + """
 192.0.2.10      .INIT.          16 u    -   64    0    0.000    0.000   0.000
 192.0.2.11      .INIT.          16 u    -   64    0    0.000    0.000   0.000"""


# ---------------------------------------------------------------------------
# the probe script
# ---------------------------------------------------------------------------

def _argv() -> list[str]:
    return scan_task(PROBE_TASK)["ansible.builtin.command"]["argv"]


def _stub(bin_dir: Path, name: str, output: str, rc: int = 0, stderr: str = "") -> None:
    out = bin_dir / f"{name}.out"
    err = bin_dir / f"{name}.err"
    out.write_text(output + "\n" if output else "", encoding="utf-8")
    err.write_text(stderr + "\n" if stderr else "", encoding="utf-8")
    stub = bin_dir / name
    stub.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" > '{bin_dir / (name + '.args')}'\n"
        f"cat '{out}'\ncat '{err}' >&2\nexit {rc}\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)


def _probe(bin_dir: Path, service: str) -> tuple[dict[str, str], list[str]]:
    # PATH holds the stubs, plus `cat` for them, and nothing else, so a real
    # chronyc on the test machine is never found by accident.
    tools = bin_dir.parent / "tools"
    if not tools.exists():
        tools.mkdir()
        (tools / "cat").symlink_to(shutil.which("cat"))
    argv = _argv()
    run = subprocess.run(
        [shutil.which("sh"), "-c", argv[2], argv[3], service],
        capture_output=True, text=True, check=False, timeout=30,
        env={"LC_ALL": "C", "PATH": f"{bin_dir}:{tools}"},
    )
    assert run.returncode == 0, run.stderr
    lines = run.stdout.splitlines()
    head = dict(line.split("=", 1) for line in lines[:2])
    return head, lines[2:]


@pytest.fixture
def bin_dir(tmp_path: Path) -> Path:
    path = tmp_path / "bin"
    path.mkdir()
    return path


def test_the_probe_runs_read_only_queries_in_the_c_locale() -> None:
    task = scan_task(PROBE_TASK)
    assert task["environment"] == {"LC_ALL": "C"}
    assert task["changed_when"] is False
    assert task["failed_when"] is False
    script = _argv()[2]
    assert "/dev/null 2>" not in script and "2>/dev/null" not in script
    for query in ("chronyc -n tracking", "ntpq -pn", "timedatectl show -p NTPSynchronized"):
        assert query in script
    # The resolved unit is a positional parameter, never pasted into the script.
    assert "{{" not in script
    assert "linux_vitals_time_sync_service" in _argv()[4]


def test_the_probe_is_a_discovery_probe() -> None:
    names = [task.get("name") for task in discovery_tasks()]
    assert names.index(PROBE_TASK) < names.index(FACT_TASK)
    assert scan_task(PROBE_TASK)["tags"] == ["discovery"]
    assert scan_task(FACT_TASK)["tags"] == ["discovery"]


@pytest.mark.parametrize(
    ("service", "expected"),
    [
        ("chronyd.service", "chronyc"),
        ("chrony.service", "chronyc"),
        ("ntpd.service", "ntpq"),
        ("ntp.service", "ntpq"),
        ("systemd-timesyncd.service", "timedatectl"),
    ],
)
def test_the_probe_asks_the_tool_of_the_running_daemon(bin_dir: Path, service: str, expected: str) -> None:
    _stub(bin_dir, "chronyc", CHRONY_SYNCED)
    _stub(bin_dir, "ntpq", NTPQ_SELECTED)
    _stub(bin_dir, "timedatectl", "NTPSynchronized=yes")
    head, _ = _probe(bin_dir, service)
    assert head == {"source": expected, "exit": "0"}


def test_the_probe_passes_the_documented_arguments(bin_dir: Path) -> None:
    for name in ("chronyc", "ntpq", "timedatectl"):
        _stub(bin_dir, name, "x")
    for service in ("chronyd.service", "ntpd.service", "systemd-timesyncd.service"):
        _probe(bin_dir, service)
    assert (bin_dir / "chronyc.args").read_text().strip() == "-n tracking"
    assert (bin_dir / "ntpq.args").read_text().strip() == "-pn"
    assert (bin_dir / "timedatectl.args").read_text().strip() == "show -p NTPSynchronized"


def test_the_probe_prints_the_tool_output_verbatim(bin_dir: Path) -> None:
    _stub(bin_dir, "chronyc", CHRONY_SYNCED)
    _, body = _probe(bin_dir, "chronyd.service")
    assert body == CHRONY_SYNCED.splitlines()


def test_without_a_known_daemon_every_tool_is_tried_in_order(bin_dir: Path) -> None:
    _stub(bin_dir, "ntpq", NTPQ_SELECTED)
    _stub(bin_dir, "timedatectl", "NTPSynchronized=yes")
    assert _probe(bin_dir, "absent")[0]["source"] == "ntpq"


def test_a_missing_daemon_tool_falls_back_to_timedatectl(bin_dir: Path) -> None:
    _stub(bin_dir, "timedatectl", "NTPSynchronized=yes")
    assert _probe(bin_dir, "chronyd.service")[0]["source"] == "timedatectl"
    assert _probe(bin_dir, "ntpd.service")[0]["source"] == "timedatectl"


def test_a_failing_tool_is_reported_with_its_exit_code_and_stderr(bin_dir: Path) -> None:
    # Not a fallback: chronyc is the tool for chronyd, and it failing says
    # something about chronyd that timedatectl's kernel flag would hide.
    _stub(bin_dir, "chronyc", "", rc=1, stderr="506 Cannot talk to daemon")
    _stub(bin_dir, "timedatectl", "NTPSynchronized=yes")
    head, body = _probe(bin_dir, "chronyd.service")
    assert head == {"source": "chronyc", "exit": "1"}
    assert body == ["506 Cannot talk to daemon"]


def test_no_tool_at_all_says_which_were_looked_for(bin_dir: Path) -> None:
    head, body = _probe(bin_dir, "chronyd.service")
    assert head == {"source": "none", "exit": ""}
    assert body == ["no time synchronisation query tool is installed (looked for chronyc, timedatectl)"]


# ---------------------------------------------------------------------------
# time_sync_facts.yml and time_sync_findings.yml
# ---------------------------------------------------------------------------

def _registered(source: str, output: str, exit_code: int = 0) -> dict:
    lines = [f"source={source}", f"exit={exit_code}", *output.splitlines()]
    return {"rc": 0, "stdout": "\n".join(lines), "stdout_lines": lines, "stderr": ""}


def _evaluate(tmp_path: Path, probe: dict, state: str = "running", **overrides) -> dict:
    seeded = {
        "linux_vitals_time_sync_cmd": probe,
        "linux_vitals_service_status": {"time_sync": {"service_name": "chronyd.service", "state": state}},
        **THRESHOLDS,
        **overrides,
    }
    tasks = [{"name": "Seed the probe", "ansible.builtin.set_fact": seeded}]
    tasks += [{key: value for key, value in scan_task(name).items() if key != "tags"}
              for name in (FACT_TASK, FINDINGS_TASK)]
    tasks.append({
        "name": "Write the result for assertion",
        "ansible.builtin.copy": {
            "content": "{{ linux_vitals_time_sync | combine({'findings': linux_vitals_time_sync_findings}) | to_nice_json }}\n",
            "dest": "{{ output_dir }}/discovery_fact.json",
            "mode": "0644",
        },
    })
    return _run_playbook(tmp_path, tasks)


def test_the_offset_defaults_are_conservative_integers_in_milliseconds() -> None:
    assert THRESHOLDS == {
        "linux_vitals_time_offset_warning_ms": 100,
        "linux_vitals_time_offset_critical_ms": 1000,
    }


def test_a_synchronised_chrony_reports_its_offset_in_milliseconds(tmp_path: Path) -> None:
    result = _evaluate(tmp_path, _registered("chronyc", CHRONY_SYNCED))
    assert result["synchronised"] is True
    assert result["source"] == "chronyc"
    # 0.000012345 s slow: the local clock is 0.012 ms behind the reference.
    assert result["offset_ms"] == -0.012
    assert result["offset_status"] == "OK"
    assert result["reason"] == ""
    assert result["findings"] == []


def test_a_fast_clock_is_a_positive_offset(tmp_path: Path) -> None:
    output = CHRONY_SYNCED.replace("0.000012345 seconds slow", "0.250000000 seconds fast")
    result = _evaluate(tmp_path, _registered("chronyc", output))
    assert result["offset_ms"] == 250.0


def test_an_unsynchronised_chrony_raises_time_unsynchronised(tmp_path: Path) -> None:
    result = _evaluate(tmp_path, _registered("chronyc", CHRONY_UNSYNCED))
    assert result["synchronised"] is False
    assert result["source"] == "chronyc"
    # No reference, so no offset from one: null, never 0.
    assert result["offset_ms"] is None
    assert result["findings"] == [{
        "id": "time_unsynchronised",
        "message": "chronyc reports the clock is not synchronised (Leap status: Not synchronised)",
    }]


@pytest.mark.parametrize(
    ("seconds", "status", "severity"),
    [
        ("0.099999000", "OK", None),
        ("0.100000000", "Warning", "warning"),
        ("0.999999000", "Warning", "warning"),
        ("1.000000000", "Critical", "critical"),
    ],
)
def test_offset_thresholds_are_inclusive_on_the_absolute_offset(
    tmp_path: Path, seconds: str, status: str, severity: str | None
) -> None:
    output = CHRONY_SYNCED.replace("0.000012345 seconds slow", f"{seconds} seconds slow")
    result = _evaluate(tmp_path, _registered("chronyc", output))
    assert result["offset_status"] == status
    if severity is None:
        assert result["findings"] == []
    else:
        [finding] = result["findings"]
        assert finding["id"] == "time_offset_high"
        assert finding["severity"] == severity
        assert "behind its reference (chronyc)" in finding["message"]


def test_thresholds_are_configurable(tmp_path: Path) -> None:
    result = _evaluate(
        tmp_path, _registered("chronyc", CHRONY_SYNCED),
        linux_vitals_time_offset_warning_ms=0, linux_vitals_time_offset_critical_ms=5,
    )
    assert result["offset_status"] == "Warning"


def test_ntpq_reads_the_selected_peer_and_its_offset(tmp_path: Path) -> None:
    result = _evaluate(tmp_path, _registered("ntpq", NTPQ_SELECTED))
    assert result["synchronised"] is True
    assert result["source"] == "ntpq"
    # ntpq's offset is the peer relative to this host: -0.143 ms means the
    # peer is behind, so the local clock is 0.143 ms ahead.
    assert result["offset_ms"] == 0.143
    assert result["detail"] == "selected peer 192.0.2.10"


def test_ntpq_reads_a_peer_wrapped_onto_two_lines(tmp_path: Path) -> None:
    # ntpq prints a remote longer than its column on its own line.
    output = NTPQ_HEADER + (
        "\n*2001:db8::10:1:2:3\n"
        "                 .GPS.            1 u   33   64  377    0.512  -12.500   0.021"
    )
    result = _evaluate(tmp_path, _registered("ntpq", output))
    assert result["offset_ms"] == 12.5
    assert result["detail"] == "selected peer 2001:db8::10:1:2:3"


def test_ntpq_without_a_selected_peer_is_unsynchronised(tmp_path: Path) -> None:
    result = _evaluate(tmp_path, _registered("ntpq", NTPQ_NO_PEER))
    assert result["synchronised"] is False
    assert result["offset_ms"] is None
    assert [f["message"] for f in result["findings"]] == [
        "ntpq reports the clock is not synchronised (no peer is selected)"
    ]


@pytest.mark.parametrize(("flag", "synchronised"), [("yes", True), ("no", False)])
def test_timedatectl_reports_the_flag_but_no_offset(tmp_path: Path, flag: str, synchronised: bool) -> None:
    result = _evaluate(tmp_path, _registered("timedatectl", f"NTPSynchronized={flag}"))
    assert result["synchronised"] is synchronised
    assert result["source"] == "timedatectl"
    assert result["offset_ms"] is None
    assert result["offset_status"] == "Not measured"
    expected = [] if synchronised else ["time_unsynchronised"]
    assert [f["id"] for f in result["findings"]] == expected


@pytest.mark.parametrize(
    ("probe", "reason"),
    [
        (_registered("chronyc", "506 Cannot talk to daemon", exit_code=1),
         "chronyc exited 1: 506 Cannot talk to daemon"),
        (_registered("ntpq", "ntpq: read: Connection refused", exit_code=1),
         "ntpq exited 1: ntpq: read: Connection refused"),
        (_registered("timedatectl", "Failed to connect to bus: No such file or directory", exit_code=1),
         "timedatectl exited 1: Failed to connect to bus: No such file or directory"),
        (_registered("chronyc", "501 Not authorised"),
         "could not parse the chronyc output: 501 Not authorised"),
        (_registered("ntpq", "localhost: timed out, nothing received"),
         "could not parse the ntpq output: localhost: timed out, nothing received"),
        (_registered("timedatectl", "Unknown operation show."),
         "could not parse the timedatectl output: Unknown operation show."),
        ({"rc": 0, "stdout": "source=none\nexit=\nno time synchronisation query tool is installed (looked for chronyc, timedatectl)",
          "stdout_lines": ["source=none", "exit=",
                           "no time synchronisation query tool is installed (looked for chronyc, timedatectl)"],
          "stderr": ""},
         "no time synchronisation query tool is installed (looked for chronyc, timedatectl)"),
        ({"rc": 126, "stdout": "", "stdout_lines": [], "stderr": "sh: permission denied"},
         "the time synchronisation probe exited 126: sh: permission denied"),
        ({"changed": False, "skipped": True},
         "the time synchronisation probe did not run"),
    ],
)
def test_a_query_that_cannot_answer_is_unknown_never_synchronised(tmp_path: Path, probe: dict, reason: str) -> None:
    result = _evaluate(tmp_path, probe)
    assert result["synchronised"] is False
    assert result["source"] == "unavailable"
    assert result["offset_ms"] is None
    assert result["reason"] == reason
    assert result["findings"] == [{
        "id": "time_unsynchronised",
        "message": "Time synchronisation state could not be read",
        "status": "unknown",
        "reason": reason,
    }]


@pytest.mark.parametrize("state", ["stopped", "missing"])
def test_a_daemon_that_is_not_running_is_left_to_the_liveness_findings(tmp_path: Path, state: str) -> None:
    # time_sync_absent or time_sync_inactive already fails the host; a second
    # finding for the same stopped daemon would only repeat it.
    result = _evaluate(tmp_path, _registered("chronyc", "506 Cannot talk to daemon", exit_code=1), state=state)
    assert result["findings"] == []
    assert result["synchronised"] is False


# ---------------------------------------------------------------------------
# the JSON report
# ---------------------------------------------------------------------------

def _render_report(tmp_path: Path, **fields) -> dict:
    fixture_vars = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))[0]["vars"]
    result = {**fixture_vars["fixture_linux_vitals_result"], **fields}
    extra_vars = tmp_path / "time_sync_case.json"
    extra_vars.write_text(json.dumps({"fixture_linux_vitals_result": result}), encoding="utf-8")
    subprocess.run(
        [_ansible_playbook_bin(), str(PLAYBOOK), "-e", f"@{extra_vars}"],
        check=True, cwd=REPO_ROOT, env=_base_env(tmp_path),
    )
    return json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"time_sync_synchronised": True, "time_offset_ms": -0.012, "time_sync_source": "chronyc"},
         {"synchronised": True, "offset_ms": -0.012, "source": "chronyc"}),
        ({"time_sync_synchronised": False, "time_offset_ms": None, "time_sync_source": "unavailable"},
         {"synchronised": False, "offset_ms": None, "source": "unavailable"}),
        # ansible-core 2.16 stores scalars as strings.
        ({"time_sync_synchronised": "True", "time_offset_ms": "250.312", "time_sync_source": "ntpq"},
         {"synchronised": True, "offset_ms": 250.312, "source": "ntpq"}),
        # A result built before #83 has none of the fields.
        ({}, {"synchronised": False, "offset_ms": None, "source": "unavailable"}),
    ],
)
def test_the_json_report_carries_time_sync_per_host(tmp_path: Path, fields: dict, expected: dict) -> None:
    report = _render_report(tmp_path, **fields)
    assert report["schema_version"] == "2.5"
    assert report["hosts"][0]["time_sync"] == expected
