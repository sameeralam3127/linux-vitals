"""Pending package updates (#82).

`security_updates_pending` fires when security updates are pending,
`updates_pending` (opt-in) when any are, and `security_updates_pending` is
`unknown` whenever nothing trustworthy could be counted: no cached metadata,
metadata too old, a failed query, no package manager (#62).

The probe script runs as written, under `sh -c`, against stand-in `apt-get`,
`dnf5`, `dnf`, `yum` and `zypper` binaries on a PATH holding only them and the
basic tools the script calls. Its cache paths are rewritten into a temporary
root, the way tests/test_reboot_detection.py runs the bootloader probe. The
facts and findings tasks run through ansible-playbook over seeded probe
output. The golden fixtures (`tests/fixtures/state/updates_*.yml`) cover whole
hosts; these pin the per-family parsing and every way a count can fail.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

from scan_tasks import discovery_tasks, scan_task
from test_discovery_facts import _run_playbook
from test_templates import PLAYBOOK, REPO_ROOT, _ansible_playbook_bin, _base_env

PROBE_TASK = "Collect pending package updates"
FACT_TASK = "Evaluate pending package updates"
FINDINGS_TASK = "Build the pending-update findings"
SCAN_DEFAULTS = yaml.safe_load(
    (REPO_ROOT / "roles" / "vitals_scan" / "defaults" / "main.yml").read_text(encoding="utf-8")
)
SETTINGS = {
    key: SCAN_DEFAULTS[key]
    for key in (
        "linux_vitals_security_updates_threshold",
        "linux_vitals_updates_pending_enabled",
        "linux_vitals_updates_pending_threshold",
        "linux_vitals_package_metadata_max_age_days",
    )
}
ROOTED = re.compile(r"(?<![\w.])/(var/(?:lib/apt|cache)/)")

APT_SIMULATION = """\
NOTE: This is only a simulation!
Reading package lists...
Inst libssl3t64 [3.0.13-0ubuntu3.4] (3.0.13-0ubuntu3.5 Ubuntu:24.04/noble-updates, Ubuntu:24.04/noble-security [amd64])
Inst libsecurity-tools [1.0-1] (1.0-2 Ubuntu:24.04/noble-updates [amd64])
Inst tzdata [2024a-3ubuntu1.1] (2024b-0ubuntu0.24.04 Ubuntu:24.04/noble-updates [all])
Conf libssl3t64 (3.0.13-0ubuntu3.5 Ubuntu:24.04/noble-updates, Ubuntu:24.04/noble-security [amd64])"""
DNF_CHECK_UPDATE = """\
openssl.x86_64                1:3.0.7-27.el9          baseos
kernel-core.x86_64            5.14.0-427.13.1.el9_4   baseos
Security: kernel-core-5.14.0-427.13.1.el9_4.x86_64 is an installed security update
Obsoleting Packages
grub2-tools.x86_64            1:2.06-80.el9           baseos
    grub2-tools.x86_64        1:2.06-77.el9           @baseos"""
DNF_UPDATEINFO = """\
RHSA-2024:2264 Important/Sec. openssl-1:3.0.7-27.el9.x86_64
RHSA-2024:2779 Important/Sec. openssl-1:3.0.7-27.el9.x86_64
RHSA-2024:2758 Moderate/Sec.  kernel-core-5.14.0-427.13.1.el9_4.x86_64
RHBA-2024:2200 bugfix         tzdata-2024a-1.el9.noarch"""
DNF5_CHECK_UPGRADE = """\
curl.x86_64                     8.6.0-10.fc40          updates
libcurl.x86_64                  8.6.0-10.fc40          updates
vim-minimal.x86_64              2:9.1.393-1.fc40       updates"""
DNF5_ADVISORIES = """\
Name                  Type        Severity  Package                      Issued
FEDORA-2024-5c1c6e3a  security    Important curl-8.6.0-10.fc40.x86_64    2024-09-12 01:23:45
FEDORA-2024-5c1c6e3a  security    Important libcurl-8.6.0-10.fc40.x86_64 2024-09-12 01:23:45
FEDORA-2024-9a8b7c6d  bugfix      None      vim-minimal-2:9.1.393-1.fc40.x86_64 2024-09-10 08:00:00"""
ZYPPER_LIST_UPDATES = """\
S | Repository      | Name    | Current Version | Available Version | Arch
--+-----------------+---------+-----------------+-------------------+-------
v | repo-sle-update | openssl | 3.1.4-150600.5  | 3.1.4-150600.7    | x86_64
v | repo-sle-update | curl    | 8.6.0-150600.4  | 8.6.0-150600.6    | x86_64"""
ZYPPER_LIST_PATCHES = """\
Repository      | Name                    | Category | Severity  | Interactive | Status | Summary
----------------+-------------------------+----------+-----------+-------------+--------+--------
repo-sle-update | openSUSE-SLE-15.6-2024-1 | security | important | ---         | needed | Security update for openssl"""


# ---------------------------------------------------------------------------
# The probe script, against stand-in package managers
# ---------------------------------------------------------------------------

@pytest.fixture
def host(tmp_path: Path) -> Path:
    """A temporary root: bin/ for stub tools, tools/ for the basics, var/ for caches."""
    (tmp_path / "bin").mkdir()
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("cat", "date", "sed", "cut", "awk", "grep"):
        (tools / name).symlink_to(shutil.which(name))
    # GNU `stat -c %Y -- FILE`, which the probe uses on Linux, everywhere.
    shim = tools / "stat"
    shim.write_text(
        f"#!/bin/sh\nexec '{sys.executable}' -c "
        "'import os, sys; print(int(os.stat(sys.argv[-1]).st_mtime))' \"$@\"\n",
        encoding="utf-8",
    )
    shim.chmod(0o755)
    return tmp_path


def _stub(host: Path, name: str, *calls: tuple[str, str, int]) -> None:
    """A stand-in tool: each (args-substring, output, rc) answers the call whose
    arguments contain the substring. Every call's arguments are logged."""
    stub = host / "bin" / name
    branches = "".join(
        f"  *'{needle}'*) cat '{_text(host, name, i, output)}'; exit {rc} ;;\n"
        for i, (needle, output, rc) in enumerate(calls)
    )
    stub.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> '{host / (name + '.args')}'\n"
        f'case "$*" in\n{branches}  *) echo "unexpected call: $*" >&2; exit 99 ;;\nesac\n',
        encoding="utf-8",
    )
    stub.chmod(0o755)


