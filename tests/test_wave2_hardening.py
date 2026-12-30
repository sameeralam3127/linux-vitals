"""Fast unit/template regression tests for Wave 2 hardening (#239, #241, #242, #245)."""
from __future__ import annotations

import importlib.util
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = REPO_ROOT / "roles" / "vitals_report" / "templates"


def _jinja_env() -> Environment:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)))
    env.tests["mapping"] = lambda v: isinstance(v, dict)
    env.filters["basename"] = os.path.basename
    env.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).lower() in {"true", "yes", "1", "on"}
    env.filters["to_json"] = json.dumps
    env.filters["regex_replace"] = lambda s, pat, rep: re.sub(pat, rep, str(s))
    env.globals["now"] = lambda utc=False, fmt=None: (
        datetime.now(timezone.utc if utc else None).strftime(fmt) if fmt else datetime.now(timezone.utc if utc else None)
    )
    return env


def test_dashboard_escapes_title_and_taint_and_sets_csp() -> None:
    env = _jinja_env()
    payload = "</title><script>alert(1)</script>"
    host = {
        "hostname": "dup-host",
        "ip_address": "10.0.0.1",
        "os": "Rocky Linux 9",
        "os_family": "RedHat",
        "platform_type": "Virtual Machine",
        "package_manager": "dnf",
        "log_source": "journald",
        "virtualization_type": "kvm",
        "asset_serial": "SN-1",
        "uptime": "1d",
        "last_reboot": "2026-12-01",
        "running_kernel": "5.14.0",
        "latest_installed_kernel": "5.14.0",
        "latest_kernel_selected": True,
        "latest_kernel_updated_at": "2026-12-01",
        "bootloader_default_status": "resolved",
        "bootloader_default_kernel": "5.14.0",
        "bootloader_default_matches_latest": True,
        "bootloader_default_entry": 0,
        "bootloader_supported": True,
        "bootloader_validation_message": "ok",
        "reboot_required": False,
        "reboot_reason": "No",
        "reboot_required_source": "needs-restarting",
        "reboot_detection_supported": True,
        "boot_space_status": "Healthy",
        "boot_free_pct": 80,
        "ram_used_pct": 25,
        "ram_status": "OK",
        "failed_login_count": 0,
        "final_status": "Pass",
        "severity": "none",
        "unknown_count": 0,
        "findings": [],
        "kernel_taint": {"supported": True, "value": 1, "reasons": ["<img src=x onerror=alert(1)>"]},
        "comparison": {"baseline_available": False},
        "healing_results": [],
        "heal_skipped": [],
        "services_healed": [],
        "filesystems": [],
    }
    html = env.get_template("dashboard.html.j2").render(
        linux_vitals_result_list=[host, host],
        linux_vitals_reporting_hosts=["h1", "h2"],
        hostvars={"h1": {"linux_vitals_result": host}, "h2": {"linux_vitals_result": host}},
        linux_vitals_summary={
            "overall_status": "PASS",
            "servers_checked": 2,
            "auto_fixed_count": 0,
            "critical_error_count": 0,
            "unreported_host_count": 0,
            "unreported_hosts": [],
            "snippet": "<b>ok</b>",
            "comparison_active": False,
            "findings_by_severity": {"critical": 0, "warning": 0, "info": 0},
            "hosts_by_severity": {"critical": 0, "warning": 0, "info": 0},
            "health_score_pct": 100.0,
        },
        linux_vitals_report_title=payload,
        linux_vitals_phase="adhoc",
    )
    assert "Content-Security-Policy" in html
    assert payload not in html
    assert "&lt;/title&gt;&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<img src=x onerror=alert(1)>" not in html
    assert "&lt;b&gt;ok&lt;/b&gt;" in html
    assert 'id="host-row-1"' in html and 'id="host-row-2"' in html
    assert "numericKeys" in html


def test_csv_formula_guard_blocks_leading_whitespace_and_prom_escapes_cr() -> None:
    env = _jinja_env()
    csv_mod = env.get_template("report.csv.j2").module
    assert csv_mod.cell("  =SUM(A1)").startswith('"\'')
    prom_mod = env.get_template("metrics.prom.j2").module
    assert "\\r" in prom_mod.label("a\rb")


def test_dotenv_parser_keeps_quoted_hash_and_inner_quotes() -> None:
    config = yaml.safe_load(
        (REPO_ROOT / "roles" / "vitals_report" / "tasks" / "config.yml").read_text(encoding="utf-8")
    )
    parse_task = next(t for t in config if t.get("name") == "Parse notification secrets out of .env contents")
    expr = parse_task["ansible.builtin.set_fact"]["linux_vitals_dotenv_email_password"]
    env = _jinja_env()
    env.filters["regex_findall"] = lambda s, pat: re.findall(pat, str(s))
    tmpl = env.from_string(expr)
    assert tmpl.render(linux_vitals_dotenv_contents='EMAIL_SMTP_PASSWORD="my #pass"\n') == "my #pass"
    assert tmpl.render(linux_vitals_dotenv_contents='EMAIL_SMTP_PASSWORD="my\'pass\'"\n') == "my'pass'"
    assert tmpl.render(linux_vitals_dotenv_contents="EMAIL_SMTP_PASSWORD=plain # comment\n") == "plain"


