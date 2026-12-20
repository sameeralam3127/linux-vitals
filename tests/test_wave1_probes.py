"""Shell-level and template regression tests for Wave 1 fixes (#235, #236, #237, #245)."""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader

from test_templates import REPO_ROOT

TASKS_DIR = REPO_ROOT / "roles" / "vitals_scan" / "tasks"
TEMPLATES_DIR = REPO_ROOT / "roles" / "vitals_report" / "templates"


def _extract_shell_script(task_file: Path, task_name: str) -> str:
    tasks = yaml.safe_load(task_file.read_text(encoding="utf-8"))
    for task in tasks:
        if task.get("name") == task_name:
            argv = task["ansible.builtin.command"]["argv"]
            assert argv[0] == "sh" and argv[1] == "-c"
            return argv[2]
    raise AssertionError(f"task {task_name!r} not found in {task_file}")


def _write_stub(bin_dir: Path, name: str, body: str) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    path = bin_dir / name
    path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def _parse_kv(stdout: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _run_script(script: str, bin_dir: Path, *, extra_env: dict[str, str] | None = None) -> dict[str, str]:
    # Isolate PATH to the stub dir plus standard POSIX utilities.
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "LC_ALL": "C",
    }
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        ["sh", "-c", script],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return _parse_kv(proc.stdout)


# ---------------------------------------------------------------------------
# firewall.yml (#235)
# ---------------------------------------------------------------------------

def test_firewalld_stopped_exit_252_reports_inactive(tmp_path: Path) -> None:
    script = _extract_shell_script(TASKS_DIR / "firewall.yml", "Collect firewall state")
    stubs = tmp_path / "bin"
    _write_stub(stubs, "firewall-cmd", "echo 'not running'\nexit 252")

    res = _run_script(script, stubs)
    assert res["supported"] == "true"
    assert res["active"] == "false"
    assert res["source"] == "firewalld"
    assert res["detail"] == "not running"


# ---------------------------------------------------------------------------
# deleted_libs.yml (#237)
# ---------------------------------------------------------------------------

def test_deleted_libs_matches_linux_deleted_and_prelink_rows(tmp_path: Path) -> None:
    script = _extract_shell_script(
        TASKS_DIR / "deleted_libs.yml",
        "Collect processes holding deleted shared libraries open",
    )
    stubs = tmp_path / "bin"
    _write_stub(stubs, "id", "echo 0")
    _write_stub(
        stubs,
        "lsof",
        """cat <<'EOF'
lsof: WARNING: can't stat() fuse.portal file system
COMMAND   PID USER  FD   TYPE DEVICE SIZE/OFF NLINK NODE NAME
nginx    1234 root DEL    REG    8,1        0     0  111 /usr/lib/x86_64-linux-gnu/libc.so.6 (deleted)
sshd     5678 root DEL    REG    8,1        0     0  222 /lib64/libssl.so.3;65a1b2c3 (deleted)
python   9012 root  3u    REG    8,1        0     0  333 /tmp/app.log (deleted)
EOF
exit 0""",
    )

    res = _run_script(script, stubs)
    assert res["supported"] == "true"
    assert res["processes"] == "1234:nginx,5678:sshd"


def test_deleted_libs_non_root_empty_reports_unsupported(tmp_path: Path) -> None:
    script = _extract_shell_script(
        TASKS_DIR / "deleted_libs.yml",
        "Collect processes holding deleted shared libraries open",
    )
    stubs = tmp_path / "bin"
    _write_stub(stubs, "id", "echo 1000")
    _write_stub(stubs, "lsof", "exit 1")

    res = _run_script(script, stubs)
    assert res["supported"] == "false"
    assert "root" in res["detail"]


# ---------------------------------------------------------------------------
# reboot_probes.yml (SUSE zypper failure masking, #245)
# ---------------------------------------------------------------------------

def test_suse_zypper_error_reports_unsupported_not_clean(tmp_path: Path) -> None:
    script = _extract_shell_script(
        TASKS_DIR / "reboot_probes.yml",
        "Check if reboot is recommended on SUSE family",
    )
    stubs = tmp_path / "bin"
    _write_stub(stubs, "zypper", "echo 'System management is locked' >&2\nexit 7")

    res = _run_script(script, stubs)
    assert res["supported"] == "false"
    assert res["detected"] == "false"
    assert res["source"] == "zypper-needs-rebooting"
    assert "7" in res["detail"]
    assert "locked" in res["detail"]