def _text(host: Path, name: str, index: int, output: str) -> Path:
    path = host / f"{name}.{index}.out"
    path.write_text(output + "\n" if output else "", encoding="utf-8")
    return path


def _cache(host: Path, relative: str, days_old: float) -> None:
    path = host / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("cached\n", encoding="utf-8")
    stamp = time.time() - days_old * 86400
    os.utime(path, (stamp, stamp))


def _probe(host: Path) -> dict[str, str]:
    script = ROOTED.sub(lambda m: f"{host}/{m.group(1)}", scan_task(PROBE_TASK)["ansible.builtin.command"]["argv"][2])
    run = subprocess.run(
        [shutil.which("dash") or shutil.which("sh"), "-c", script],
        capture_output=True, text=True, check=False, timeout=30,
        env={"LC_ALL": "C", "PATH": f"{host / 'bin'}:{host / 'tools'}"},
    )
    assert run.returncode == 0, run.stderr
    return dict(line.split("=", 1) for line in run.stdout.splitlines())


def _calls(host: Path, name: str) -> list[str]:
    return (host / f"{name}.args").read_text(encoding="utf-8").splitlines()


def test_the_probe_is_a_read_only_discovery_probe() -> None:
    task = scan_task(PROBE_TASK)
    assert task["environment"] == {"LC_ALL": "C"}
    assert task["changed_when"] is False
    assert task["failed_when"] is False
    assert PROBE_TASK in [t.get("name") for t in discovery_tasks()]
    script = task["ansible.builtin.command"]["argv"][2]
    # Never refreshes metadata, and never hides a failure's output.
    for refresh in ("apt-get update", "makecache", "zypper refresh", "zypper ref ", "2>/dev/null"):
        assert refresh not in script


def test_apt_counts_upgrades_and_the_security_pocket_by_origin(host: Path) -> None:
    _cache(host, "var/lib/apt/lists/archive.ubuntu.com_dists_noble_main_binary-amd64_Packages", 3.2)
    _cache(host, "var/lib/apt/lists/security.ubuntu.com_dists_noble-security_main_binary-amd64_Packages.lz4", 1.5)
    _stub(host, "apt-get", ("dist-upgrade", APT_SIMULATION, 0))

    out = _probe(host)

    # libsecurity-tools has "security" in its name, not its origin.
    assert out == {"source": "apt", "metadata_age_days": "1", "updates_exit": "0", "updates": "3",
                   "security_exit": "0", "security": "1", "detail": ""}
    assert _calls(host, "apt-get") == ["-s -o Debug::NoLocking=true dist-upgrade"]


