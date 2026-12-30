"""The finding contract (#62) at fleet level, and the rule that keeps it.

`test_finding_severity.py` covers the per-host half: `status`, `reason` and
`unknown_count` as `severity.yml` produces them. This file covers what the
report does with them -- the health score, the summary count, and how the
HTML and JSON show a check that could not run -- plus the ratchet on scan
probes that ignore their own failure, which is what stops a new check
quietly reintroducing the false-clean report #62 exists to prevent.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import yaml
from jinja2 import Environment

from test_templates import PLAYBOOK, REPO_ROOT, _ansible_playbook_bin, _base_env

RENDER_TASKS = REPO_ROOT / "roles" / "vitals_report" / "tasks" / "render.yml"
SCAN_TASKS_DIRS = (
    REPO_ROOT / "roles" / "vitals_scan" / "tasks",
    # vitals_certs findings also feed the report; a probe added there that
    # ignores its own failure must be reviewed the same way (#119).
    REPO_ROOT / "roles" / "vitals_certs" / "tasks",
)

UNKNOWN_FINDING = {
    "id": "failed_logins",
    "message": "Failed-login history could not be read",
    "severity": "info",
    "status": "unknown",
    "reason": "lastb exited 1: <permission denied>",
}


def _render_task(name: str) -> dict:
    tasks = yaml.safe_load(RENDER_TASKS.read_text(encoding="utf-8"))
    by_name = {task.get("name"): task for task in tasks}
    assert name in by_name, f"task missing from {RENDER_TASKS}: {name}"
    return by_name[name]["ansible.builtin.set_fact"]


def _render(expr: str, **context: object) -> str:
    return Environment().from_string(expr).render(**context).strip()


# ---------------------------------------------------------------------------
# Fleet rollup
# ---------------------------------------------------------------------------

def test_a_passing_host_with_an_unknown_check_does_not_count_as_healthy() -> None:
    expr = _render_task("Compute the fleet pass ratio for the health score")[
        "linux_vitals_pass_ratio_pct"
    ]
    results = [
        {"final_status": "Pass", "unknown_count": 0},
        # Passes under a raised threshold, but a check on it could not run.
        {"final_status": "Pass", "unknown_count": 1},
        {"final_status": "Fail", "unknown_count": 0},
        # ansible-core 2.16 stores the count as a string.
        {"final_status": "Pass", "unknown_count": "0"},
    ]

    assert float(_render(expr, linux_vitals_result_list=results)) == 50.0


def test_a_result_without_an_unknown_count_still_scores() -> None:
    # A result built by an older role, or by a test fixture, has no
    # unknown_count; it is scored as before rather than breaking the report.
    expr = _render_task("Compute the fleet pass ratio for the health score")[
        "linux_vitals_pass_ratio_pct"
    ]

    assert float(_render(expr, linux_vitals_result_list=[{"final_status": "Pass"}])) == 100.0
    assert float(_render(expr, linux_vitals_result_list=[])) == 0.0


def test_unknown_host_count_counts_hosts_not_findings() -> None:
    expr = _render_task("Build consolidated maintenance summary")["linux_vitals_summary"][
        "unknown_host_count"
    ]
    results = [
        {"final_status": "Fail", "unknown_count": 2},
        {"final_status": "Pass", "unknown_count": "1"},
        {"final_status": "Pass", "unknown_count": 0},
        {"final_status": "Pass"},
    ]

    assert int(_render(expr, linux_vitals_result_list=results)) == 2


def test_baseline_age_summary_counts_stale_and_undated_hosts() -> None:
    summary = _render_task("Build consolidated maintenance summary")["linux_vitals_summary"]
    results = [
        {"comparison": {"baseline_age_warning": True, "baseline_age_unknown": False}},
        {"comparison": {"baseline_age_warning": False, "baseline_age_unknown": True}},
        {"comparison": {"baseline_available": False}},
    ]

    assert int(_render(summary["stale_baseline_count"], linux_vitals_result_list=results)) == 1
    assert int(_render(summary["unknown_baseline_age_count"], linux_vitals_result_list=results)) == 1


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def test_html_and_json_show_an_unknown_check_distinctly(tmp_path: Path) -> None:
    fixture_vars = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))[0]["vars"]
    result = dict(fixture_vars["fixture_linux_vitals_result"])
    result["findings"] = [*result["findings"], UNKNOWN_FINDING]
    result["unknown_count"] = 1
    summary = dict(
        fixture_vars["linux_vitals_summary"],
        unknown_host_count=1,
        health_score_pct=0.0,
        health_score_band="Poor",
    )
    extra_vars = tmp_path / "unknown_case.json"
    extra_vars.write_text(
        json.dumps({"fixture_linux_vitals_result": result, "linux_vitals_summary": summary}),
        encoding="utf-8",
    )

    subprocess.run(
        [_ansible_playbook_bin(), str(PLAYBOOK), "-e", f"@{extra_vars}"],
        check=True,
        cwd=REPO_ROOT,
        env=_base_env(tmp_path),
    )

    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    webhook = json.loads((tmp_path / "generic_webhook.json").read_text(encoding="utf-8"))

    # HTML: a fleet tile, a per-host pill beside Pass/Fail, and the finding
    # marked with its reason -- escaped, since the reason can quote a probe.
    assert "Hosts with unknown checks" in html
    assert "<span class=\"dot\"></span>1 unknown</span>" in html
    assert "Could not check: lastb exited 1: &lt;permission denied&gt;" in html
    assert "<permission denied>" not in html
    # Only the unknown finding is marked; the two ordinary ones are not.
    assert html.count("Could not check:") == 1

    # JSON: the counts, and the finding with its status and reason.
    assert report["schema_version"] == "2.8"
    assert report["summary"]["unknown_host_count"] == 1
    host = report["hosts"][0]
    assert host["unknown_count"] == 1
    unknown = [f for f in host["findings"] if f.get("status") == "unknown"]
    assert unknown == [{**UNKNOWN_FINDING, "references": []}]

    assert webhook["summary"]["unknown_host_count"] == 1
    assert webhook["hosts"][0]["unknown_count"] == 1


def test_html_and_json_show_finding_references(tmp_path: Path) -> None:
    # references (#43): an exact mapping to an external control id, such as
    # a CIS or STIG rule number. Additive -- every finding gets the field,
    # whether or not a mapping exists for it.
    fixture_vars = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))[0]["vars"]
    result = dict(fixture_vars["fixture_linux_vitals_result"])
    mapped, unmapped = result["findings"]
    result["findings"] = [
        {**mapped, "references": ["CIS-DIL-1.2.3", "STIG-V-000001"]},
        unmapped,
    ]
    extra_vars = tmp_path / "references_case.json"
    extra_vars.write_text(
        json.dumps({"fixture_linux_vitals_result": result}), encoding="utf-8"
    )

    subprocess.run(
        [_ansible_playbook_bin(), str(PLAYBOOK), "-e", f"@{extra_vars}"],
        check=True,
        cwd=REPO_ROOT,
        env=_base_env(tmp_path),
    )

    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    webhook = json.loads((tmp_path / "generic_webhook.json").read_text(encoding="utf-8"))

    # HTML: each reference is its own badge next to the finding it maps.
    assert "<span class=\"pill pill--muted\">CIS-DIL-1.2.3</span>" in html
    assert "<span class=\"pill pill--muted\">STIG-V-000001</span>" in html

    # JSON and the webhook: the mapped finding carries both references, the
    # unmapped one gets an empty list rather than a missing field.
    host_findings = report["hosts"][0]["findings"]
    assert host_findings[0]["references"] == ["CIS-DIL-1.2.3", "STIG-V-000001"]
    assert host_findings[1]["references"] == []
    assert webhook["hosts"][0]["findings"][0]["references"] == [
        "CIS-DIL-1.2.3",
        "STIG-V-000001",
    ]
    assert webhook["hosts"][0]["findings"][1]["references"] == []


# ---------------------------------------------------------------------------
# The rule for new checks
# ---------------------------------------------------------------------------

# Scan probes that set `failed_when: false`, recorded when the contract landed
# (#62). Ignoring a probe's failure is how a check that could not run ends up
# reading as clean, so each of these is to be audited against the contract --
# every probe on this list has a recorded audit outcome (#150 audited the
# ones #39/#118/#119 did not):
#
# - Journal probes (#118, #130): an unreadable journal raises log_errors and
#   kernel_install_failures as `unknown` with a reason, via journal_facts.yml
#   and the journal_checks facts.
# - Failed logins (#39): exit 3/4/5 (no lastb, no btmp, btmp unreadable) and
#   any lastb failure become an unknown failed_logins finding, raised in
#   extended_facts.yml.
# - AppArmor (#39): a missing aa-status (127) or an unreadable state becomes
#   an unknown apparmor_disabled finding on Debian-family hosts.
# - Last reboot: reviewed -- the probe feeds no finding, and the 'Unknown'
#   display fallback is for a boot record nobody recorded, not a silent clean
#   verdict on a check that could not run (who -b itself is the documented
#   fallback).
# - Latest kernel (#150): an empty or failed probe raises kernel_not_latest as
#   `unknown` with a reason, and does not feed the reboot fallback.
# - Bootloader (#150): a boot environment that is present but unreadable
#   (grubby/grub2-editenv failing without root) raises bootloader_mismatch as
#   `unknown` with the tools' stderr as the reason; a host with no boot
#   configuration (containers, EFI-stub and cloud boots) stays silent, with no
#   finding.
# - Debian reboot: reviewed -- the marker-file probe always answers, and its
#   file tests are documented fallbacks that feed no finding on their own.
# - SUSE reboot: reviewed -- zypper answers directly, older hosts fall back to
#   the documented marker files, and the probe feeds no finding by itself.
# - RedHat reboot (#150): a failing needs-restarting is reported as
#   unsupported, and its error is carried into reboot_reason instead of being
#   dropped while the reason says no check is available.
# - SELinux (#150): a missing or failing getenforce on a RedHat-family host
#   raises selinux_disabled as `unknown` with a reason (the matching missing
#   aa-status case is #39's).
# - Rescue image: reviewed -- file tests with documented fallbacks feed no
#   finding; nothing to fix.
# - Kernel install failures: the same audit as the journal probes (#118).
# - Kernel install state (#120): unreadable bootloader config, /boot,
#   /lib/modules/<ver> or an unrecognised systemd-boot/UKI layout raises
#   kernel_install_failures as `unknown` with a reason via
#   kernel_install_facts.yml; missing/empty artefacts raise `fail` with the
#   artefact named; containers with no installed kernel stay `unavailable`.
# - Time sync (#83): no tool installed, a tool exiting non-zero, output that
#   does not parse, or the probe itself failing raises time_unsynchronised as
#   `unknown` with a reason naming the tool and the failure, via
#   time_sync_facts.yml; the clock is never read as synchronised.
# - Pending updates (#82): no package manager, no cached metadata, metadata
#   older than linux_vitals_package_metadata_max_age_days, a query exiting
#   with an error or the probe itself failing raises security_updates_pending
#   as `unknown` with the reason, via package_updates_facts.yml; a count is
#   never reported as zero in that case.
#
# Adding a name here is a review decision, not a way to make this test pass:
# the probe must tell "ran and found nothing" from "could not run", and raise
# an `unknown` finding with a reason for the second (docs/architecture.md).
REVIEWED_PROBES_THAT_IGNORE_FAILURE = {
    "Collect recent systemd log errors",
    # Exit 3/4/5 (no lastb, no btmp, btmp unreadable) and any lastb failure
    # become an unknown failed_logins finding in extended_facts.yml (#39).
    "Collect recent failed login attempts",
    "Collect last reboot information",
    "Collect latest installed kernel version",
    "Collect bootloader default kernel information",
    "Check if reboot is required on Debian family",
    "Check if reboot is recommended on RedHat family",
    "Check if reboot is recommended on SUSE family",
    "Collect SELinux mode",
    # A missing aa-status (127) or an unreadable state becomes an unknown
    # apparmor_disabled finding on Debian-family hosts (#39).
    "Collect AppArmor status",
    "Collect rescue image presence",
    "Collect kernel install failures from logs",
    # Missing/empty artefacts become `fail` and unreadable configs or
    # unrecognised UKI/systemd-boot layouts become `unknown` with a reason in
    # kernel_install_facts.yml (#120).
    "Collect latest kernel installation state",
    # Handles its own failure: a probe that could not run, and any value it
    # could not read, become `unknown` findings in pressure_facts.yml (#34).
    "Collect CPU load, pressure stalls and swap activity",
    # Security posture (#36). Each handles its own failure the same way:
    # firewall_facts.yml, ssh_hardening_facts.yml, kernel_taint_facts.yml and
    # deleted_libs_facts.yml all check rc (and, for SSH, a become failure)
    # and raise an `unknown` finding with a reason rather than reading a
    # failed probe as clean.
    "Collect firewall state",
    "Collect effective SSH daemon configuration",
    "Collect kernel taint flags",
    "Collect processes holding deleted shared libraries open",
    # A query that cannot answer becomes an unknown time_unsynchronised
    # finding with the tool's exit code and output as the reason, in
    # time_sync_facts.yml and time_sync_findings.yml (#83).
    "Collect time synchronisation state",
    # Anything that stops a trustworthy count becomes an unknown
    # security_updates_pending finding with the reason, in
    # package_updates_facts.yml and package_updates_findings.yml (#82).
    "Collect pending package updates",
}


def _tasks_ignoring_failure(tasks: list) -> set[str]:
    found: set[str] = set()
    for task in tasks or []:
        if not isinstance(task, dict):
            continue
        for key in ("block", "rescue", "always"):
            found |= _tasks_ignoring_failure(task.get(key))
        if task.get("failed_when") is False:
            found.add(task.get("name", "<unnamed task>"))
    return found


def test_a_new_probe_that_ignores_its_own_failure_is_reviewed() -> None:
    found: set[str] = set()
    for tasks_dir in SCAN_TASKS_DIRS:
        for path in sorted(tasks_dir.glob("*.yml")):
            found |= _tasks_ignoring_failure(yaml.safe_load(path.read_text(encoding="utf-8")))

    unreviewed = sorted(found - REVIEWED_PROBES_THAT_IGNORE_FAILURE)
    assert not unreviewed, (
        f"{unreviewed} set failed_when: false. A probe whose failure is "
        "ignored must still tell 'ran and found nothing' from 'could not run' "
        "and raise an unknown finding for the second -- see the finding "
        "contract in docs/architecture.md. Once it does, add it to "
        "REVIEWED_PROBES_THAT_IGNORE_FAILURE."
    )
    gone = sorted(REVIEWED_PROBES_THAT_IGNORE_FAILURE - found)
    assert not gone, f"{gone} no longer set failed_when: false; remove them from the list."


def _commands_missing_lc_all(tasks: object) -> set[str]:
    missing: set[str] = set()
    for task in tasks if isinstance(tasks, list) else []:
        if not isinstance(task, dict):
            continue
        for key in ("block", "rescue", "always"):
            missing |= _commands_missing_lc_all(task.get(key))
        if "ansible.builtin.command" in task or "ansible.builtin.shell" in task:
            env = task.get("environment") or {}
            if not isinstance(env, dict) or env.get("LC_ALL") != "C":
                missing.add(task.get("name", "<unnamed task>"))
    return missing


def test_every_scan_and_heal_command_pins_lc_all_c() -> None:
    # (#149) Managed hosts may run in a non-English locale; pinning LC_ALL=C on
    # every command/shell probe prevents translated output (lastb trailer,
    # who -b label, ufw status, zypper errors) from breaking parsers.
    missing: set[str] = set()
    for role in ("vitals_scan", "vitals_heal"):
        for path in sorted((REPO_ROOT / "roles" / role / "tasks").glob("*.yml")):
            for name in _commands_missing_lc_all(yaml.safe_load(path.read_text(encoding="utf-8"))):
                missing.add(f"{role}/{path.name}: {name}")
    assert not missing, f"command/shell tasks missing environment LC_ALL=C: {sorted(missing)}"
