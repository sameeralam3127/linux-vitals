"""Tests for state-based kernel_install_failures detection (#120).

Exercises the real `kernel_install_probe.sh` script against synthetic /boot,
/efi, and /lib/modules trees (via root-prefix rewriting, as in
`test_reboot_detection.py`), and exercises `kernel_install_facts.yml` and the
report templates through `ansible-playbook`.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from shutil import which

import pytest
import yaml

from scan_tasks import scan_task
from test_discovery_facts import _run_playbook
from test_templates import PLAYBOOK, REPO_ROOT, _ansible_playbook_bin, _base_env

PROBE_SCRIPT = (
    REPO_ROOT / "roles" / "vitals_scan" / "files" / "kernel_install_probe.sh"
)
ROOTED_PATHS = re.compile(r"(?<![\w$/])/(lib/modules|boot|efi)\b")


def _run_probe(root: Path, os_family: str) -> dict[str, str]:
    shell = which("dash") or which("sh")
    assert shell, "POSIX sh is required"
    script = ROOTED_PATHS.sub(
        lambda m: f"{root}/{m.group(1)}", PROBE_SCRIPT.read_text(encoding="utf-8")
    )
    completed = subprocess.run(
        [shell, "-c", script, "linux-vitals-kernel-install", os_family],
        capture_output=True,
        text=True,
        check=True,
    )
    return dict(
        line.split("=", 1)
        for line in completed.stdout.splitlines()
        if "=" in line
    )


def _write(path: Path, content: str = "data", mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    if mode is not None:
        path.chmod(mode)


def _seed_complete_debian(root: Path, ver: str = "6.8.0-45-generic") -> None:
    _write(root / f"lib/modules/{ver}/modules.dep", "kernel/foo.ko:\n")
    _write(root / f"boot/vmlinuz-{ver}", "kernel-image")
    _write(root / f"boot/initrd.img-{ver}", "initramfs-bytes")
    _write(
        root / "boot/grub/grub.cfg",
        f"menuentry 'Ubuntu' {{\n  linux /boot/vmlinuz-{ver} root=/dev/sda1\n}}\n",
    )


def _seed_complete_redhat_bls(
    root: Path, ver: str = "5.14.0-427.13.1.el9_4.x86_64"
) -> None:
    _write(root / f"lib/modules/{ver}/modules.dep", "kernel/foo.ko:\n")
    _write(root / f"boot/vmlinuz-{ver}", "kernel-image")
    _write(root / f"boot/initramfs-{ver}.img", "initramfs-bytes")
    _write(
        root / f"boot/loader/entries/abcd-{ver}.conf",
        f"title Rocky Linux ({ver})\nversion {ver}\n"
        f"linux /vmlinuz-{ver}\ninitrd /initramfs-{ver}.img\n",
    )
    _write(root / "boot/grub2/grub.cfg", "insmod blscfg\nblscfg\n")


def _seed_complete_suse(
    root: Path, ver: str = "6.4.0-150600.23.22-default"
) -> None:
    _write(root / f"lib/modules/{ver}/modules.dep", "kernel/foo.ko:\n")
    _write(root / f"boot/vmlinuz-{ver}", "kernel-image")
    _write(root / f"boot/initrd-{ver}", "initramfs-bytes")
    _write(
        root / "boot/grub2/grub.cfg",
        f"menuentry 'openSUSE Leap' {{\n  linux /boot/vmlinuz-{ver} root=/dev/sda2\n}}\n",
    )


# ---------------------------------------------------------------------------
# Complete installs across layouts
# ---------------------------------------------------------------------------

def test_complete_debian_grub_install(tmp_path: Path) -> None:
    _seed_complete_debian(tmp_path)
    out = _run_probe(tmp_path, "Debian")
    assert out["kernel"] == "6.8.0-45-generic"
    assert out["layout"] == "grub"
    assert out["initramfs_status"] == "present"
    assert out["modules_dep_status"] == "present"
    assert out["bootloader_entry_status"] == "present"
    assert out["reason"] == ""


def test_complete_redhat_bls_install(tmp_path: Path) -> None:
    _seed_complete_redhat_bls(tmp_path)
    out = _run_probe(tmp_path, "RedHat")
    assert out["kernel"] == "5.14.0-427.13.1.el9_4.x86_64"
    assert out["layout"] == "grub"
    assert out["initramfs_status"] == "present"
    assert out["modules_dep_status"] == "present"
    assert out["bootloader_entry_status"] == "present"
    assert out["reason"] == ""


def test_complete_suse_grub_install(tmp_path: Path) -> None:
    _seed_complete_suse(tmp_path)
    out = _run_probe(tmp_path, "Suse")
    assert out["kernel"] == "6.4.0-150600.23.22-default"
    assert out["layout"] == "grub"
    assert out["initramfs_status"] == "present"
    assert out["modules_dep_status"] == "present"
    assert out["bootloader_entry_status"] == "present"
    assert out["reason"] == ""


def test_submenu_entry_in_grub_cfg_counts_as_present(tmp_path: Path) -> None:
    ver = "6.8.0-45-generic"
    _write(tmp_path / f"lib/modules/{ver}/modules.dep", "ok\n")
    _write(tmp_path / f"boot/vmlinuz-{ver}", "kernel")
    _write(tmp_path / f"boot/initrd.img-{ver}", "initrd")
    _write(
        tmp_path / "boot/grub/grub.cfg",
        "submenu 'Advanced options' {\n"
        f"\tmenuentry 'Ubuntu, with Linux {ver}' {{\n"
        f"\t\tlinux /boot/vmlinuz-{ver} ro\n"
        "\t}\n}\n",
    )
    out = _run_probe(tmp_path, "Debian")
    assert out["bootloader_entry_status"] == "present"


def test_systemd_boot_layout_is_recognised(tmp_path: Path) -> None:
    ver = "6.10.10-200.fc40.x86_64"
    _write(tmp_path / f"lib/modules/{ver}/modules.dep", "ok\n")
    _write(tmp_path / "boot/efi/loader/loader.conf", "default abcd-*\n")
    _write(
        tmp_path / f"boot/efi/loader/entries/abcd-{ver}.conf",
        f"title Fedora\nlinux /abcd/{ver}/linux\ninitrd /abcd/{ver}/initrd\n",
    )
    _write(tmp_path / f"boot/efi/abcd/{ver}/linux", "kernel")
    _write(tmp_path / f"boot/efi/abcd/{ver}/initrd", "initrd-bytes")
    out = _run_probe(tmp_path, "RedHat")
    assert out["layout"] == "systemd-boot"
    assert out["initramfs_status"] == "present"
    assert out["bootloader_entry_status"] == "present"
    assert out["reason"] == ""


def test_uki_bls_entry_and_autodiscovered_uki_are_recognised(tmp_path: Path) -> None:
    ver = "6.10.10-200.fc40.x86_64"
    _write(tmp_path / f"lib/modules/{ver}/modules.dep", "ok\n")
    _write(tmp_path / "efi/loader/loader.conf", "timeout 3\n")
    _write(tmp_path / f"efi/EFI/Linux/abcd-{ver}.efi", "uki-bundle")
    out = _run_probe(tmp_path, "RedHat")
    assert out["layout"] == "uki"
    assert out["initramfs_status"] == "bundled"
    assert out["bootloader_entry_status"] == "present"
    assert out["reason"] == ""


def test_unrecognised_uki_reports_unknown_never_fails(tmp_path: Path) -> None:
    ver = "6.10.10-200.fc40.x86_64"
    _write(tmp_path / f"lib/modules/{ver}/modules.dep", "ok\n")
    _write(tmp_path / "efi/EFI/Linux/custom-linux.efi", "uki-bundle")
    out = _run_probe(tmp_path, "RedHat")
    assert out["layout"] == "uki"
    assert out["initramfs_status"] == "unknown"
    assert out["bootloader_entry_status"] == "unknown"
    assert "unified kernel image" in out["reason"]


# ---------------------------------------------------------------------------
# Broken installs (missing / empty artefacts)
# ---------------------------------------------------------------------------

def test_missing_initramfs_detected(tmp_path: Path) -> None:
    _seed_complete_debian(tmp_path)
    (tmp_path / "boot/initrd.img-6.8.0-45-generic").unlink()
    out = _run_probe(tmp_path, "Debian")
    assert out["initramfs_status"] == "missing"
    assert out["modules_dep_status"] == "present"
    assert out["bootloader_entry_status"] == "present"


def test_zero_size_initramfs_detected(tmp_path: Path) -> None:
    _seed_complete_redhat_bls(tmp_path)
    (tmp_path / "boot/initramfs-5.14.0-427.13.1.el9_4.x86_64.img").write_bytes(b"")
    out = _run_probe(tmp_path, "RedHat")
    assert out["initramfs_status"] == "empty"


def test_missing_modules_dep_detected(tmp_path: Path) -> None:
    _seed_complete_suse(tmp_path)
    (tmp_path / "lib/modules/6.4.0-150600.23.22-default/modules.dep").unlink()
    out = _run_probe(tmp_path, "Suse")
    assert out["kernel"] == "6.4.0-150600.23.22-default"
    assert out["modules_dep_status"] == "missing"


def test_missing_bootloader_entry_and_prefix_mismatch(tmp_path: Path) -> None:
    ver = "6.8.0-4"
    _write(tmp_path / f"lib/modules/{ver}/modules.dep", "ok\n")
    _write(tmp_path / f"boot/vmlinuz-{ver}", "kernel")
    _write(tmp_path / f"boot/initrd.img-{ver}", "initrd")
    # Only 6.8.0-45-generic is in grub.cfg -- must not match 6.8.0-4.
    _write(
        tmp_path / "boot/grub/grub.cfg",
        "menuentry 'Ubuntu' {\n  linux /boot/vmlinuz-6.8.0-45-generic\n}\n",
    )
    out = _run_probe(tmp_path, "Debian")
    assert out["bootloader_entry_status"] == "missing"


def test_container_without_installed_kernel_is_not_checked(tmp_path: Path) -> None:
    (tmp_path / "lib/modules").mkdir(parents=True)
    out = _run_probe(tmp_path, "Debian")
    assert out["kernel"] == ""
    assert out["layout"] == "none"
    assert out["initramfs_status"] == "not-checked"
    assert out["modules_dep_status"] == "not-checked"
    assert out["bootloader_entry_status"] == "not-checked"


# ---------------------------------------------------------------------------
# Permissions (stat works without file read; unreadable config -> unknown)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses DAC permission checks")
def test_unreadable_initramfs_file_inside_searchable_boot_still_stats(tmp_path: Path) -> None:
    _seed_complete_redhat_bls(tmp_path)
    initrd = tmp_path / "boot/initramfs-5.14.0-427.13.1.el9_4.x86_64.img"
    initrd.chmod(0o000)
    try:
        out = _run_probe(tmp_path, "RedHat")
        assert out["initramfs_status"] == "present"
        assert out["bootloader_entry_status"] == "present"
    finally:
        initrd.chmod(0o644)


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses DAC permission checks")
def test_unreadable_grub_cfg_reports_unknown(tmp_path: Path) -> None:
    _seed_complete_debian(tmp_path)
    cfg = tmp_path / "boot/grub/grub.cfg"
    cfg.chmod(0o000)
    try:
        out = _run_probe(tmp_path, "Debian")
        assert out["bootloader_entry_status"] == "unknown"
        assert "grub.cfg" in out["reason"]
    finally:
        cfg.chmod(0o644)


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses DAC permission checks")
def test_unreadable_bls_entries_dir_reports_unknown(tmp_path: Path) -> None:
    _seed_complete_redhat_bls(tmp_path)
    entries = tmp_path / "boot/loader/entries"
    entries.chmod(0o000)
    try:
        out = _run_probe(tmp_path, "RedHat")
        assert out["bootloader_entry_status"] == "unknown"
        assert "loader/entries" in out["reason"]
    finally:
        entries.chmod(0o755)


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses DAC permission checks")
def test_unreadable_esp_does_not_mask_missing_entry_in_readable_grub(tmp_path: Path) -> None:
    _seed_complete_debian(tmp_path)
    # Remove the entry from grub.cfg and lock down /boot/efi like a real vfat mount.
    _write(tmp_path / "boot/grub/grub.cfg", "menuentry 'Other' {\n  linux /boot/vmlinuz-1.0\n}\n")
    esp = tmp_path / "boot/efi"
    esp.mkdir(parents=True)
    esp.chmod(0o000)
    try:
        out = _run_probe(tmp_path, "Debian")
        assert out["bootloader_entry_status"] == "missing"
    finally:
        esp.chmod(0o755)


# ---------------------------------------------------------------------------
# Fact evaluation (kernel_install_facts.yml) and report rendering
# ---------------------------------------------------------------------------

def _eval_facts(tmp_path: Path, cmd_result: dict, probe_answered: bool = True) -> dict:
    task = {k: v for k, v in scan_task("Evaluate kernel installation state").items() if k != "tags"}
    tasks = [
        {
            "name": "Seed probe result",
            "ansible.builtin.set_fact": {
                "linux_vitals_kernel_install_cmd": cmd_result,
                "linux_vitals_latest_kernel_probe_answered": probe_answered,
            },
        },
        task,
        {
            "name": "Write result",
            "ansible.builtin.copy": {
                "content": "{{ linux_vitals_kernel_install | to_nice_json }}\n",
                "dest": "{{ output_dir }}/discovery_fact.json",
                "mode": "0644",
            },
        },
    ]
    return _run_playbook(tmp_path, tasks)


def test_facts_confirmed_failure_wins_over_unknown_artefact(tmp_path: Path) -> None:
    stdout = "\n".join([
        "kernel=6.8.0-45-generic",
        "layout=grub",
        "initramfs_status=empty",
        "initramfs_path=/boot/initrd.img-6.8.0-45-generic",
        "modules_dep_status=present",
        "bootloader_entry_status=unknown",
        "reason=cannot read /boot/grub/grub.cfg: permission denied",
    ])
    evaluated = _eval_facts(tmp_path, {"rc": 0, "stdout": stdout, "stdout_lines": stdout.splitlines()})
    assert evaluated["state"] == "incomplete"
    assert evaluated["missing_artefacts"] == ["initramfs"]
    assert evaluated["problems"] == ["initramfs is empty (/boot/initrd.img-6.8.0-45-generic)"]


def test_facts_multiple_missing_artefacts_are_all_named(tmp_path: Path) -> None:
    stdout = "\n".join([
        "kernel=6.8.0-45-generic",
        "layout=grub",
        "initramfs_status=missing",
        "initramfs_path=/boot/initrd.img-6.8.0-45-generic",
        "modules_dep_status=missing",
        "bootloader_entry_status=missing",
        "reason=",
    ])
    evaluated = _eval_facts(tmp_path, {"rc": 0, "stdout": stdout, "stdout_lines": stdout.splitlines()})
    assert evaluated["state"] == "incomplete"
    assert evaluated["missing_artefacts"] == ["initramfs", "modules.dep", "bootloader_entry"]
    assert len(evaluated["problems"]) == 3


def test_facts_failed_or_skipped_probe_is_unknown(tmp_path: Path) -> None:
    assert _eval_facts(tmp_path, {"skipped": True})["state"] == "unknown"
    failed = _eval_facts(tmp_path, {"rc": 2, "stderr": "boom", "stdout_lines": []})
    assert failed["state"] == "unknown"
    assert "exited 2: boom" in failed["reason"]


def test_json_and_dashboard_render_kernel_install_state(tmp_path: Path) -> None:
    fixture_vars = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))[0]["vars"]
    result = dict(fixture_vars["fixture_linux_vitals_result"])
    result["kernel_install_state"] = "incomplete"
    result["kernel_install_missing_artefacts"] = ["initramfs"]
    result["kernel_install_artefacts"] = {
        "layout": "grub",
        "initramfs": "empty",
        "initramfs_path": "/boot/initrd.img-6.8.0-test",
        "modules_dep": "present",
        "bootloader_entry": "present",
    }
    extra_vars = tmp_path / "ki_case.json"
    extra_vars.write_text(json.dumps({"fixture_linux_vitals_result": result}), encoding="utf-8")

    subprocess.run(
        [_ansible_playbook_bin(), str(PLAYBOOK), "-e", f"@{extra_vars}"],
        check=True,
        cwd=REPO_ROOT,
        env=_base_env(tmp_path),
    )

    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    html = (tmp_path / "report.html").read_text(encoding="utf-8")

    kernel = report["hosts"][0]["kernel"]
    assert kernel["install_state"] == "incomplete"
    assert kernel["missing_artefacts"] == ["initramfs"]
    assert kernel["install_artefacts"]["initramfs"] == "empty"
    assert "Install state:" in html
    assert "incomplete" in html
    assert "Kernel/bootloader log matches" in html
