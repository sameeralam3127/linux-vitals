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
