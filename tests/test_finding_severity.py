"""Tests for finding severity classification and the host severity rollup.

Like `test_self_healing.py`, these pull the real tasks straight out of
`roles/vitals_scan/tasks/severity.yml` and run them through `ansible-playbook`
with the findings faked via vars, so the assertions exercise the production
Jinja rather than a hand-copied duplicate.

The shipped severity map is read from `roles/vitals_scan/defaults/main.yml`
for the same reason: a test that hard-codes its own map would keep passing
after someone retuned a severity in the role.

See issue #8, and #62 for the finding status contract.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import yaml

from test_templates import REPO_ROOT, _ansible_playbook_bin, _base_env

SEVERITY_TASKS = REPO_ROOT / "roles" / "vitals_scan" / "tasks" / "severity.yml"
SCAN_DEFAULTS = REPO_ROOT / "roles" / "vitals_scan" / "defaults" / "main.yml"

SEVERITY_TASK_NAMES = [
    "Check that every finding has a valid status",
    "Check that configured severities are valid",
    "Attach a severity and a status to every finding",
    "Roll the findings up into one host severity",
    "Decide whether the host passes at the configured severity threshold",
]


def _defaults() -> dict:
    return yaml.safe_load(SCAN_DEFAULTS.read_text(encoding="utf-8"))


def _severity_tasks() -> list[dict]:
    document = yaml.safe_load(SEVERITY_TASKS.read_text(encoding="utf-8"))
    by_name = {task.get("name"): task for task in document}
    missing = [name for name in SEVERITY_TASK_NAMES if name not in by_name]
    assert not missing, f"tasks missing from {SEVERITY_TASKS}: {missing}"
    return [by_name[name] for name in SEVERITY_TASK_NAMES]


def _playbook(tmp_path: Path, raw_findings: list[dict], **overrides) -> Path:
    defaults = _defaults()
    play_vars = {
        "output_dir": "{{ lookup('ansible.builtin.env', 'TEST_OUTPUT_DIR') }}",
        "linux_vitals_raw_findings": raw_findings,
        "linux_vitals_severity_order": defaults["linux_vitals_severity_order"],
        "linux_vitals_finding_severities": defaults["linux_vitals_finding_severities"],
        "linux_vitals_finding_severity_overrides": defaults[
            "linux_vitals_finding_severity_overrides"
        ],
        "linux_vitals_fail_on_severity": defaults["linux_vitals_fail_on_severity"],
    }
    play_vars.update(overrides)

    dump = {
        "name": "Write results for assertion",
        "ansible.builtin.copy": {
            "content": (
                "{{ {"
                "'findings': linux_vitals_findings, "
                "'severity': linux_vitals_host_severity, "
                "'counts': linux_vitals_severity_counts, "
                "'unknown_count': linux_vitals_unknown_count | int, "
                "'status': linux_vitals_final_status"
                "} | to_nice_json }}\n"
            ),
            "dest": "{{ output_dir }}/severity.json",
            "mode": "0644",
        },
    }

    playbook = [
        {
            "name": "Exercise finding severity logic in isolation",
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars": play_vars,
            "tasks": [*_severity_tasks(), dump],
        }
    ]
    path = tmp_path / "severity_case.yml"
    path.write_text(yaml.safe_dump(playbook, sort_keys=False), encoding="utf-8")
    return path


def _run(tmp_path: Path, raw_findings: list[dict], **overrides) -> dict:
    subprocess.run(
        [_ansible_playbook_bin(), str(_playbook(tmp_path, raw_findings, **overrides))],
        check=True,
        cwd=REPO_ROOT,
        env=_base_env(tmp_path),
    )
    return json.loads((tmp_path / "severity.json").read_text(encoding="utf-8"))


def _run_expecting_failure(
    tmp_path: Path, raw_findings: list[dict], **overrides
) -> str:
    completed = subprocess.run(
        [_ansible_playbook_bin(), str(_playbook(tmp_path, raw_findings, **overrides))],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        env=_base_env(tmp_path),
    )
    assert completed.returncode != 0, "the play should have failed"
    assert not (tmp_path / "severity.json").exists()
    return completed.stdout + completed.stderr


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def test_findings_are_classified_from_the_shipped_map(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        [
            {"id": "ram_critical", "message": "RAM usage is critical"},
            {"id": "reboot_required", "message": "System reboot is required"},
            {"id": "log_errors", "message": "Recent logs contain errors"},
        ],
    )

    by_id = {finding["id"]: finding["severity"] for finding in result["findings"]}
    assert by_id == {
        "ram_critical": "critical",
        "reboot_required": "warning",
        "log_errors": "info",
    }


def test_an_unknown_finding_id_falls_back_to_warning(tmp_path: Path) -> None:
    # A finding added to result.yml but not to the severity map must not vanish
    # or crash the run; warning is the safe middle.
    result = _run(tmp_path, [{"id": "not_in_the_map", "message": "Something new"}])

    assert result["findings"][0]["severity"] == "warning"


def test_overrides_are_merged_over_the_map_not_substituted_for_it(
    tmp_path: Path,
) -> None:
    # The finding that is overridden changes; the one that is not keeps its
    # shipped severity. This is what stops an operator's one-line override
    # silently defaulting every other finding to warning.
    result = _run(
        tmp_path,
        [
            {"id": "apparmor_disabled", "message": "AppArmor is disabled"},
            {"id": "ram_critical", "message": "RAM usage is critical"},
        ],
        linux_vitals_finding_severity_overrides={"apparmor_disabled": "info"},
    )

    by_id = {finding["id"]: finding["severity"] for finding in result["findings"]}
    assert by_id["apparmor_disabled"] == "info"
    assert by_id["ram_critical"] == "critical"


def test_the_finding_message_survives_classification(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        [
            {
                "id": "service_manual_followup",
                "message": "demo.service requires manual follow-up",
                "subject": "demo.service",
            }
        ],
    )

    finding = result["findings"][0]
    assert finding["message"] == "demo.service requires manual follow-up"
    assert finding["subject"] == "demo.service"
    assert finding["severity"] == "critical"


# ---------------------------------------------------------------------------
# Host rollup
# ---------------------------------------------------------------------------

def test_host_severity_is_the_highest_not_the_alphabetical_maximum(
    tmp_path: Path,
) -> None:
    # The regression this guards: as strings, "critical" < "info" < "warning",
    # so any alphabetical max/sort returns "warning" for a host that has a
    # critical finding -- under-reporting the worst thing on the host.
    result = _run(
        tmp_path,
        [
            {"id": "log_errors", "message": "info-level"},
            {"id": "reboot_required", "message": "warning-level"},
            {"id": "ram_critical", "message": "critical-level"},
        ],
    )

    assert result["severity"] == "critical"


def test_a_warning_only_host_rolls_up_to_warning(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        [
            {"id": "log_errors", "message": "info-level"},
            {"id": "reboot_required", "message": "warning-level"},
        ],
    )

    assert result["severity"] == "warning"


def test_a_host_with_no_findings_has_severity_none(tmp_path: Path) -> None:
    result = _run(tmp_path, [])

    assert result["severity"] == "none"
    assert result["status"] == "Pass"


def test_severity_counts_are_integers_not_strings(tmp_path: Path) -> None:
    # ansible-core 2.16 stores a scalar template result as a string, so the
    # counts are built as one dict-valued template. If that is ever split back
    # into three scalar entries these become "1"/"2" and every numeric
    # comparison downstream silently changes meaning.
    result = _run(
        tmp_path,
        [
            {"id": "ram_critical", "message": "critical-level"},
            {"id": "reboot_required", "message": "warning-level"},
            {"id": "kernel_not_latest", "message": "warning-level"},
        ],
    )

    assert result["counts"] == {"info": 0, "warning": 2, "critical": 1}
    for value in result["counts"].values():
        assert isinstance(value, int)


# ---------------------------------------------------------------------------
# The pass/fail threshold
# ---------------------------------------------------------------------------

def test_the_default_threshold_fails_a_host_on_any_finding(tmp_path: Path) -> None:
    # Backward compatibility: every release before severity existed failed a
    # host that had any finding at all, and the shipped default must keep
    # behaving that way.
    assert _defaults()["linux_vitals_fail_on_severity"] == "info"

    result = _run(tmp_path, [{"id": "log_errors", "message": "info-level"}])

    assert result["status"] == "Fail"


def test_raising_the_threshold_passes_a_host_whose_findings_are_below_it(
    tmp_path: Path,
) -> None:
    result = _run(
        tmp_path,
        [
            {"id": "log_errors", "message": "info-level"},
            {"id": "reboot_required", "message": "warning-level"},
        ],
        linux_vitals_fail_on_severity="critical",
    )

    assert result["status"] == "Pass"
    # The findings are still reported -- the host is triaged down, not silenced.
    assert len(result["findings"]) == 2
    assert result["severity"] == "warning"


def test_a_raised_threshold_still_fails_a_host_that_reaches_it(
    tmp_path: Path,
) -> None:
    result = _run(
        tmp_path,
        [
            {"id": "log_errors", "message": "info-level"},
            {"id": "ram_critical", "message": "critical-level"},
        ],
        linux_vitals_fail_on_severity="critical",
    )

    assert result["status"] == "Fail"


def test_the_threshold_is_inclusive_at_its_own_level(tmp_path: Path) -> None:
    # "at or above", not "above": a warning must fail a warning threshold.
    result = _run(
        tmp_path,
        [{"id": "reboot_required", "message": "warning-level"}],
        linux_vitals_fail_on_severity="warning",
    )

    assert result["status"] == "Fail"


def test_an_unrecognised_threshold_fails_loudly(
    tmp_path: Path,
) -> None:
    # A typo in group_vars now fails loudly before any host is judged (#236).
    output = _run_expecting_failure(
        tmp_path,
        [{"id": "log_errors", "message": "info-level"}],
        linux_vitals_fail_on_severity="moderate",
    )

    assert "linux_vitals_fail_on_severity" in output
    assert "moderate" in output


# ---------------------------------------------------------------------------
# Precedence between a computed severity and the configured map
# ---------------------------------------------------------------------------

def test_a_severity_the_finding_already_carries_is_preserved(tmp_path: Path) -> None:
    # vitals_certs classifies its own findings, because the level depends on
    # the certificate rather than on the finding type: cert_expiring is
    # critical inside the critical window and warning outside it, which one
    # static map entry cannot express. Before this precedence existed the
    # computed severity was silently overwritten and every certificate finding
    # came out `warning`.
    result = _run(
        tmp_path,
        [
            {
                "id": "cert_expiring",
                "message": "Certificate at /etc/nginx/ssl/a.crt expires in 2 day(s)",
                "severity": "critical",
            }
        ],
    )

    assert result["findings"][0]["severity"] == "critical"
    assert result["severity"] == "critical"


def test_two_findings_sharing_an_id_can_carry_different_severities(
    tmp_path: Path,
) -> None:
    # The same id at two levels in one run is the normal case for certificates:
    # one expiring in two days and one in twenty are both `cert_expiring`.
    result = _run(
        tmp_path,
        [
            {"id": "cert_expiring", "message": "expires in 2 day(s)", "severity": "critical"},
            {"id": "cert_expiring", "message": "expires in 19 day(s)", "severity": "warning"},
        ],
    )

    assert [f["severity"] for f in result["findings"]] == ["critical", "warning"]
    assert result["counts"] == {"info": 0, "warning": 1, "critical": 1}


def test_an_operator_override_beats_a_severity_the_finding_carries(
    tmp_path: Path,
) -> None:
    # Explicit operator intent is the top of the precedence order. A shop that
    # does not care about certificate expiry must be able to say so and have it
    # hold, even against a role that computed `critical`.
    result = _run(
        tmp_path,
        [{"id": "cert_expiring", "message": "expires in 2 day(s)", "severity": "critical"}],
        linux_vitals_finding_severity_overrides={"cert_expiring": "info"},
    )

    assert result["findings"][0]["severity"] == "info"


def test_a_finding_without_its_own_severity_still_uses_the_map(
    tmp_path: Path,
) -> None:
    # The precedence must not have broken the ordinary path.
    result = _run(
        tmp_path,
        [{"id": "ram_critical", "message": "RAM usage is critical"}],
    )

    assert result["findings"][0]["severity"] == "critical"


# ---------------------------------------------------------------------------
# Finding status (#62)
# ---------------------------------------------------------------------------

FAILED_LOGINS_UNKNOWN = {
    "id": "failed_logins",
    "message": "Failed-login history could not be read",
    "status": "unknown",
    "reason": "lastb unavailable",
}


def test_a_finding_without_a_status_is_recorded_as_fail(tmp_path: Path) -> None:
    # Every finding before #62 meant "something is wrong", so that is what an
    # absent status means -- and it is written out, so a JSON consumer never
    # has to know the default.
    result = _run(tmp_path, [{"id": "reboot_required", "message": "reboot"}])

    assert result["findings"][0]["status"] == "fail"
    assert "reason" not in result["findings"][0]
    assert result["unknown_count"] == 0


def test_an_unknown_finding_keeps_its_status_and_reason(tmp_path: Path) -> None:
    result = _run(tmp_path, [FAILED_LOGINS_UNKNOWN])

    finding = result["findings"][0]
    assert finding["status"] == "unknown"
    assert finding["reason"] == "lastb unavailable"
    assert finding["severity"] == "info"  # classified like any other finding
    assert result["unknown_count"] == 1


def test_only_unknown_findings_are_counted_as_unknown(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        [
            FAILED_LOGINS_UNKNOWN,
            {"id": "reboot_required", "message": "reboot"},
            {"id": "log_errors", "message": "logs", "status": "unknown", "reason": "journal unreadable"},
        ],
    )

    assert result["unknown_count"] == 2
    assert result["counts"] == {"info": 2, "warning": 1, "critical": 0}


def test_an_unknown_finding_fails_the_host_under_the_default_threshold(
    tmp_path: Path,
) -> None:
    # The bug #62 exists for: a check that could not run must not leave the
    # host reading as clean.
    result = _run(tmp_path, [FAILED_LOGINS_UNKNOWN])

    assert result["status"] == "Fail"


def test_a_raised_threshold_can_pass_a_host_but_still_counts_its_unknowns(
    tmp_path: Path,
) -> None:
    # final_status keeps its meaning under a raised threshold; unknown_count is
    # what keeps the host out of the fleet health score (render.yml).
    result = _run(
        tmp_path,
        [FAILED_LOGINS_UNKNOWN],
        linux_vitals_fail_on_severity="warning",
    )

    assert result["status"] == "Pass"
    assert result["unknown_count"] == 1


def test_a_status_outside_the_contract_is_rejected(tmp_path: Path) -> None:
    # There is no `pass`: a check that ran and found nothing raises no finding.
    output = _run_expecting_failure(
        tmp_path,
        [{"id": "reboot_required", "message": "reboot", "status": "pass"}],
    )

    assert "Invalid finding status: reboot_required (status: pass)" in output


def test_an_unknown_finding_without_a_reason_is_rejected(tmp_path: Path) -> None:
    output = _run_expecting_failure(
        tmp_path,
        [
            {"id": "failed_logins", "message": "unread", "status": "unknown"},
            {"id": "log_errors", "message": "unread", "status": "unknown", "reason": "  "},
        ],
    )

    assert "failed_logins (status: unknown)" in output
    assert "log_errors (status: unknown)" in output


def test_a_typo_in_severity_override_fails_loudly(tmp_path: Path) -> None:
    # Replaces the old known_bug_override_typo golden fixture (#236).
    output = _run_expecting_failure(
        tmp_path,
        [{"id": "sssd_inactive", "message": "sssd is not active"}],
        linux_vitals_finding_severity_overrides={"sssd_inactive": "critcal"},
    )

    assert "sssd_inactive=critcal" in output