# ---------------------------------------------------------------------------
# Unknown reboot_required rendering across templates (#245)
# ---------------------------------------------------------------------------

def test_unknown_reboot_required_is_never_rendered_as_no() -> None:
    import json as _json
    from datetime import datetime, timezone

    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)))
    env.tests["mapping"] = lambda v: isinstance(v, dict)
    env.filters["basename"] = os.path.basename
    env.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).lower() in {"true", "yes", "1", "on"}
    env.filters["to_json"] = _json.dumps
    env.globals["now"] = lambda utc=False, fmt=None: (
        datetime.now(timezone.utc if utc else None).strftime(fmt) if fmt else datetime.now(timezone.utc if utc else None)
    )
    host = {
        "hostname": "host-u",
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
        "reboot_required": None,
        "reboot_reason": "needs-restarting failed",
        "reboot_required_source": "needs-restarting-missing",
        "reboot_detection_supported": False,
        "boot_space_status": "Healthy",
        "boot_free_pct": 80,
        "ram_used_pct": 25,
        "ram_status": "OK",
        "failed_login_count": 0,
        "final_status": "Fail",
        "severity": "warning",
        "unknown_count": 1,
        "findings": [
            {
                "id": "reboot_required",
                "message": "Reboot state could not be determined",
                "status": "unknown",
                "severity": "warning",
                "reason": "needs-restarting is missing",
            }
        ],
        "comparison": {"baseline_available": False},
        "healing_results": [],
        "heal_skipped": [],
        "services_healed": [],
        "filesystems": [],
    }
    ctx = {
        "linux_vitals_result_list": [host],
        "linux_vitals_reporting_hosts": ["host-u"],
        "ansible_play_hosts_all": ["host-u"],
        "hostvars": {"host-u": {"linux_vitals_result": host}},
        "linux_vitals_summary": {
            "overall_status": "FAIL",
            "servers_checked": 1,
            "auto_fixed_count": 0,
            "critical_error_count": 1,
            "unreported_host_count": 0,
            "unreported_hosts": [],
            "snippet": "1 failing host",
            "comparison_active": False,
            "findings_by_severity": {"critical": 0, "warning": 1, "info": 0},
            "hosts_by_severity": {"critical": 0, "warning": 1, "info": 0},
            "health_score_pct": 0.0,
        },
        "linux_vitals_slack_message_header": "Health Check",
        "linux_vitals_slack_message_footer": "",
        "linux_vitals_slack_include_host_breakdown": True,
        "linux_vitals_slack_max_hosts": 20,
        "linux_vitals_output_path": "reports/report.html",
        "linux_vitals_email_attach_dashboard": False,
        "linux_vitals_report_title": "LinuxVitals",
        "linux_vitals_phase": "adhoc",
    }

    slack_txt = env.get_template("slack_message.txt.j2").render(**ctx)
    assert "Reboot: Unknown" in slack_txt
    assert "Reboot: No" not in slack_txt

    email_txt = env.get_template("email_message.txt.j2").render(**ctx)
    assert "unknown" in email_txt.lower()

    email_html = env.get_template("email_message.html.j2").render(**ctx)
    assert ">Unknown</td>" in email_html

    dashboard = env.get_template("dashboard.html.j2").render(**ctx)
    assert "Reboot required: Unknown" in dashboard
    assert 'data-sort-reboot="1"' in dashboard


# ---------------------------------------------------------------------------
# Tag separation (#138, #245)
# ---------------------------------------------------------------------------

def test_notifications_and_paging_are_not_tagged_reporting() -> None:
    report_main = yaml.safe_load(
        (REPO_ROOT / "roles" / "vitals_report" / "tasks" / "main.yml").read_text(encoding="utf-8")
    )
    for task in report_main:
        inc = task.get("ansible.builtin.include_tasks", {})
        if inc.get("file") in {"notify.yml", "paging.yml"}:
            assert "reporting" not in task.get("tags", []), f"{inc['file']} must not carry reporting tag"
            assert "reporting" not in inc.get("apply", {}).get("tags", [])

    for name in ("notify.yml", "paging.yml"):
        tasks = yaml.safe_load((REPO_ROOT / "roles" / "vitals_report" / "tasks" / name).read_text(encoding="utf-8"))
        for task in tasks:
            assert "reporting" not in task.get("tags", []), f"{name}: {task.get('name')} carries reporting tag"