def test_apt_without_lists_reports_no_metadata_age(host: Path) -> None:
    _stub(host, "apt-get", ("dist-upgrade", "Reading package lists...", 0))

    out = _probe(host)

    assert (out["metadata_age_days"], out["updates"], out["security"]) == ("", "0", "0")


def test_a_failing_apt_get_is_reported_with_its_exit_code_and_output(host: Path) -> None:
    _cache(host, "var/lib/apt/lists/x_Packages", 0)
    _stub(host, "apt-get", ("dist-upgrade", "\nE: The package lists or status file could not be parsed or opened.", 100))

    out = _probe(host)

    assert (out["updates_exit"], out["updates"], out["security"]) == ("100", "", "")
    assert out["detail"] == (
        "apt-get -s dist-upgrade exited 100: E: The package lists or status file could not be parsed or opened."
    )


def test_dnf_counts_check_update_rows_and_unique_security_packages(host: Path) -> None:
    _cache(host, "var/cache/dnf/baseos-0123456789abcdef/repodata/repomd.xml", 2.1)
    _stub(host, "dnf", ("check-update", DNF_CHECK_UPDATE, 100), ("updateinfo", DNF_UPDATEINFO, 0))

    out = _probe(host)

    # The Obsoleting section and the "Security:" note are not updates; two
    # advisories for one openssl count it once; a bugfix advisory is not one.
    assert out == {"source": "dnf", "metadata_age_days": "2", "updates_exit": "100", "updates": "2",
                   "security_exit": "0", "security": "2", "detail": ""}
    assert _calls(host, "dnf") == ["-C -q check-update", "-C -q updateinfo list --security"]


def test_dnf_with_nothing_to_update_exits_0_and_counts_zero(host: Path) -> None:
    _cache(host, "var/cache/dnf/baseos/repodata/repomd.xml", 0)
    _stub(host, "dnf", ("check-update", "", 0), ("updateinfo", "", 0))

    out = _probe(host)

    assert (out["updates_exit"], out["updates"], out["security"], out["detail"]) == ("0", "0", "0", "")


def test_a_dnf_with_no_cache_reports_the_query_error(host: Path) -> None:
    _stub(host, "dnf",
          ("check-update", "Error: Cache-only enabled but no cache for 'baseos'", 1),
          ("updateinfo", "Error: Cache-only enabled but no cache for 'baseos'", 1))

    out = _probe(host)

    assert out["metadata_age_days"] == ""
    assert out["detail"] == "dnf check-update exited 1: Error: Cache-only enabled but no cache for 'baseos'"


def test_dnf5_is_preferred_and_reads_its_own_cache_and_advisories(host: Path) -> None:
    _cache(host, "var/cache/libdnf5/updates-0123/repodata/repomd.xml", 0.2)
    _stub(host, "dnf5", ("check-upgrade", DNF5_CHECK_UPGRADE, 100), ("advisory", DNF5_ADVISORIES, 0))
    _stub(host, "dnf", ("check-update", "dnf4 must not be asked", 1))

    out = _probe(host)

    assert out == {"source": "dnf5", "metadata_age_days": "0", "updates_exit": "100", "updates": "3",
                   "security_exit": "0", "security": "2", "detail": ""}
    assert _calls(host, "dnf5") == ["--cacheonly -q check-upgrade", "--cacheonly -q advisory list --security"]
    assert not (host / "dnf.args").exists()


def test_yum_is_asked_only_without_dnf(host: Path) -> None:
    _cache(host, "var/cache/yum/x86_64/2/amzn2-core/repomd.xml", 4)
    _stub(host, "yum", ("check-update", DNF_CHECK_UPDATE, 100), ("updateinfo", DNF_UPDATEINFO, 0))

    out = _probe(host)

    assert (out["source"], out["metadata_age_days"], out["updates"], out["security"]) == ("yum", "4", "2", "2")
    assert _calls(host, "yum") == ["-C -q check-update", "-C -q updateinfo list security"]


@pytest.mark.parametrize("rc", [0, 100, 101])
def test_zypper_counts_update_rows_and_needed_security_patches(host: Path, rc: int) -> None:
    _cache(host, "var/cache/zypp/raw/repo-sle-update/repodata/repomd.xml", 5)
    _stub(host, "zypper", ("list-updates", ZYPPER_LIST_UPDATES, rc), ("list-patches", ZYPPER_LIST_PATCHES, rc))

    out = _probe(host)

    assert out == {"source": "zypper", "metadata_age_days": "5", "updates_exit": "0", "updates": "2",
                   "security_exit": "0", "security": "1", "detail": ""}
    assert _calls(host, "zypper") == [
        "--non-interactive --no-refresh list-updates",
        "--non-interactive --no-refresh list-patches --category security",
    ]