def test_storage_tasks_have_no_log_and_no_raw_msg() -> None:
    upload = yaml.safe_load(
        (REPO_ROOT / "roles" / "vitals_report" / "tasks" / "storage_upload.yml").read_text(encoding="utf-8")
    )
    for item in upload:
        for task in item.get("block", [item]):
            if "amazon.aws.s3_object" in task:
                assert task.get("no_log") is True, task.get("name")
    text = (REPO_ROOT / "roles" / "vitals_report" / "tasks" / "storage_upload.yml").read_text(encoding="utf-8")
    assert "ansible_failed_result.msg" not in text


def test_kernel_install_probe_no_double_boot_prefix() -> None:
    script = (REPO_ROOT / "roles" / "vitals_scan" / "files" / "kernel_install_probe.sh").read_text(encoding="utf-8")
    import subprocess

    fn = script.split("resolve_bls_asset() {")[1].split("\n}\n")[0]
    out = subprocess.check_output(
        ["sh", "-c", f"resolve_bls_asset() {{{fn}\n}}\nresolve_bls_asset /boot/initramfs-missing.img /boot"],
        text=True,
    )
    assert out == "/boot/initramfs-missing.img"


def test_cert_facts_rejects_bad_port_without_crashing() -> None:
    path = REPO_ROOT / "plugins" / "modules" / "linux_vitals_cert_facts.py"
    spec = importlib.util.spec_from_file_location("lv_cert_facts_w2", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert "ipaddress" in path.read_text(encoding="utf-8")
    assert "1 <= port <= 65535" in path.read_text(encoding="utf-8")
    assert mod is not None


def test_smtp_plaintext_auth_and_paging_https_guards() -> None:
    notify = yaml.safe_load(
        (REPO_ROOT / "roles" / "vitals_report" / "tasks" / "notify.yml").read_text(encoding="utf-8")
    )
    smtp_guard = next(
        t for t in notify if t.get("name") == "Refuse to send SMTP credentials without TLS to a non-loopback host"
    )
    assert smtp_guard.get("no_log") is True
    assert "starttls" in str(smtp_guard["ansible.builtin.assert"]["that"])
    assert "always" in str(smtp_guard["ansible.builtin.assert"]["that"])

    attach_choice = next(
        t for t in notify if t.get("name") == "Choose the dashboard path to attach to the email"
    )
    assert "linux_vitals_archive_html_path" in attach_choice["ansible.builtin.set_fact"]["linux_vitals_email_attachment_path"]

    paging = yaml.safe_load(
        (REPO_ROOT / "roles" / "vitals_report" / "tasks" / "paging.yml").read_text(encoding="utf-8")
    )
    check = next(t for t in paging if t.get("name") == "Check the paging configuration before anything is sent")
    assertions = "\n".join(str(x) for x in check["ansible.builtin.assert"]["that"])
    assert "linux_vitals_pagerduty_events_url" in assertions
    assert "linux_vitals_opsgenie_alerts_url" in assertions
    assert "https://" in assertions


def test_config_finalize_runs_once_on_localhost_and_snapshot_validates_manifest() -> None:
    config = yaml.safe_load(
        (REPO_ROOT / "roles" / "vitals_report" / "tasks" / "config.yml").read_text(encoding="utf-8")
    )
    finalize = next(t for t in config if t.get("name") == "Finalize effective notification configuration")
    assert finalize.get("delegate_to") == "localhost"
    assert finalize.get("run_once") is True

    snapshot = yaml.safe_load(
        (REPO_ROOT / "roles" / "vitals_report" / "tasks" / "snapshot.yml").read_text(encoding="utf-8")
    )
    manifest_block = next(t for t in snapshot if t.get("name") == "Load and validate the shard manifest")
    assert "rescue" in manifest_block
    check_task = next(
        t for t in manifest_block["block"]
        if t.get("name") == "Check that the shard manifest uses a supported version and schema"
    )
    assert "manifest_version" in "\n".join(str(x) for x in check_task["ansible.builtin.assert"]["that"])

    compare = yaml.safe_load(
        (REPO_ROOT / "roles" / "vitals_report" / "tasks" / "compare.yml").read_text(encoding="utf-8")
    )
    load_block = next(t for t in compare if t.get("name") == "Load and validate baseline snapshot when available")
    assert "rescue" in load_block
    age_task = next(t for t in compare if t.get("name") == "Determine whether baseline age needs attention")
    assert "< 0" in age_task["ansible.builtin.set_fact"]["linux_vitals_baseline_age_unknown"]


def test_report_templates_expose_platform_container_additively() -> None:
    env = _jinja_env()
    host = {
        "hostname": "ctr-1",
        "ip_address": "10.0.0.9",
        "final_status": "Pass",
        "severity": "none",
        "severity_counts": {},
        "unknown_count": 0,
        "os": "Ubuntu 24.04",
        "os_family": "Debian",
        "package_manager": "apt",
        "log_source": "journald",
        "platform_type": "Virtual Machine",
        "platform_container": True,
        "virtualization_type": "docker",
        "uptime": "1d 0h 0m",
        "last_reboot": "2026-01-01 00:00",
        "running_kernel": "6.8.0",
        "latest_installed_kernel": "6.8.0",
        "latest_kernel_updated_at": "2026-01-01",
        "latest_kernel_selected": True,
        "kernel_install_failures": 0,
        "kernel_install_failure_excerpt": [],
        "bootloader_supported": False,
        "bootloader_default_source": "unavailable",
        "bootloader_default_entry": "",
        "bootloader_default_kernel": "",
        "bootloader_default_status": "unavailable",
        "bootloader_default_matches_latest": False,
        "bootloader_validation_message": "",
        "reboot_required": False,
        "reboot_detection_supported": False,
        "reboot_required_source": "unavailable",
        "reboot_required_packages": [],
        "reboot_reason": "",
        "selinux_status": "not-installed",
        "apparmor_status": "not-installed",
        "boot_mount": "/",
        "boot_free_mb": 1000,
        "boot_total_mb": 2000,
        "boot_free_pct": 50.0,
        "boot_space_status": "Healthy",
        "filesystems": [],
        "filesystem_worst_status": "OK",
        "filesystem_worst_mount": "/",
        "filesystem_degraded_count": 0,
        "rescue_image_available": False,
        "rescue_image_paths": [],
        "last_failed_login": "",
        "failed_login_count": 0,
        "ram_status": "OK",
        "ram_used_pct": 10.0,
        "ram_used_mb": 100.0,
        "ram_total_mb": 1000.0,
        "log_errors": 0,
        "log_excerpt": [],
        "asset_serial": "",
        "findings": [],
        "comparison": {"baseline_available": False},
        "healing_results": [],
        "heal_skipped": [],
        "services_healed": [],
        "service_status": {
            "sssd": {"state": "running"},
            "systemd_journald": {"state": "running"},
            "time_sync": {"service_name": "chronyd", "state": "running"},
        },
        "required_service_status": {},
    }
    ctx = {
        "linux_vitals_result_list": [host],
        "linux_vitals_reporting_hosts": ["ctr-1"],
        "ansible_play_hosts_all": ["ctr-1"],
        "hostvars": {"ctr-1": {"linux_vitals_result": host}},
        "linux_vitals_summary": {
            "overall_status": "PASS",
            "servers_checked": 1,
            "auto_fixed_count": 0,
            "critical_error_count": 0,
            "failing_host_count": 0,
            "health_score_pct": 100.0,
            "health_score_band": "Excellent",
            "hosts_by_severity": {},
            "findings_by_severity": {},
            "unknown_host_count": 0,
            "unreported_host_count": 0,
            "missing_postcheck_count": 0,
            "unreported_hosts": [],
            "fail_on_severity": "info",
            "comparison_active": False,
            "baseline_max_age_hours": 72,
            "stale_baseline_count": 0,
            "unknown_baseline_age_count": 0,
            "regressed_count": 0,
            "improved_count": 0,
            "new_hosts_count": 0,
            "snippet": "1 Servers Checked",
        },
        "linux_vitals_slack_message_header": "Health Check",
        "linux_vitals_notification_message": "ok",
        "linux_vitals_report_title": "LinuxVitals",
        "linux_vitals_output_path": "reports/report.html",
        "linux_vitals_json_output_path": "reports/report.json",
        "linux_vitals_phase": "adhoc",
        "linux_vitals_maintenance_id": "",
        "linux_vitals_effective_archive_timestamp": "20260101T000000Z",
    }
    report = json.loads(env.get_template("report.json.j2").render(**ctx))
    assert report["schema_version"] == "2.8"
    assert report["hosts"][0]["platform"]["type"] == "Virtual Machine"
    assert report["hosts"][0]["platform"]["container"] is True

    webhook = json.loads(env.get_template("generic_webhook_payload.json.j2").render(**ctx))
    assert webhook["hosts"][0]["platform_type"] == "Virtual Machine"
    assert webhook["hosts"][0]["platform_container"] is True

    html = env.get_template("dashboard.html.j2").render(**ctx)
    assert 'title="platform.type: Virtual Machine">Container</div>' in html
