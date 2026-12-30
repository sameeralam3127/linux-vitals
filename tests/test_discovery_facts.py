"""Tests for the discovery-fact bug fixes in `vitals_scan`'s discovery tasks.

Each test extracts the exact Jinja2 expression for the fact under test out
of the real task YAML (rather than duplicating it by hand) and renders it
through `ansible-playbook` with a fresh, minimal `set_fact` task, seeded
with just the input facts that expression depends on. This keeps the tests
tied to the production template text without requiring the rest of
discovery's many prerequisite command results. Tasks are found by name
(`scan_tasks.scan_task`), whichever file under `roles/vitals_scan/tasks/`
holds them.

See CHANGELOG.md for the bugs these facts fix:
- `selinux_status` was reported as an empty string on Debian hosts (no
  `getenforce`) instead of "not-installed".
- The scan crashed on any host without a separate `/boot` mount.
- `last_reboot` was empty when `who -b` returned no boot record.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import yaml

from scan_tasks import scan_task
from test_templates import REPO_ROOT, _ansible_playbook_bin, _base_env


def _extract_set_fact_value(task_name: str, fact_name: str) -> str:
    return scan_task(task_name)["ansible.builtin.set_fact"][fact_name]


def _run_playbook(tmp_path: Path, tasks: list[dict]) -> dict:
    playbook = [
        {
            "name": "Exercise a discovery fact expression in isolation",
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars": {
                "output_dir": "{{ lookup('ansible.builtin.env', 'TEST_OUTPUT_DIR') }}",
            },
            "tasks": tasks,
        }
    ]
    playbook_path = tmp_path / "discovery_fact_case.yml"
    playbook_path.write_text(yaml.safe_dump(playbook, sort_keys=False), encoding="utf-8")

    subprocess.run(
        [_ansible_playbook_bin(), str(playbook_path)],
        check=True,
        cwd=REPO_ROOT,
        env=_base_env(tmp_path),
    )

    return json.loads((tmp_path / "discovery_fact.json").read_text(encoding="utf-8"))


def _dump_task(fact_name: str) -> dict:
    return {
        "name": "Write the result for assertion",
        "ansible.builtin.copy": {
            "content": "{{ {'value': " + fact_name + "} | to_nice_json }}\n",
            "dest": "{{ output_dir }}/discovery_fact.json",
            "mode": "0644",
        },
    }


# ---------------------------------------------------------------------------
# linux_vitals_selinux_status
# ---------------------------------------------------------------------------

def _run_selinux_status(tmp_path: Path, selinux_cmd: dict) -> str:
    expr = _extract_set_fact_value("Finalize extended discovery facts", "linux_vitals_selinux_status")
    tasks = [
        {
            "name": "Seed the getenforce command result for the scenario under test",
            "ansible.builtin.set_fact": {"linux_vitals_selinux_cmd": selinux_cmd},
        },
        {
            "name": "Evaluate linux_vitals_selinux_status",
            "ansible.builtin.set_fact": {"linux_vitals_selinux_status": expr},
        },
        _dump_task("linux_vitals_selinux_status"),
    ]
    return _run_playbook(tmp_path, tasks)["value"]


def test_selinux_status_defaults_to_not_installed_on_empty_stdout(tmp_path: Path) -> None:
    # getenforce is absent on Debian hosts: the command still runs (rc != 0)
    # but stdout is empty. `default('not-installed')` alone only replaces
    # Undefined, not an empty string, which is the bug this fixes.
    status = _run_selinux_status(tmp_path, {"stdout": "", "rc": 127})

    assert status == "not-installed"


def test_selinux_status_defaults_to_not_installed_when_stdout_missing_entirely(
    tmp_path: Path,
) -> None:
    status = _run_selinux_status(tmp_path, {"rc": 127})

    assert status == "not-installed"


def test_selinux_status_reports_enforcing_mode(tmp_path: Path) -> None:
    status = _run_selinux_status(tmp_path, {"stdout": "Enforcing\n", "rc": 0})

    assert status == "Enforcing"


def test_selinux_status_trims_whitespace(tmp_path: Path) -> None:
    status = _run_selinux_status(tmp_path, {"stdout": "  Permissive  \n", "rc": 0})

    assert status == "Permissive"


def test_selinux_status_treats_whitespace_only_stdout_as_not_installed(tmp_path: Path) -> None:
    status = _run_selinux_status(tmp_path, {"stdout": "   \n", "rc": 0})

    assert status == "not-installed"


# ---------------------------------------------------------------------------
# linux_vitals_last_reboot
# ---------------------------------------------------------------------------

def _run_last_reboot(tmp_path: Path, last_reboot_cmd: dict) -> str:
    expr = _extract_set_fact_value("Finalize extended discovery facts", "linux_vitals_last_reboot")
    tasks = [
        {
            "name": "Seed the who -b command result for the scenario under test",
            "ansible.builtin.set_fact": {"linux_vitals_last_reboot_cmd": last_reboot_cmd},
        },
        {
            "name": "Evaluate linux_vitals_last_reboot",
            "ansible.builtin.set_fact": {"linux_vitals_last_reboot": expr},
        },
        _dump_task("linux_vitals_last_reboot"),
    ]
    return _run_playbook(tmp_path, tasks)["value"]


def test_last_reboot_defaults_to_unknown_on_empty_stdout(tmp_path: Path) -> None:
    assert _run_last_reboot(tmp_path, {"stdout": "", "rc": 0}) == "Unknown"


def test_last_reboot_defaults_to_unknown_on_whitespace_only_stdout(tmp_path: Path) -> None:
    assert _run_last_reboot(tmp_path, {"stdout": "   \n", "rc": 0}) == "Unknown"


def test_last_reboot_defaults_to_unknown_when_stdout_missing(tmp_path: Path) -> None:
    assert _run_last_reboot(tmp_path, {"rc": 1}) == "Unknown"


def test_last_reboot_reports_timestamp(tmp_path: Path) -> None:
    result = _run_last_reboot(
        tmp_path, {"stdout": "         system boot  2026-09-24 10:55\n", "rc": 0}
    )

    assert result == "2026-09-24 10:55"


# ---------------------------------------------------------------------------
# linux_vitals_boot_mount
# ---------------------------------------------------------------------------

def _run_boot_mount(
    tmp_path: Path, mounts: list, bootloader_source: str = "grubby"
) -> dict:
    expr = _extract_set_fact_value("Build boot partition facts", "linux_vitals_boot_mount")
    tasks = [
        {
            "name": "Seed ansible_facts.mounts and the bootloader for the scenario under test",
            "ansible.builtin.set_fact": {
                "ansible_facts": {"mounts": mounts},
                "linux_vitals_bootloader_default_source": bootloader_source,
            },
        },
        {
            "name": "Evaluate linux_vitals_boot_mount",
            "ansible.builtin.set_fact": {"linux_vitals_boot_mount": expr},
        },
        _dump_task("linux_vitals_boot_mount"),
    ]
    return _run_playbook(tmp_path, tasks)["value"]


ROOT = {"mount": "/", "size_available": 1000, "size_total": 2000}
BOOT = {"mount": "/boot", "size_available": 100, "size_total": 200}
ESP = {"mount": "/boot/efi", "size_available": 50, "size_total": 100}


def test_boot_mount_does_not_crash_without_any_mounts(tmp_path: Path) -> None:
    # The bug this fixes: chaining two `| first` lookups through
    # `| default(..., true)` raised "No first item, sequence was empty" when
    # neither /boot nor /boot/efi was mounted. With no mount facts at all
    # nothing holds /boot, so it must resolve to an empty mapping.
    result = _run_boot_mount(tmp_path, mounts=[])

    assert result == {}


def test_boot_mount_ignores_mounts_that_do_not_hold_boot(tmp_path: Path) -> None:
    # /bootstrap shares a string prefix with /boot but not a path prefix,
    # and /var cannot hold /boot. A 'N/A' entry (#30) must not crash it.
    result = _run_boot_mount(
        tmp_path,
        mounts=[
            "N/A",
            {"mount": "/var", "size_available": 1, "size_total": 2},
            {"mount": "/bootstrap", "size_available": 1, "size_total": 2},
        ],
    )

    assert result == {}


def test_boot_mount_resolves_a_dedicated_boot_partition(tmp_path: Path) -> None:
    result = _run_boot_mount(tmp_path, mounts=[ROOT, BOOT])

    assert result == BOOT


def test_boot_mount_prefers_boot_over_boot_efi_when_both_are_present(tmp_path: Path) -> None:
    result = _run_boot_mount(tmp_path, mounts=[ROOT, ESP, BOOT])

    assert result == BOOT


def test_boot_mount_measures_root_when_boot_is_on_root_beside_an_esp(tmp_path: Path) -> None:
    # (#142) GRUB with no separate /boot keeps the kernels on /. The ESP
    # mounted at /boot/efi holds only the bootloader, so it must not be
    # what boot space reports.
    result = _run_boot_mount(tmp_path, mounts=[ROOT, ESP])

    assert result == ROOT


def test_boot_mount_measures_root_when_boot_is_on_root_without_an_esp(tmp_path: Path) -> None:
    # (#142) A BIOS host with /boot on / used to report 'not-mounted'.
    result = _run_boot_mount(tmp_path, mounts=[ROOT])

    assert result == ROOT


def test_boot_mount_measures_the_esp_on_systemd_boot(tmp_path: Path) -> None:
    # (#142) systemd-boot installs kernels on the ESP, so there the ESP is
    # the filesystem that fills up, wherever it is mounted.
    efi = {"mount": "/efi", "size_available": 60, "size_total": 100}
    assert _run_boot_mount(tmp_path, [ROOT, ESP], "systemd-boot") == ESP
    assert _run_boot_mount(tmp_path, [ROOT, efi], "systemd-boot") == efi
    esp_at_boot = {"mount": "/boot", "size_available": 70, "size_total": 100}
    assert _run_boot_mount(tmp_path, [ROOT, esp_at_boot], "systemd-boot") == esp_at_boot


def test_boot_mount_on_systemd_boot_without_an_esp_measures_what_holds_boot(
    tmp_path: Path,
) -> None:
    result = _run_boot_mount(tmp_path, [ROOT], "systemd-boot")

    assert result == ROOT


# ---------------------------------------------------------------------------
# linux_vitals_platform_container (#123)
# ---------------------------------------------------------------------------

def _run_platform_container(
    tmp_path: Path,
    virtualization_type: str,
    virtualization_role: str = "guest",
    virtualization_tech_guest: list[str] | None = None,
) -> tuple[bool, str]:
    container_expr = _extract_set_fact_value(
        "Finalize extended discovery facts", "linux_vitals_platform_container"
    )
    platform_type_expr = _extract_set_fact_value(
        "Finalize extended discovery facts", "linux_vitals_platform_type"
    )
    facts: dict = {
        "virtualization_type": virtualization_type,
        "virtualization_role": virtualization_role,
    }
    if virtualization_tech_guest is not None:
        facts["virtualization_tech_guest"] = virtualization_tech_guest
    tasks = [
        {
            "name": "Seed virtualization facts for the scenario under test",
            "ansible.builtin.set_fact": {"ansible_facts": facts},
        },
        {
            "name": "Evaluate container and platform_type facts",
            "ansible.builtin.set_fact": {
                "linux_vitals_platform_container": container_expr,
                "linux_vitals_platform_type": platform_type_expr,
            },
        },
        {
            "name": "Write the result for assertion",
            "ansible.builtin.copy": {
                "content": (
                    "{{ {'container': linux_vitals_platform_container | bool, "
                    "'platform_type': linux_vitals_platform_type} | to_nice_json }}\n"
                ),
                "dest": "{{ output_dir }}/discovery_fact.json",
                "mode": "0644",
            },
        },
    ]
    data = _run_playbook(tmp_path, tasks)
    return data["container"], data["platform_type"]


def test_platform_container_detects_container_runtimes(tmp_path: Path) -> None:
    for vtype in ("docker", "podman", "lxc", "containerd", "container", "systemd-nspawn", "openvz"):
        case_dir = tmp_path / vtype
        case_dir.mkdir()
        is_container, platform_type = _run_platform_container(case_dir, vtype, "guest")
        assert is_container is True, f"{vtype} should be detected as container"
        assert platform_type == "Virtual Machine"


def test_platform_container_detects_virtualization_tech_guest(tmp_path: Path) -> None:
    is_container, platform_type = _run_platform_container(
        tmp_path, "unknown", "guest", ["docker"]
    )
    assert is_container is True
    assert platform_type == "Virtual Machine"


def test_platform_container_is_false_for_vm_and_physical(tmp_path: Path) -> None:
    vm_dir = tmp_path / "vm"
    vm_dir.mkdir()
    is_container, platform_type = _run_platform_container(vm_dir, "kvm", "guest", ["kvm"])
    assert is_container is False
    assert platform_type == "Virtual Machine"

    phys_dir = tmp_path / "physical"
    phys_dir.mkdir()
    is_container, platform_type = _run_platform_container(phys_dir, "NA", "NA", [])
    assert is_container is False
    assert platform_type == "Physical"