def test_zypper_skipping_repositories_is_a_failure_not_a_count(host: Path) -> None:
    _cache(host, "var/cache/zypp/raw/repo/repodata/repomd.xml", 0)
    _stub(host, "zypper",
          ("list-updates", "Repository 'repo-oss' is invalid.", 106),
          ("list-patches", ZYPPER_LIST_PATCHES, 0))

    out = _probe(host)

    assert out["updates"] == "" and out["detail"] == "zypper list-updates exited 106: Repository 'repo-oss' is invalid."


def test_no_package_manager_says_which_were_looked_for(host: Path) -> None:
    out = _probe(host)

    assert out["source"] == "none"
    assert out["detail"] == "no supported package manager found (looked for apt-get, dnf5, dnf, yum, zypper)"


# ---------------------------------------------------------------------------
# The facts and findings, over seeded probe output
# ---------------------------------------------------------------------------

def _registered(source: str, age: str = "1", updates: str = "0", security: str = "0",
                detail: str = "", updates_exit: str = "0", security_exit: str = "0") -> dict:
    lines = [f"source={source}", f"metadata_age_days={age}", f"updates_exit={updates_exit}",
             f"updates={updates}", f"security_exit={security_exit}", f"security={security}", f"detail={detail}"]
    return {"rc": 0, "stdout": "\n".join(lines), "stdout_lines": lines, "stderr": ""}


def _evaluate(tmp_path: Path, probe: dict, **overrides) -> dict:
    seeded = {"linux_vitals_package_updates_cmd": probe, **SETTINGS, **overrides}
    tasks = [{"name": "Seed the probe", "ansible.builtin.set_fact": seeded}]
    tasks += [{key: value for key, value in scan_task(name).items() if key != "tags"}
              for name in (FACT_TASK, FINDINGS_TASK)]
    tasks.append({
        "name": "Write the result for assertion",
        "ansible.builtin.copy": {
            "content": "{{ linux_vitals_package_updates"
                       " | combine({'findings': linux_vitals_package_updates_findings}) | to_nice_json }}\n",
            "dest": "{{ output_dir }}/discovery_fact.json",
            "mode": "0644",
        },
    })
    return _run_playbook(tmp_path, tasks)


def test_the_defaults_fire_on_any_security_update_and_keep_updates_pending_off() -> None:
    assert SETTINGS == {
        "linux_vitals_security_updates_threshold": 0,
        "linux_vitals_updates_pending_enabled": False,
        "linux_vitals_updates_pending_threshold": 0,
        "linux_vitals_package_metadata_max_age_days": 7,
    }
    assert SCAN_DEFAULTS["linux_vitals_finding_severities"]["security_updates_pending"] == "warning"
    assert SCAN_DEFAULTS["linux_vitals_finding_severities"]["updates_pending"] == "info"


def test_pending_security_updates_raise_a_warning_and_nothing_else_by_default(tmp_path: Path) -> None:
    result = _evaluate(tmp_path, _registered("apt", updates="14", security="3"))

    assert (result["updates_count"], result["security_count"], result["source"]) == (14, 3, "apt")
    assert result["findings"] == [
        {"id": "security_updates_pending", "message": "3 security update(s) pending (apt)"}
    ]


def test_zypper_counts_security_patches(tmp_path: Path) -> None:
    result = _evaluate(tmp_path, _registered("zypper", security="2"))

    assert result["findings"][0]["message"] == "2 security patch(es) pending (zypper)"


def test_thresholds_are_exclusive_and_configurable(tmp_path: Path) -> None:
    result = _evaluate(
        tmp_path, _registered("dnf", updates="9", security="3"),
        linux_vitals_security_updates_threshold=3,
        linux_vitals_updates_pending_enabled=True,
        linux_vitals_updates_pending_threshold=8,
    )

    # 3 security updates at a threshold of 3: not more than it, so no finding.
    assert result["findings"] == [{"id": "updates_pending", "message": "9 package update(s) pending (dnf)"}]


def test_updates_pending_needs_its_opt_in(tmp_path: Path) -> None:
    result = _evaluate(tmp_path, _registered("dnf5", updates="40"))

    assert result["findings"] == []
    assert result["updates_count"] == 40


