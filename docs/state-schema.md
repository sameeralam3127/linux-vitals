# Collected state schema (`state_schema: 1`)

> **Status: specification, not yet implemented.** Nothing in the collection
> emits this document today. It is the contract the collection/evaluation
> refactor ([#98](https://github.com/sameeralam3127/linux-vitals/issues/98))
> builds against, written before the tasks that produce it, and it is what
> `tests/fixtures/state/` encodes. The shipped report keeps its own
> `schema_version` (`2.7`) — the two version independently, which is the point
> of separating them.

One JSON document per host, produced by the **collect** layer. It records
what was observed. It contains no thresholds, no pass/fail, no severity, and
no finding. Everything needed to decide those lives here; the deciding
happens in the **evaluate** layer, against
the [finding inventory](https://github.com/sameeralam3127/linux-vitals/blob/c9f6921/docs/internal/finding-inventory.md) (archived; tracked in [#98](https://github.com/sameeralam3127/linux-vitals/issues/98)).

## The rule that shapes everything else

**"The probe could not run" and "the probe found nothing" are different
states and must never collapse into the same JSON.**

Today they do collapse, and four findings silently read as a pass when their
input is missing (NOTES 1 in the finding inventory). Every probe below
therefore carries `ran`, `rc`, and `unsupported_reason` alongside its output.
That is what lets the evaluator return `unknown`
([#62](https://github.com/sameeralam3127/linux-vitals/issues/62)) without a
schema bump — the data is already there, nothing is judging it yet.

## Shape

```json
{
  "state_schema": 1,
  "collected_at": "2026-09-26T14:02:11Z",
  "host": {
    "inventory_hostname": "web-01",
    "hostname": "web-01",
    "ip_address": "10.0.3.11",
    "product_serial": "unavailable"
  },
  "platform": {
    "os_family": "Debian",
    "distribution": "Ubuntu",
    "distribution_version": "24.04",
    "kernel": "6.8.0-45-generic",
    "service_mgr": "systemd",
    "uptime_seconds": 184020,
    "virtualization_type": "docker",
    "virtualization_role": "guest"
  },
  "memory": {
    "total_mb": 7938.0,
    "available_mb": 5120.0,
    "free_mb": 3011.0
  },
  "mounts": [
    {"mount": "/boot", "size_available": 201326592, "size_total": 1063256064}
  ],
  "services": {
    "systemd-journald.service": {"state": "running", "status": "enabled"},
    "ssh.service": {"state": "running", "status": "enabled"}
  },
  "probes": {
    "logs": {
      "ran": true, "rc": 0,
      "window": "30 minutes ago",
      "stdout": "2026-09-26T13:58:02+0000 web-01 kernel: ..."
    },
    "audit_logs": {
      "ran": true, "rc": 0,
      "window": "7 days ago",
      "stdout": ""
    },
    "failed_logins":   {"ran": true, "rc": 0, "stdout_lines": []},
    "last_reboot":     {"ran": true, "rc": 0, "stdout": "system boot  2026-09-24 10:03"},
    "installed_kernels": {
      "ran": true, "rc": 0,
      "latest": "6.8.0-45-generic",
      "updated_at": "2026-09-01 04:11:07.000000000 +0000",
      "filtered": true
    },
    "bootloader": {
      "ran": true, "rc": 0,
      "supported": true, "source": "grub-editenv",
      "default_entry": "Ubuntu", "default_kernel": "6.8.0-45-generic",
      "status": "resolved"
    },
    "reboot_required": {
      "ran": true, "rc": 0,
      "supported": true, "detected": false,
      "source": "reboot-required-file", "detail": "", "packages": []
    },
    "selinux":  {"ran": true, "rc": 2, "stdout": "", "unsupported_reason": "getenforce not found"},
    "apparmor": {"ran": true, "rc": 0},
    "rescue_images": {"ran": true, "rc": 0, "stdout_lines": []}
  },
  "healing": null,
  "certificates": null
}
```

## Fields

### `host`, `platform`

Straight from `ansible.builtin.setup` (subsets `min`, `hardware`, `network`,
`virtual`). Copied verbatim; no defaulting, no normalisation.

| Field | Source fact | Consumed by |
| --- | --- | --- |
| `host.inventory_hostname` | Ansible inventory | report identity |
| `host.hostname` | `ansible_facts.hostname` | report identity |
| `host.ip_address` | `ansible_facts.default_ipv4.address` | report identity |
| `host.product_serial` | `ansible_facts.product_serial` | report identity |
| `platform.os_family` | `ansible_facts.os_family` | `selinux_disabled`, `apparmor_disabled`, reboot-probe selection |
| `platform.distribution`, `.distribution_version` | same-named facts | report identity |
| `platform.kernel` | `ansible_facts.kernel` | `kernel_not_latest`, `reboot_required` fallback |
| `platform.service_mgr` | `ansible_facts.service_mgr` | whether the log probes could run |
| `platform.uptime_seconds` | `ansible_facts.uptime_seconds` | report only |
| `platform.virtualization_type`, `.virtualization_role` | same-named facts | report only |

Note `ip_address`, `hostname` and `product_serial` are the only fields
carrying a per-host default today (`unavailable`, `inventory_hostname`).
Defaulting moves to the render layer; collect writes `null` when the fact is
absent.

### `memory`

Raw megabytes only. **`ram_used_pct` is not in this document** — it is
arithmetic the evaluator performs, and `ram_status` is a threshold decision
that has no business in collect.

| Field | Source fact |
| --- | --- |
| `memory.total_mb` | `ansible_facts.memtotal_mb` |
| `memory.available_mb` | `ansible_facts.memavailable_mb`, `null` when absent |
| `memory.free_mb` | `ansible_facts.memfree_mb` |

The current fallback (`memavailable_mb` defaulting to `memfree_mb`) is
evaluator policy, so both values are recorded and neither is chosen here.

### `mounts`

Entries from `ansible_facts.mounts`, **in the order the facts report them**.
Until #30, fixtures only needed to type out `/boot`/`/boot/efi` — the only
mounts anything read — with just `mount`, `size_available` and
`size_total`. `filesystems.yml` now reads every mount, and the extra keys a
real entry can carry: `fstype`, `options` (a comma-separated string, e.g.
`"rw,relatime"` — not a list), `inode_available`, `inode_total`, and `note`
(set instead of the size/inode fields when the per-mount probe timed out). A
fixture mount missing a key behaves exactly as a real one missing it would:
no fstype means the mount is never excluded by type; no options means it is
never flagged read-only; no size or inode data means `filesystem_unavailable`
(`status: unknown`), never 0% free. `mounts` can also hold the bare string
`'N/A'` in place of a dict — a per-mount probe that errored outright, with
no mount name left to report — which `filesystems.yml` counts into
`filesystem_probe_degraded` rather than dropping. Which mount boot space
measures — the one that contains `/boot`, or the ESP on systemd-boot (#142,
`boot_space.yml`) — is a policy and stays in the evaluator, so `/`, `/boot`
and the ESP are all kept when they exist. A fixture for a host with `/boot`
on `/` must include `/`, as a real host's facts would. An empty list means no mounts
were reported at all — which is a real observation, not a missing probe.

### `services`

`ansible_facts.services` reduced to `{state, status}` per unit, keys
unchanged (`sssd.service`, not `sssd`). The whole map is kept rather than the
three units the findings need: unit-name resolution (`sssd.service` vs
`sssd`, the nine time-sync candidates) is evaluator logic, and the heal layer
reads arbitrary units.

### `probes`

Every probe object carries:

| Key | Meaning |
| --- | --- |
| `ran` | `false` only when a `when:` skipped the task. A probe whose binary is missing still ran: `ansible.builtin.command` reports rc 2, and `unsupported_reason` says why. **Neither is a pass.** |
| `rc` | Exit code. `null` when `ran` is `false`. |
| `unsupported_reason` | Free text for why `ran` is `false` or the tool could not answer. `null` otherwise. |

Then per probe:

| Probe | Payload | Backs |
| --- | --- | --- |
| `logs` | `window`, `stdout` | `log_errors` |
| `audit_logs` | `window`, `stdout` | `kernel.install_failures` / `kernel.install_failure_excerpt` (evidence only) |
| `kernel_install` | `kernel`, `layout`, `initramfs_status`, `initramfs_path`, `modules_dep_status`, `bootloader_entry_status`, `reason` | `kernel_install_failures` |
| `failed_logins` | `stdout_lines`; `rc` 3 (no `lastb`), 4 (no `/var/log/btmp`), 5 (`btmp` unreadable) are the probe's own, any other non-zero is `lastb` failing, with `stderr` | `failed_logins` |
| `last_reboot` | `stdout` | report only |
| `installed_kernels` | `latest`, `updated_at`, `filtered` | `kernel_not_latest`, `bootloader_mismatch`, `reboot_required` fallback |
| `bootloader` | `supported`, `source`, `default_entry`, `default_kernel`, `status`, `reason` (only when the boot environment is present but unreadable, #150) | `bootloader_mismatch` |
| `reboot_required` | `supported`, `detected`, `source`, `detail`, `packages[]` | `reboot_required` |
| `selinux` | `stdout` | `selinux_disabled` (`unknown` with a reason when `getenforce` could not answer on a RedHat-family host, #150) |
| `apparmor` | `rc` only — the probe has no output, the exit code *is* the answer: `aa-status --enabled`'s own (0 enabled, 1–3 disabled, 4 unreadable), or 127 when `aa-status` is not installed | `apparmor_disabled` |
| `rescue_images` | `stdout_lines` | report only |
| `pressure` | `load`, `cpus`, `psi`, `psi_reason`, `psi_cpu_some`, `psi_memory_some`, `psi_memory_full`, `psi_io_some`, `psi_io_full`, `swap_total_kb`, `swap_free_kb`, `swap_sample_seconds`, `swap_in_per_sec`, `swap_out_per_sec` | `cpu_load_high`, `pressure_stall_high`, `swap_paging_high` |
| `firewall` | `supported`, `active`, `source`, `detail` | `firewall_inactive` |
| `ssh_hardening` | `supported`, `source`, `detail`, `permitrootlogin`, `passwordauthentication`, `permitemptypasswords` | `ssh_permit_root_login_insecure`, `ssh_password_authentication_enabled`, `ssh_permit_empty_passwords_enabled` |
| `kernel_taint` | `stdout` (the raw `/proc/sys/kernel/tainted` value) | `kernel_tainted` |
| `deleted_libs` | `supported`, `source`, `detail`, `processes[]` (`pid:name`) | `reboot_blocking_deleted_libs` |
| `time_sync` | `stdout`: a `source=` line (`chronyc`, `ntpq`, `timedatectl` or `none`), an `exit=` line (that tool's exit code), then the tool's own output, stdout and stderr together | `time_unsynchronised`, `time_offset_high` |
| `package_updates` | `stdout`: `key=value` lines `source` (`apt`, `dnf5`, `dnf`, `yum`, `zypper` or `none`), `metadata_age_days` (empty when nothing is cached), `updates_exit`, `updates`, `security_exit`, `security`, and `detail` (a failing query's first output line) | `security_updates_pending`, `updates_pending` |

Two deliberate choices:

- **Parsed, not raw text.** `installed_kernels`, `bootloader` and
  `reboot_required` are `key=value` blocks printed by shell scripts. The
  parse is mechanical (`regex_findall('(?m)^latest=(.*)$')` and friends) and
  carries no policy, so it stays in collect and the document holds typed
  fields. The alternative — shipping raw stdout and re-parsing in Python —
  moves shell-output handling into the evaluator for no gain.
- **`window` is recorded.** `linux_vitals_log_window` is a collection
  parameter, not a judgement threshold: it says what was looked at, and a
  finding's evidence is meaningless without it.

`pressure` ([#34](https://github.com/sameeralam3127/linux-vitals/issues/34)) is a `key=value` block too, printed in the order listed.
A value the probe could not read is `null`, never `0`: `psi` is `unsupported`
with the kernel's answer in `psi_reason` on a kernel without PSI, and the two
swap rates are `null` when `swap_sample_seconds` is `0`. Adding the probe
added fields, so `state_schema` stays `1` (see [Versioning](#versioning)).

`time_sync` ([#83](https://github.com/sameeralam3127/linux-vitals/issues/83))
is the exception to "parsed, not raw text": after its two header lines it
holds the raw output of `chronyc -n tracking`, `ntpq -pn` or `timedatectl show
-p NTPSynchronized`. Reading that output means per-tool rules -- the unit,
the sign convention, which row is the selected peer -- so it is evaluator
logic, and a fixture that holds the tool's real output is what tests it.
Adding the probe added a field, so `state_schema` stays `1`.

`reboot_required.packages` is a list here; the probe prints it
comma-separated and `reboot_facts.yml:41` splits it. Same reasoning as above.

`firewall.supported` is `true` even when no firewall tool answered at all --
"nothing is filtering traffic" is a confident, reportable observation
(`firewall_inactive`), not an unknown one. `supported` is `false` only when a
tool was present but could not be asked (for example, a permission error),
which is the genuinely unknown case. `ssh_hardening.supported` is `false`
when `sshd` is missing or `sshd -T` could not run (including a `become`
failure); `deleted_libs.supported` is `false` only when `lsof` itself is
missing or errors outright. `deleted_libs.processes` is a list of `pid:name`
strings, same reasoning as `reboot_required.packages` above.

`logs.stdout` and `audit_logs.stdout` are what those probes print, and since
[#23](https://github.com/sameeralam3127/linux-vitals/issues/23) both filter
on the host: `logs` holds only entries at `linux_vitals_log_priority` or
worse, newest first (`journalctl --reverse`), and `audit_logs` only lines
matching the kernel-failure pattern, oldest first, less Ansible's own
`ansible-<module> Invoked with <args>` log lines
([#133](https://github.com/sameeralam3127/linux-vitals/issues/133)). Each
holds at most `linux_vitals_log_max_lines` lines, the newest ones. A fixture
holds the same, so it never carries a line the probe would not have returned.

### `healing`, `certificates`

Both `null` unless their opt-in role ran.

`certificates` is **reserved and undefined in `state_schema: 1`**.
`vitals_certs` is frozen for the duration of this refactor, so its 8 findings
stay on their current path and are not part of the phase-1 golden net.

`healing` is a genuine wrinkle, recorded here rather than solved:

```json
"healing": {
  "attempts": [{"service": "nginx.service", "restart_failed": false}],
  "services_after": {"nginx.service": {"state": "running", "status": "enabled"}}
}
```

`service_manual_followup` is the one finding that **cannot be evaluated from a
single state document**. `vitals_heal` restarts services between collection
and evaluation, so the finding depends on an action log plus a *second*
observation of the same host. Under the three-layer model that is two state
documents and a diff, not one document. Flagged for the phase-2 design; it
does not block phase 1.

## What is deliberately absent

Each of these exists in the current code and is excluded on purpose, because
each is a judgement:

| Excluded | Currently computed at | Belongs to |
| --- | --- | --- |
| `ram_used_pct`, `ram_status` | `memory.yml:14`, `extended_facts.yml:7` | evaluate |
| `boot_free_pct`, `boot_space_status` | `boot_space.yml` ("Finalize boot space facts") | evaluate |
| `latest_kernel_selected` | `extended_facts.yml:60` | evaluate |
| `apparmor_status` (`enabled`/`disabled`/`not-installed`/`unknown`) | `extended_facts.yml:132` | evaluate |
| `bootloader_default_matches_latest` | `bootloader_facts.yml:6` | evaluate |
| `reboot_required` (the decision, not the probe) | `reboot_facts.yml:58` | evaluate |
| `service_status` three-key map | `services.yml` | evaluate |
| every threshold and severity | `vitals_scan/defaults/main.yml` | rules file |
| `uptime_readable`, `platform_type`, `log_excerpt` | `extended_facts.yml:27`, `:18`, `journal_facts.yml:39` | render |

Excerpts are a render concern: the state document holds full `stdout`, and
truncation to five lines is presentation.

## Test fixtures

`tests/fixtures/state/*.yml` hold one document each under a `state:` key,
with an optional `role_vars:` beside it for fixtures that exercise an
operator setting (a severity override, say) rather than a host condition.
YAML rather than JSON so each fixture can open with the comment saying what
it represents. How they are run is in
[testing.md](testing.md#golden-file-tests).

## Versioning

`state_schema` is an integer, bumped when a field is removed or its meaning
changes. Adding an optional field does not bump it. It is independent of the
report's `schema_version`, and neither implies the other.