@pytest.mark.parametrize(("age", "unknown"), [("7", False), ("8", True)])
def test_metadata_older_than_the_limit_is_unknown(tmp_path: Path, age: str, unknown: bool) -> None:
    result = _evaluate(tmp_path, _registered("apt", age=age))

    assert (result["status"] == "Unknown") is unknown
    if unknown:
        assert result["reason"] == (
            "the apt lists are 8 days old, older than linux_vitals_package_metadata_max_age_days (7)"
        )
        assert (result["updates_count"], result["security_count"]) == (None, None)


@pytest.mark.parametrize(
    ("probe", "source", "reason"),
    [
        pytest.param(_registered("apt", age=""), "apt", "the apt lists are empty", id="apt-no-lists"),
        pytest.param(_registered("zypper", age=""), "zypper", "the zypper cache is empty", id="zypper-no-cache"),
        pytest.param(
            _registered("dnf", updates="", security="", updates_exit="1", security_exit="1",
                        detail="dnf check-update exited 1: Error: Failed to download metadata"),
            "dnf", "dnf check-update exited 1: Error: Failed to download metadata", id="query-failed"),
        pytest.param(_registered("yum", updates="x"), "yum", "could not read the yum counts: updates=x, security=0",
                     id="garbled"),
        pytest.param(
            _registered("none", age="", updates="", security="", updates_exit="", security_exit="",
                        detail="no supported package manager found (looked for apt-get, dnf5, dnf, yum, zypper)"),
            "unavailable", "no supported package manager found (looked for apt-get, dnf5, dnf, yum, zypper)",
            id="no-manager"),
        pytest.param({"rc": 2, "stdout": "", "stdout_lines": [], "stderr": "sh: 1: Syntax error"},
                     "unavailable", "the pending-updates probe exited 2: sh: 1: Syntax error", id="probe-failed"),
        pytest.param({"skipped": True}, "unavailable", "the pending-updates probe did not run", id="skipped"),
    ],
)
def test_a_count_that_cannot_be_trusted_is_unknown_never_zero(
    tmp_path: Path, probe: dict, source: str, reason: str
) -> None:
    result = _evaluate(tmp_path, probe, linux_vitals_updates_pending_enabled=True)

    assert (result["status"], result["source"], result["reason"]) == ("Unknown", source, reason)
    assert (result["updates_count"], result["security_count"]) == (None, None)
    # One unknown finding, on security_updates_pending; updates_pending does
    # not repeat it even when enabled.
    assert result["findings"] == [{
        "id": "security_updates_pending", "message": "Pending security updates could not be counted",
        "status": "unknown", "reason": reason,
    }]


# ---------------------------------------------------------------------------
# The JSON report
# ---------------------------------------------------------------------------

def _render_report(tmp_path: Path, **fields) -> dict:
    fixture_vars = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))[0]["vars"]
    result = {**fixture_vars["fixture_linux_vitals_result"], **fields}
    extra_vars = tmp_path / "package_updates_case.json"
    extra_vars.write_text(json.dumps({"fixture_linux_vitals_result": result}), encoding="utf-8")
    subprocess.run(
        [_ansible_playbook_bin(), str(PLAYBOOK), "-e", f"@{extra_vars}"],
        check=True, cwd=REPO_ROOT, env=_base_env(tmp_path),
    )
    return json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"updates_pending_count": 14, "security_updates_pending_count": 3, "updates_source": "apt",
          "updates_metadata_age_days": 1},
         {"pending_count": 14, "security_pending_count": 3, "source": "apt", "metadata_age_days": 1}),
        ({"updates_pending_count": None, "security_updates_pending_count": None, "updates_source": "dnf",
          "updates_metadata_age_days": 30},
         {"pending_count": None, "security_pending_count": None, "source": "dnf", "metadata_age_days": 30}),
        # ansible-core 2.16 stores scalars as strings.
        ({"updates_pending_count": "5", "security_updates_pending_count": "0", "updates_source": "zypper",
          "updates_metadata_age_days": "2"},
         {"pending_count": 5, "security_pending_count": 0, "source": "zypper", "metadata_age_days": 2}),
        # A result built before #82 has none of the fields.
        ({}, {"pending_count": None, "security_pending_count": None, "source": "unavailable",
              "metadata_age_days": None}),
    ],
)
def test_the_json_report_carries_updates_per_host(tmp_path: Path, fields: dict, expected: dict) -> None:
    report = _render_report(tmp_path, **fields)
    assert report["schema_version"] == "2.6"
    assert report["hosts"][0]["updates"] == expected
