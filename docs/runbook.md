# Operator runbook

What to do when LinuxVitals reports something. One section per finding, each
with what it actually means, how to confirm it independently, and what to do
about it.

[Troubleshooting](troubleshooting.md) is the companion to this: it covers the
tool misbehaving. This covers the *fleet* misbehaving.

## Contents

- [Triage: reading a report in the right order](#triage-reading-a-report-in-the-right-order)
- [Critical findings](#critical-findings)
- [Warning findings](#warning-findings)
- [Informational findings](#informational-findings)
- [Certificate findings](#certificate-findings)
- [Procedures](#procedures)
- [When LinuxVitals is wrong](#when-linuxvitals-is-wrong)

## Triage: reading a report in the right order

The dashboard is a queue, not a list. Work it in this order:

1. **Critical hosts tile.** These have at least one finding that means
   something is broken now, or that you are blind to it. Filter to them with
   the **Critical** severity chip.
2. **Regressed** (postcheck runs only). A host that was passing before your
   maintenance window and is failing after it is the window's fault until
   proven otherwise.
3. **Warning hosts.** Work these in a batch, not one at a time -- most warning
   findings are fleet-wide patterns (a missed reboot wave, a config drift),
   not individual incidents.
4. **Info.** Read weekly. Never page on these.

A few numbers worth checking before you start:

- `summary.unreported_host_count` (the *Not checked* tile). A host that
  could not be scanned is named in `summary.unreported_hosts`, with a status of
  `Unknown` and a reason. Read these first: nothing else in the report says
  anything about them, and the health score and `overall_status` already count
  them against you.
- `summary.servers_checked` against your expected host count. It counts the
  hosts that produced a result; add `unreported_host_count` for what the play
  targeted.
- `summary.fail_on_severity`. If someone raised it, hosts with warnings are
  reported as `Pass`. The severity column still tells the truth; the status
  column is answering a different question.
- `summary.unknown_host_count` (the *Hosts with unknown checks* tile). A
  finding marked `unknown` means the check could not run on that host, so
  nothing is known about what it covers. Read its `reason`, which usually
  names a missing tool or an unreadable file, and fix that first: until it
  runs, the absence of a problem there is not evidence of anything.

## Critical findings

### `ram_critical` -- RAM usage is critical

**Means:** used memory is at or above `linux_vitals_ram_critical_threshold`
(default 95%). The next allocation spike is an OOM kill.

**Confirm:**
```bash
free -m
ps -eo pid,ppid,rss,comm --sort=-rss | head -15
journalctl -k --since "24 hours ago" | grep -i "out of memory\|oom_kill"
```

**Do:** if the journal already shows OOM kills, this is an incident, not a
warning -- find what was killed and whether it restarted. If not, identify the
top consumer. A steadily climbing RSS on one process across several runs is a
leak; compare against the previous archived report rather than guessing.

**Do not** simply raise the threshold to clear the finding. If 95% is genuinely
normal for this host class, set `linux_vitals_ram_critical_threshold` in that
group's `group_vars` and write down why.

### `journald_inactive` -- systemd-journald is not active

**Means:** the host's own logging is down. Every other log-derived finding on
this host is now unreliable, including the absence of findings.

**Confirm:**
```bash
systemctl status systemd-journald
journalctl --disk-usage
df -h /var/log
```

**Do:** most often this is a full `/var/log` or a corrupt journal file.
`journalctl --verify` identifies a bad file; `systemctl restart
systemd-journald` recovers after you have made space. **Treat any other finding
on this host as unproven until logging is back.**

### `service_manual_followup` -- a service requires manual follow-up

**Means:** `vitals_heal` restarted an enabled service that was in a failed
state, and the restart did not hold. The `subject` field names the unit; the
matching entry in `self_healing.healing_results` says why in `reason` and
`detail` (see [Self-healing outcomes](report-guide.md#self-healing-outcomes)):

| `reason` | What happened |
| --- | --- |
| `failed` | It failed again: its start job failed (`detail` then quotes the restart's error), or it came up and failed within the stability window |
| `restarted_during_check` | It came up, crashed, and systemd's `Restart=` brought it back -- it is flapping |
| `restart_error` | `systemctl start` failed without leaving a failed unit -- the unit is missing, or its state could not be read; `detail` has the error |
| `inactive` | It is not running, but did not fail either -- often a unit whose process exited cleanly. A `Type=oneshot` unit that ran to completion is **not** in this group: it is reported `Fixed` with reason `ran_successfully` and raises no finding |
| `not_settled` | Still starting or stopping when the polling budget ran out (finding `status: unknown`) |
| `check_failed` | Its state could not be read after the restart (finding `status: unknown`) |
| `restart_timeout` | The restart did not return within `linux_vitals_heal_restart_timeout` (120 s by default), so the role stopped waiting; systemd was left running the start job (finding `status: unknown`) |

**Confirm:**
```bash
systemctl status <unit>
journalctl -u <unit> --since "1 hour ago" --no-pager
systemctl list-dependencies --failed <unit>
```

**Do:** a unit that fails a clean restart has a real cause -- a config it
cannot parse, a port already bound, a dependency that is itself down, a
filesystem it cannot write. Read the journal from the restart attempt forward.
For `not_settled`, check whether the unit came up after the run: if it did,
it is slow to start, and `linux_vitals_heal_settle_retries` /
`linux_vitals_heal_settle_delay` can give it longer.

For `restart_timeout`, the start job was still running when the role stopped
waiting, so start with `systemctl status <unit>` and the journal from the
restart forward. A unit that is still `activating` is hung on something --
most often a mount, a lock or a metadata endpoint -- and `systemctl
list-jobs` shows the job still queued. A unit that finished after the run is
simply slower than the bound; raise `linux_vitals_heal_restart_timeout` for
that group of hosts, or add the unit to
`linux_vitals_heal_exclude_services` if it should not be restarted
unattended at all.

### `cert_expired` -- a certificate has already expired

See [Certificate findings](#certificate-findings).

### `firewall_inactive` -- no active firewall was detected

**Means:** none of `firewalld`, `ufw`, `nftables` or `iptables` reported an
active, non-empty ruleset. `firewall.source` says which tool answered (or
`none`); `firewall.detail` has the raw answer. `status: unknown` means a
tool was present but could not be asked -- usually a permission error, not
"no firewall" -- check `firewall.detail` for the reason before assuming the
host is exposed.

**Confirm:**
```bash
firewall-cmd --state                  # RHEL family
ufw status verbose                    # Debian family
nft list ruleset; iptables -S         # generic fallback
```

**Do:** if the host is genuinely behind a cloud security group or an
upstream firewall and runs none locally by design, record that rather than
living with a permanent finding:
```yaml
linux_vitals_finding_severity_overrides:
  firewall_inactive: info
```
Otherwise enable and configure the distro's firewall tool before the next
scan.

### `ssh_permit_empty_passwords_enabled` -- sshd allows empty passwords

**Means:** `sshd -T` reports `PermitEmptyPasswords yes` -- an account with no
password set can log in over SSH. There is no legitimate reason for this on
a reachable host.

**Confirm:**
```bash
sshd -T | grep -i permitemptypasswords
awk -F: '($2 == "") {print $1}' /etc/shadow
```

**Do:** set `PermitEmptyPasswords no` (the OpenSSH default) and reload
`sshd`. Then fix any account the second command lists -- a password-less
account is the actual exposure; the setting only controls whether SSH will
use it.

### `filesystem_read_only` -- a filesystem unexpectedly became read-only

One finding per mount, named in `subject`. Always `critical`.

**Means:** the mount is read-only and is not listed in
`linux_vitals_disk_expected_readonly_mounts`. This is almost never
intentional -- the kernel remounts a filesystem read-only after it detects an
I/O error or metadata corruption, specifically to stop making things worse.
Treat this as urgent: every write to that mount is silently failing or has
been failing since the remount, and anything that logs, queues, or persists
state there is now degraded in a way that may not be visible until something
downstream notices missing data.

**Confirm:**
```bash
mount | grep ' ro,\| ro)'
dmesg -T | grep -iE 'remount|read-only|ext4-fs error|i/o error' | tail -40
journalctl -k --since "1 hour ago" | grep -iE 'remount|i/o error'
```

**Do:** identify the underlying disk/volume problem before remounting
read-write -- a remount that just papers over a failing device will flip
back to read-only again. If the mount is *supposed* to be read-only (a
golden image, a read-only root), add it to
`linux_vitals_disk_expected_readonly_mounts` so the finding stops firing for
that mount specifically, rather than overriding the finding's severity for
every host.

## Warning findings

### `reboot_required` -- system reboot is required

**Means:** the distro's own mechanism says a reboot is pending. The
`reboot.source` field names which one fired, and `reboot.pending_packages`
lists what wants it.

**Confirm:** per-distro, and see
[kernel-reboot-detection.md](kernel-reboot-detection.md):
```bash
cat /run/reboot-required.pkgs        # Debian/Ubuntu
needs-restarting -r                  # RHEL family
zypper needs-rebooting               # SUSE
```

**Do:** schedule it. Use the [maintenance window
procedure](#procedure-a-maintenance-window) so you get a before/after
comparison. If a host has been pending for weeks, it is carrying an unpatched
kernel -- treat the age, not the finding, as the signal.

### `kernel_not_latest` / `bootloader_mismatch`

**Means:** `kernel_not_latest` -- a newer kernel is installed than the one
running (usually just a pending reboot). `bootloader_mismatch` -- the default
boot entry does **not** select the newest kernel, so rebooting will *not* fix
it.

**Confirm:**
```bash
uname -r
ls -1 /lib/modules
grubby --default-kernel          # RHEL family
grub2-editenv list               # RHEL family
```

**Do:** `bootloader_mismatch` is the serious one of the pair. Rebooting a host
in this state boots the old kernel and leaves you believing you patched it.
Fix the default entry first (`grubby --set-default`), then reboot.

As an `unknown` finding ([#150](https://github.com/sameeralam3127/linux-vitals/issues/150)),
`bootloader_mismatch` means the boot environment is there but could not be
read -- usually a scan without privileges -- and `kernel_not_latest` with no
`latest` means nobody could list the installed kernels. The finding's `reason`
carries what the tools printed. Fix the privileges, not the kernel:
grant the automation user read access (`/boot` and `/lib/modules`) or run with
`become`. `kernel_not_latest` `unknown` also stops the reboot fallback from
speaking: the report will show `reboot_required_source: unavailable` until the
read works.

### `boot_space_low` -- boot partition free space is low

**Means:** free space on the filesystem the kernels are installed on is below
`linux_vitals_boot_warning_threshold` (default 20%). The next kernel update
will fail partway, which is a far worse state than a full disk. The report's
`boot_space.mount` names that filesystem: `/boot` when it is a separate
mount, `/` when `/boot` lives on the root filesystem, or the EFI system
partition on a systemd-boot host. When it is `/`, freeing space anywhere on
`/` clears the finding, and `filesystem_space_low` usually fires for `/` too.

**Confirm:**
```bash
df -h /boot                      # the filesystem that holds /boot
bootctl --print-esp-path         # systemd-boot: where the ESP is mounted
rpm -q kernel                    # RHEL family
dpkg -l | grep linux-image       # Debian family
```

**Do:** remove old kernels through the package manager, never with `rm`:
```bash
dnf remove --oldinstallonly --setopt installonly_limit=2   # RHEL family
apt autoremove --purge                                     # Debian family
```
Deleting files from `/boot` by hand leaves the package database believing they
are present, and the next update will not regenerate them.

### `filesystem_space_low` -- a filesystem is running out of space

One finding per mount, named in `subject`; raised as `warning` or `critical`
by threshold.

**Means:** a mount's used space is at or above
`linux_vitals_disk_warning_threshold` (default 80%) or
`_critical_threshold` (default 95%). Every real filesystem is in scope except
the pseudo/network ones listed in `linux_vitals_disk_exclude_fstypes`
(`proc`, `sysfs`, `nfs`, and the like; `tmpfs` and `overlay` are deliberately
**kept** in scope); add or remove mounts with
`linux_vitals_disk_include_mounts` / `_exclude_mounts`.

**Confirm:**
```bash
df -h
du -sh /path/to/mount/* | sort -rh | head -20
```

**Do:** find and clear the largest consumer -- logs, core dumps, package
caches, container layers -- rather than growing the volume as a reflex.
A mount that is legitimately full by design should get a per-host threshold
override and a note saying why, the same as a busy CPU host under
`cpu_load_high`.

### `filesystem_inodes_low` -- a filesystem is running out of inodes

One finding per mount, named in `subject`; raised as `warning` or `critical`
by threshold.

**Means:** a mount's used inode count is at or above
`linux_vitals_disk_inode_warning_threshold` / `_critical_threshold`. A
filesystem can read as having plenty of free space and still fail every
write with `No space left on device`, because inodes ran out first -- common
with huge numbers of small files (mail spools, session caches, per-request
temp files that never got cleaned up).

**Confirm:**
```bash
df -i
find /path/to/mount -xdev -printf '%h\n' | sort | uniq -c | sort -rn | head -20
```

**Do:** find and remove the directory tree generating the small files, then
fix whatever is failing to clean up after itself. Reformatting with more
inodes is a last resort and needs a backup/restore window.

### `filesystem_unavailable` -- a filesystem's capacity could not be read

One finding per mount, named in `subject`. `status: unknown` with `reason`.

**Means:** the mount is present but its size or inode facts could not be
read -- for example a `/boot` entry with no size data, which used to be
misread as 0% free and wrongly raise `boot_space_low`; it now surfaces here
instead, with the actual gap named in `reason`.

**Confirm:**
```bash
df -h /path/to/mount
stat -f /path/to/mount
```

**Do:** treat `unknown` the same as any other check that could not run --
under the default `linux_vitals_fail_on_severity`, it still fails the host.
Fix whatever is preventing the read (a stale mount, a disconnected network
share, a device that dropped out), then re-run.

### `filesystem_probe_degraded` -- some filesystem facts could not be read

Host-level, no `subject`, fires at most once per host. `status: unknown`
with `reason` naming how many mounts were affected.

**Means:** one or more mount entries returned unreadable facts during
discovery (a bare string instead of the expected fields) and were folded
into this single finding rather than each raising its own
`filesystem_unavailable`, to avoid flooding a host with near-duplicate
unknowns when the underlying cause is the same for all of them.

**Confirm:** check `filesystem_degraded_count` in the JSON report and look
at the mount list for entries with `status: Unknown`.

**Do:** same as `filesystem_unavailable` -- find the mount(s) behind the
count and fix whatever is blocking the read.

### `sssd_inactive` / `time_sync_absent` / `time_sync_inactive`

**Means:** a service the fleet relies on is not running. Time sync is the one
people under-rate: clock drift breaks TLS validation, Kerberos, log
correlation, and certificate checks, and it does so confusingly.

**Confirm:**
```bash
systemctl status sssd chronyd
chronyc tracking
timedatectl status
```

**Do:** for `sssd`, expect authentication to be failing for directory users
already. For time sync, check drift before restarting -- a host that is hours
out may need `chronyc makestep` rather than a restart.

### `time_unsynchronised` -- the time-sync daemon is running but not synchronised

**Means:** the daemon is up, so `time_sync_inactive` did not fire, but it
reports no selected source: `chronyc` says `Leap status: Not synchronised`,
`ntpq` has no peer tallied `*`, or `timedatectl` says `NTPSynchronized=no`.
The clock is free-running and drifts from here on. The usual causes are
servers that cannot be reached (a firewall or NTP configuration change during
maintenance, a DNS change) or a clock stepped too far for the daemon to
accept.

As `unknown`, no tool could answer, and the `reason` names the tool and the
failure: `chronyc exited 1: 506 Cannot talk to daemon` means chronyd is not
listening on its command socket even though the unit is up;
`no time synchronisation query tool is installed` means the daemon's own
client (`chronyc`, `ntpq`) is missing and so is `timedatectl`.

**Confirm:**
```bash
chronyc -n tracking; chronyc -n sources -v     # chrony: Leap status, and the ^* source
ntpq -pn                                       # ntpd: the * row is the selected peer
timedatectl show -p NTPSynchronized            # systemd-timesyncd
timedatectl timesync-status
```

**Do:** check that each server answers: `chronyc -n sources` shows its reach,
and UDP 123 must be open outbound. Fix the reachability or the configuration,
not the daemon: restarting a daemon that cannot reach a server does not
synchronise it. For `unknown`, install the missing client or find why the
daemon is not answering on its socket (`journalctl -u chronyd`).

### `security_updates_pending` -- security updates are pending

**Means:** the local package cache lists more pending security updates than
`linux_vitals_security_updates_threshold` (default `0`, so any). The message
gives the count and the package manager. On SUSE the count is security
patches, which is how zypper reports security fixes. Before a maintenance
window this is the list the window should apply; after one, it is what the
window missed. The baseline/postcheck comparison shows the finding as
resolved once they are installed.

The scan never refreshes package metadata (no `apt-get update`, `dnf
makecache` or `zypper refresh`): it reads what the host already has cached.
So the count is as fresh as the cache, and when there is no cache, the cache
is older than `linux_vitals_package_metadata_max_age_days` (default 7), or a
query fails, the finding is `unknown` with the reason instead, and both
counts are `null`, never `0`. Typical reasons: `the apt lists are empty` (a
container image, or lists cleaned to save space), `the dnf cache is 30 days
old, older than linux_vitals_package_metadata_max_age_days (7)` (nothing on
the host refreshes it, for example with `dnf-makecache.timer` disabled), or
`zypper list-updates exited 106: ...` (a repository could not be read).

**Confirm:**
```bash
apt list --upgradable 2>/dev/null | grep -- -security   # Debian/Ubuntu
dnf -C updateinfo list --security                      # RHEL, Rocky, Amazon Linux
dnf5 --cacheonly advisory list --security              # Fedora
zypper --no-refresh list-patches --category security   # SUSE
ls -l --time-style=+%F /var/lib/apt/lists /var/cache/dnf /var/cache/libdnf5 /var/cache/zypp/raw 2>/dev/null
```

**Do:** apply the updates in the window (`apt-get upgrade`, `dnf upgrade
--security`, `zypper patch --category security`), then reboot if
`reboot_required` follows. For `unknown`, refresh the metadata the way the
host normally does (`apt-get update`, `dnf makecache`, `zypper refresh`, or
the distro's timer), or raise `linux_vitals_package_metadata_max_age_days` if
the cache is refreshed on a slower schedule on purpose. A higher
`linux_vitals_security_updates_threshold` tolerates a backlog, but a pending
security update is usually the thing worth fixing.

### `updates_pending` -- package updates are pending (opt-in)

**Means:** only raised with `linux_vitals_updates_pending_enabled: true`.
More package updates of any kind are pending than
`linux_vitals_updates_pending_threshold` (default `0`). Severity `info`. It
is off by default because almost every host has some non-security update
pending, and under the default `linux_vitals_fail_on_severity` (`info`) a
default-on finding would fail most of a fleet.

It raises no `unknown` of its own. When the counts could not be made,
`security_updates_pending` already says so, with the reason.

**Confirm:**
```bash
apt-get -s dist-upgrade | grep -c '^Inst '   # Debian/Ubuntu
dnf -C check-update                           # RHEL family (exit 100 = updates)
zypper --no-refresh list-updates              # SUSE
```

**Do:** apply them in a window, or raise the threshold to the backlog you
accept.

### `time_offset_high` -- the clock is offset from its reference

Raised as `warning` or `critical` by threshold.

**Means:** the daemon is synchronised, but `chronyc` or `ntpq` reports the
local clock at least `linux_vitals_time_offset_warning_ms` (default 100 ms)
or `linux_vitals_time_offset_critical_ms` (default 1000 ms) away from its
reference. The message says whether the host is ahead or behind. A healthy
client sits within about 10 ms. Kerberos/SSSD rejects tickets beyond 5
minutes, and log correlation and clustered databases break much sooner.
`systemd-timesyncd` hosts never raise this: `timedatectl` reports no offset.

**Confirm:**
```bash
chronyc -n tracking        # System time: N seconds fast/slow of NTP time
ntpq -pn                   # offset column of the * row, in ms
```

**Do:** a large offset that is shrinking is the daemon slewing after a step
or a resume; re-check in a few minutes. One that holds or grows points at a
bad source, a virtualisation clock problem, or a host suspended and resumed.
`chronyc makestep` corrects it at once, but stepping a clock under running
services can upset them, so do it in the maintenance window.

### `required_service_inactive` -- an operator-declared required service is not active

**Means:** a unit named in `linux_vitals_required_services` -- a fleet's own
must-run service, such as `nginx`, `postgresql`, or `docker` -- is not
running. Same check as `sssd_inactive`/`time_sync_inactive`, just for a name
the operator added rather than one this collection ships.

**Confirm:**
```bash
systemctl status <unit>
journalctl -u <unit> --since "1 hour ago"
```

**Do:** treat it like any other required-service finding -- check why it
stopped before restarting it, since a service that keeps failing on restart
usually has a configuration or dependency problem, not a transient one.

### `failed_units_present` -- enabled units are in a failed state

**Means:** `systemctl --failed` would show at least one unit that
`service_facts` reports as enabled, beyond the handful of required services
this collection checks by name. The finding's count is only the units this
collection could confirm are enabled; disabled and masked units that are
intentionally stopped are excluded, and a crashed unit whose enabled state
could not be read counts toward `failed_unit_count` in the report but not
toward this finding -- see `docs/report-guide.md` for the full field.

**Confirm:**
```bash
systemctl --failed
systemctl is-enabled <unit>
```

**Do:** check each listed unit the same way you would investigate any failed
service -- `journalctl -u <unit>` for why it stopped, then decide whether to
restart it, disable it if it is no longer needed, or leave it for
`vitals_heal` if it is enabled for self-healing.

### `selinux_disabled` / `apparmor_disabled`

**Means:** the host's mandatory access control is off or unavailable.
An `apparmor_disabled` finding with `status: unknown` means something else:
`aa-status` is not installed, or could not read AppArmor's state, so nobody
knows whether it is on -- see its `reason`. Install `apparmor-utils` (or
`apparmor`) and run with `become`.

**Confirm:**
```bash
getenforce; sestatus            # RHEL family
aa-status                       # Debian family
```

**Do:** decide once, per host class, and encode the decision. If a group
genuinely runs without SELinux, record it rather than living with a permanent
finding:
```yaml
linux_vitals_finding_severity_overrides:
  selinux_disabled: info
```
A permanent warning that everyone ignores is worse than no warning.

As an `unknown` finding ([#150](https://github.com/sameeralam3127/linux-vitals/issues/150)),
`selinux_disabled` means `getenforce` could not answer -- the binary is
missing (an image trimmed without `libselinux-utils`) or it failed to report a
mode. The finding's `reason` says so. Install the package; do not encode an
override for it -- an unreadable mode is not "allowed off" the way a disabled
one can be.
### `ssh_permit_root_login_insecure` -- sshd allows root login

**Means:** `sshd -T` reports `PermitRootLogin` is something other than `no`,
`prohibit-password`, or `without-password`. `status: unknown` when the
effective config could not be read -- see [SSH below](#sshd--t-could-not-run).

**Confirm:**
```bash
sshd -T | grep -i permitrootlogin
```

**Do:** set `PermitRootLogin prohibit-password` (key-based root login,
no password) or `no`, and reload `sshd`. If a host genuinely needs
password-based root login (a rescue console, say), record the decision:
```yaml
linux_vitals_finding_severity_overrides:
  ssh_permit_root_login_insecure: info
```

### `ssh_password_authentication_enabled` -- sshd allows password authentication

**Means:** `sshd -T` reports `PasswordAuthentication yes`. Many fleets run
this intentionally (break-glass access, non-key-based onboarding), so it is
a `warning`, not an assumed misconfiguration -- see
[#8](https://github.com/sameeralam3127/linux-vitals/issues/8).

**Confirm:**
```bash
sshd -T | grep -i passwordauthentication
```

**Do:** if key-based auth is the intended posture, set
`PasswordAuthentication no` and reload `sshd`. If password auth is
deliberate, override the severity rather than living with a permanent
warning:
```yaml
linux_vitals_finding_severity_overrides:
  ssh_password_authentication_enabled: info
```

#### `sshd -T` could not run

Both SSH findings go `unknown` together when `sshd -T` could not be read:
`sshd` is not installed (the host may be managed over something other than
OpenSSH), or the command failed -- most commonly because `become` is not
available. `sshd -T` typically needs root to read the host key material it
touches; see [docs/threat-model.md](threat-model.md#become----what-actually-needs-it).
`ssh_hardening.detection_supported` is `false` and `source` says which case
it was.

### `kernel_tainted` -- the kernel is tainted

**Means:** `/proc/sys/kernel/tainted` is non-zero. `kernel_taint.reasons`
decodes the bits the collection recognises (proprietary module loaded, a
module force-loaded or force-unloaded, an out-of-tree module, a live patch,
a prior OOPS/BUG, and others); an empty list with a non-zero value means a
bit this collection does not yet decode is set.

**Confirm:**
```bash
cat /proc/sys/kernel/tainted
dmesg | grep -i taint
lsmod | grep -v '^Module'   # look for out-of-tree / unsigned modules
```

**Do:** a proprietary or out-of-tree module (GPU, RAID, or virtualization
drivers are common culprits) is often expected on a given host class --
record that rather than living with a permanent finding. A taint from a
live OOPS, BUG, or soft lockup is worth investigating: check `dmesg` and the
journal around the time it was set. A reboot clears the flag; it does not
address whatever set it.

### `reboot_blocking_deleted_libs` -- a process is holding a deleted library open

**Means:** after a package update, a running process still has a file
handle open on a shared library (`.so`) that has since been deleted from
disk -- the classic "needs a restart, not just a reboot" state. Distinct
from `reboot_required`: this can fire without a pending kernel update, and
clears as soon as the process restarts. `reboot_blocking_processes.processes`
lists each as `{pid, name}` (never the full command line). `status: unknown`
means `lsof` is not installed.

**Confirm:**
```bash
lsof +L1 | awk 'NR==1 || $NF ~ /\.so(\.[0-9]+)*$/'
```

**Do:** restart the named process (a service restart is usually enough; a
full host reboot is not required just for this). If the list includes a
core system daemon, treat it with the same care as any other service
restart -- check what depends on it first.

### `kernel_install_failures`

**Means:** the latest installed kernel (`latest_installed_kernel`) left an
incomplete state on disk: its initramfs is missing or zero-size,
`/lib/modules/<ver>/modules.dep` is missing (`depmod` did not run), or no
bootloader entry (BLS drop-in or GRUB `menuentry`) exists for it. Often paired
with `boot_space_low` -- a failed kernel install is usually a full `/boot`.

When `status` is `unknown`, an artefact or bootloader configuration could not be
inspected (commonly root-only `/boot/grub2/grub.cfg` or
`/boot/loader/entries` when scanning without `become`, or an unrecognised
UKI/boot layout); see the finding's `reason`. Audit-window journal lines
(`kernel.install_failure_excerpt`) are collected as diagnostic context only and
no longer trigger this finding.

**Confirm:** check the three artefacts for the latest kernel version (`<ver>`)
named in the finding message:
```bash
ver="$(ls -1 /lib/modules | sort -V | tail -n 1)"
stat /boot/initramfs-"$ver".img /boot/initrd.img-"$ver" /boot/initrd-"$ver" 2>/dev/null
ls -l /lib/modules/"$ver"/modules.dep
grep -l "$ver" /boot/loader/entries/*.conf /boot/grub*/grub.cfg 2>/dev/null
```
Also inspect `kernel.install_failure_excerpt` and your package manager log
(`/var/log/dnf.rpm.log`, `/var/log/apt/term.log`, `/var/log/zypp/history`) to
see why the post-install step failed.

**Do:** free space on `/boot` if `boot_space_low` also fired, then regenerate
the missing artefact(s) for `<ver>` and **verify the bootloader entry
afterwards** (a partially installed kernel without an initramfs or `modules.dep`
will fail to boot):
```bash
# RHEL / Rocky / Fedora
depmod -a "$ver"
dracut --force /boot/initramfs-"$ver".img "$ver"
kernel-install add "$ver" /lib/modules/"$ver"/vmlinuz   # or grub2-mkconfig

# Debian / Ubuntu
depmod -a "$ver"
update-initramfs -c -k "$ver"   # or -u if updating an existing empty image
update-grub

# SUSE / openSUSE
depmod -a "$ver"
dracut --force /boot/initrd-"$ver" "$ver"   # or mkinitrd
grub2-mkconfig -o /boot/grub2/grub.cfg
```

### `cpu_load_high` -- CPU load is high for the number of CPUs

Raised as `warning` or `critical` by threshold, so it can sit in either
section of a report.

**Means:** the 5-minute load average divided by the online CPUs is at or above
`linux_vitals_load_warning_threshold` (default 1.5) or
`linux_vitals_load_critical_threshold` (default 3.0). Above 1.0, runnable
tasks are queueing for CPU. On Linux, load also counts tasks blocked on I/O,
so a high load with idle CPUs points at storage, not compute.

**Confirm:**
```bash
uptime; nproc
top -b -n 1 | head -20                 # %us/%sy high = CPU; %wa high = I/O wait
cat /proc/pressure/cpu /proc/pressure/io
```

**Do:** check `pressure_stall_high` on the same host. CPU stall agrees with a CPU
problem; I/O stall with idle CPUs means the load is waiting on disk. Find the
top consumers, then decide between fixing a runaway, rescheduling batch work,
or adding capacity. A host that is busy by design (build agents, batch nodes)
should get its own threshold in `group_vars`, with the reason written down.

### `pressure_stall_high` -- tasks are stalled waiting for CPU, memory or I/O

One finding per resource, named in `subject`; raised as `warning` or
`critical` by threshold.

**Means:** PSI (pressure stall information, kernel 4.20+) shows that for at
least `linux_vitals_psi_warning_threshold` percent (default 25) of the last
minute, some task was waiting for that resource. It measures lost time rather
than utilisation, which makes it the most direct "is this host struggling"
signal Linux has. Memory stall means reclaim or swapping is slowing work down;
I/O stall means storage is the bottleneck.

**Confirm:**
```bash
cat /proc/pressure/cpu /proc/pressure/memory /proc/pressure/io
vmstat 1 5                             # si/so = swapping, wa = I/O wait
```

**Do:** for memory, read it together with `ram_critical` and `swap_paging_high`:
find the process growing, or the host that is undersized. For I/O, find the
busy device and process (`iostat -x 1`, `iotop`). For CPU, see `cpu_load_high`.
Hosts whose kernel has no PSI show *unsupported* in the report and never raise
this finding.

### `swap_paging_high` -- the host is actively swapping

Raised as `warning` or `critical` by threshold.

**Means:** between two reads `linux_vitals_swap_sample_seconds` apart (default
2), the host swapped at least `linux_vitals_swap_rate_warning_threshold` pages
per second in and out combined (default 100, about 400 KB/s). Swap that is
merely in use is normal. Pages moving in and out is what makes a host slow.

**Confirm:**
```bash
vmstat 1 10                            # si/so columns, pages per second
free -m
cat /proc/pressure/memory
```

**Do:** the sample is short, so treat one occurrence as a lead, not a verdict.
Memory `pressure_stall_high` on the same host confirms it is sustained. Then
treat it as memory pressure: find the consumer, add memory, or cap the
workload.

## Informational findings

### `log_errors` -- recent logs contain error entries

**Means:** the journal holds entries at priority `err` or worse
(`linux_vitals_log_priority`) in the log window. Healthy hosts log some of
these routinely, which is why it is `info`.

**Confirm:**
```bash
journalctl --system --since "30 minutes ago" --priority err --no-pager
```

**Do:** read the excerpt in the dashboard before acting. Escalate only if the
count is anomalous for the host, or if the excerpt names a service you care
about. A sudden fleet-wide jump is worth investigating; a steady background
count is not. A count equal to `linux_vitals_log_max_lines` (default `2000`)
means at least that many -- see
[tuning the journal scans](troubleshooting.md#tuning-the-journal-scans-for-chatty-hosts).

**Watch for a false negative:** the finding counts by priority, not wording.
A service that writes its errors to stdout or stderr without a syslog
priority prefix is logged at `info` and is not counted; check that unit
directly with `journalctl -u <unit>`. Warnings are not counted either,
including systemd's `Failed with result '...'` line for a failed unit; set
`linux_vitals_log_priority: warning` to include them.

### `failed_logins` -- recent failed login attempts

**Means:** `lastb` returned entries. Any internet-facing host has these
constantly.

**Do:** check `security.last_failed_login` for the source. Repeated attempts
from one internal address is usually a stale credential in a script, not an
attack.

**`status: unknown`** means the check could not run, and `reason` says which
way:

| `reason` | Do |
| --- | --- |
| `reading /var/log/btmp was denied; this check needs become` | Run with `become` -- set `ansible_become: true` in the inventory. `btmp` is `0600`/`0660 root:utmp`. |
| `/var/log/btmp does not exist, ...` | Nothing on the host records failed logins. Usual on minimal and container images. If you want them recorded, `install -m 0660 -o root -g utmp /dev/null /var/log/btmp`; otherwise retune with `linux_vitals_finding_severity_overrides` and accept the gap knowingly. |
| `lastb is not installed` | Install the package that ships it (`util-linux` on most families). |
| `lastb exited N: ...` | `lastb` itself failed -- often a corrupt `btmp`. Read the stderr in the reason. |

## Certificate findings

From the opt-in `vitals_certs` role. All name the certificate path or the
`host:port` in `subject`.

| Finding | What to do |
| --- | --- |
| `cert_expired` | **Outage in progress or imminent.** Renew and reload now. Clients are already failing. |
| `cert_expiring` (critical) | Inside `linux_vitals_cert_critical_days`. Renew today. |
| `cert_expiring` (warning) | Inside the warning window. Schedule it; check automated renewal is actually running. |
| `cert_served_not_on_disk` | Usually **a service never reloaded after renewal** -- the new certificate is on disk, the old one is still being served. `systemctl reload nginx` (or equivalent) and re-run. |
| `cert_weak_signature` | An MD5/SHA-1 signed certificate. Modern clients reject these. Reissue. |
| `cert_self_signed` | A *served* self-signed certificate. Intentional for internal endpoints; a misconfiguration when public. |
| `cert_weak_tls_version` | The endpoint negotiated below `linux_vitals_cert_minimum_tls_version`. Fix the server config. |
| `cert_endpoint_unreachable` | `status: unknown` -- the endpoint could not be inspected (connection or handshake error in `reason`). Confirm the service is up before assuming a certificate problem. |
| `cert_scan_unavailable` | `status: unknown` -- no `openssl` on the host, so nothing was parsed. Certificate findings are absent, not clean. |

Confirm any of these independently:
```bash
openssl x509 -noout -subject -enddate -in /path/to/cert.pem
openssl s_client -connect host:443 -servername www.example.com </dev/null 2>/dev/null \
  | openssl x509 -noout -subject -enddate -issuer
```

**Renewal does not reload.** `certbot renew` writes new files; most services
keep serving the old certificate until reloaded. `cert_served_not_on_disk`
exists specifically to catch that gap, and it is the most common certificate
incident there is.

## Procedures

### Procedure: a maintenance window

Gives you an automatic before/after comparison, which is the difference
between "the fleet is fine" and "the fleet is as fine as it was this morning".

```bash
MAINT_ID="$(date +%Y-%m-%d)-patch-window"

# 1. Before touching anything.
ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.baseline \
  -e linux_vitals_maintenance_id="$MAINT_ID"

# 2. Do the maintenance.

# 3. After, with the same id.
ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.postcheck \
  -e linux_vitals_maintenance_id="$MAINT_ID"
```

Then read the postcheck dashboard **Regressed** chip first. A host that was
passing and is now failing is the window's fault until proven otherwise. Hosts
marked **New** had no baseline -- they were added mid-window or were
unreachable during the baseline run, and both are worth knowing.

The dashboard and run output show each host's baseline capture time. A warning
marks baselines older than `linux_vitals_baseline_max_age_hours` (72 hours by
default); an older snapshot may belong to a previous window. Set
`linux_vitals_baseline_max_age_hours=0` to suppress warnings for dated baselines
while keeping capture times visible. A snapshot from an older release without
a capture time remains marked as age unknown.

Keep the snapshot directory until the window is signed off. Snapshots are not
pruned by `linux_vitals_report_retention_count`; delete the maintenance-id
directory when you are done.

### Procedure: baseline and postcheck in separate pipeline runs

The procedure above assumes both runs happen on one control node, which keeps
the baseline in `linux_vitals_snapshot_dir` between them. A CI runner or an
AWX/EE pod keeps nothing once the job ends, so the postcheck would find no
baseline and report every host as **New**. Object storage carries the
snapshots from one run to the next.

1. **Install the optional pieces on the control node, or in the execution
   environment.** They are not dependencies of the collection:
   ```bash
   ansible-galaxy collection install 'amazon.aws:>=10.0.0,<11.0.0'
   python3 -m pip install 'boto3>=1.34.0'
   ```
   boto3 has to be importable by the Python that runs tasks delegated to
   `localhost`, which is the one running `ansible-playbook` unless your
   inventory says otherwise.
2. **Give the job credentials through the standard AWS chain**: the
   `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` environment variables, a profile
   (`linux_vitals_storage_profile`), or the runner's instance or pod role. The
   collection has no variable for a key. The policy needs `s3:ListBucket` on the
   bucket and `s3:GetObject` and `s3:PutObject` on `<prefix>/*`.
3. **Set the storage variables once**, in group vars or the job template, so
   both phases use the same bucket and prefix:
   ```yaml
   linux_vitals_storage_enabled: true
   linux_vitals_storage_bucket: ops-maintenance-evidence
   linux_vitals_storage_prefix: linux-vitals/prod
   linux_vitals_storage_region: eu-west-1
   ```
   For MinIO or another S3-compatible store, add
   `linux_vitals_storage_endpoint_url`, and set
   `linux_vitals_storage_server_side_encryption: false` if the store has no key
   management configured.
4. **Run the baseline job, then the postcheck job, with the same maintenance
   id**, exactly as in [a maintenance window](#procedure-a-maintenance-window).
   The baseline run uploads each host's snapshot and its shard manifest. The
   postcheck run, on whatever runner it gets, first fetches the baseline of
   each host it targets and the postcheck shard manifests, then compares as
   usual. Both runs also upload their HTML and JSON reports under
   `<prefix>/reports/`, named like the local archive copies.
5. **Check the postcheck dashboard has no unexpected New hosts.** A host is
   New when there is no `<prefix>/snapshots/<maintenance id>/baseline/<host>.json`
   in the bucket. A different maintenance id, prefix or bucket between the two
   jobs is the usual cause.

A run whose uploads fail still writes its local reports and sends its
notifications and pages, then fails with `Object storage did not take N of
this run's uploads`. Re-run the job: snapshots are replaced, and a shard
manifest already in the bucket is kept. A run that cannot list the bucket
fails before writing any snapshot, because a postcheck that cannot see its
baselines would otherwise report the whole fleet as New.

Nothing in the bucket is pruned. `linux_vitals_report_retention_count` only
applies to the local archive. Use the bucket's lifecycle rules to expire old
reports and snapshots, after the window is signed off.

### Procedure: responding to a fleet-wide alert

When the Slack summary shows many critical hosts at once, it is almost always
one cause, not many:

1. Open the dashboard, filter to **Critical**.
2. Check whether the findings share an `id`. A single shared finding across
   many hosts is a fleet event -- a failed patch wave, an expired shared
   certificate, an NTP source that went away.
3. Check whether they share a host group, OS family, or kernel version. Sort
   by the OS or Kernel column.
4. Only if the findings are genuinely heterogeneous should you work them
   host-by-host.

### Procedure: onboarding a host into the fleet

```bash
# 1. Reachable, and Python present?
ansible -i inventory.ini new-host -m ansible.builtin.ping

# 2. Scan it alone, read-only, before adding it to scheduled runs.
ansible-playbook -i inventory.ini playbooks/healthcheck.yml --limit new-host

# 3. Check the report for findings that are really onboarding gaps --
#    sssd_inactive and time_sync_absent are the usual two.
```

Add it to scheduled runs only once it reports the same findings as its peers.
A host that joins the fleet already failing trains people to ignore failures.

### Procedure: paging on-call from a scheduled run

Paging is the one notification that wakes a person, so switch it on in this
order.

1. **Use a service nobody is paged by first.** In PagerDuty, create a service
   with an integration of type *Events API v2* and an escalation policy that
   notifies only you (Opsgenie: an API integration on a test team). Put its key
   in `.env` as `PAGERDUTY_ROUTING_KEY`.
2. **Run once with the floor lowered**, to see what would have paged:
   ```bash
   ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.healthcheck \
     -e linux_vitals_pagerduty_enabled=true -e linux_vitals_paging_min_severity=warning
   ```
   Each host with a `fail` finding at or above the floor becomes one alert, with
   the dedup key `linux-vitals:<inventory name>`.
3. **Read what did not page.** A host whose only findings are `unknown` is named
   in the run output ("no page was sent for them") and is *not* paged -- an
   `unknown` finding never pages, whatever severity it carries. If you want to
   be told a probe cannot run, that is a report-reading job, not a pager's.
4. **Raise the floor back to `critical`** and point the integration at the real
   service. Alerts are not auto-resolved, so close them in the paging service
   once a host is healthy.

If a run fails with `PagerDuty did not accept N event(s)`, it names the host and
the HTTP status and nothing else -- the response is withheld on purpose, because
the events URL is yours to set. Replay it by hand to see the reason -- with the
test service's key from step 1, because this creates a real alert on whatever
service the key belongs to:

```bash
curl -s -X POST https://events.pagerduty.com/v2/enqueue \
  -H 'Content-Type: application/json' \
  -d '{"routing_key":"<key>","event_action":"trigger","dedup_key":"test","payload":{"summary":"test","source":"curl","severity":"info"}}'
```

A `400` is a malformed event or a key the service does not recognise, `429` is
rate limiting, `5xx` is the service. Only the last two are retried.

### Procedure: enabling self-healing safely

```yaml
# group_vars/web_tier.yml -- one group at a time, never globally first.
linux_vitals_heal_enabled: true
```

Before enabling it on a group, list what it *would* restart there:
```bash
ansible -i inventory.ini web_tier -b -m ansible.builtin.shell \
  -a "systemctl list-units --state=failed --no-legend" 2>/dev/null
```
By default `vitals_heal` restarts any unit that is both **enabled** and
**failed**. If that set contains something you would not restart unattended at
3am, name it before you enable the group
([#148](https://github.com/sameeralam3127/linux-vitals/issues/148)):

```yaml
# group_vars/web_tier.yml, continued.
linux_vitals_heal_exclude_services:   # never, whatever else is configured
  - postgresql                        # restarting it can trigger failover
  - "*-backup"                        # Type=oneshot: a restart runs the job again
linux_vitals_heal_max_restarts: 3     # over this, leave the host alone entirely
linux_vitals_heal_window_start: "01:00"
linux_vitals_heal_window_end: "05:00"
```

Patterns are globs matched against the unit name, with `.service` optional.
For a host you trust less, invert it -- set
`linux_vitals_heal_include_services` to the short list you *do* want healed
and leave everything else out of scope.

Check the policy before you trust it. Run the group once with the lists set
and read `self_healing.skipped_by_policy` in the JSON report: it names every
failed unit a restart was not attempted on, and the `reason` says which
guardrail stopped it.

```bash
jq '.hosts[] | {hostname, skipped: .self_healing.skipped_by_policy}' \
  reports/linux_vitals_report.json
```

A unit that is skipped is still reported -- it stays in `failed_units` and
still fails its required-service check if it is one. The guardrails suppress
the restart, never the finding. See
[threat-model.md](threat-model.md#self-healing-what-it-can-and-cannot-modify).

## When LinuxVitals is wrong

It sometimes is, and knowing where saves you chasing a phantom:

- **A host that could not be scanned is named, not omitted.** It is in
  `summary.unreported_hosts` with a status of `Unknown`, counted by
  `summary.unreported_host_count`, and it holds `overall_status` at `FAIL` and
  lowers `health_score_pct`
  ([#147](https://github.com/sameeralam3127/linux-vitals/issues/147)). What it
  cannot tell you is *why*: Ansible reports an unreachable host and one that
  failed mid-play the same way, so the reason names both. The play's own output
  says which. A run where every host was unreachable writes no report at all,
  because the rendering tasks have no host left to run on.
- **A unit with no self-healing outcome was not necessarily attempted.**
  `self_healing.skipped_by_policy` is where a unit a guardrail ruled out
  appears; the absence of a `healing_results` entry on its own does not say
  whether the role tried and could not, or never tried.
- **A service reported `Fixed` stayed up for
  `linux_vitals_heal_stability_seconds` (5 s by default), not forever.** One
  that fails later than that is still reported `Fixed`. Trust `systemctl`
  for anything that has had time to fail since the run.
- **Reboot detection degrades to a kernel comparison** where the distro tool
  is missing, which is noisier. `reboot.source` tells you which path answered;
  see [kernel-reboot-detection.md](kernel-reboot-detection.md#known-edge-cases).
- **`--check` mode does not work**
  ([#38](https://github.com/sameeralam3127/linux-vitals/issues/38)). The scan
  is read-only regardless, so run it for real.
- **Facts may be cached.** The source checkout bounds cache reuse to one hour;
  your own Ansible configuration may differ. For a suspiciously unchanged
  report, [run a cold scan](troubleshooting.md#cached-facts) with
  `--flush-cache`.

If a finding is wrong rather than unwelcome, that is a bug --
[open an issue](https://github.com/sameeralam3127/linux-vitals/issues). If it
is a security problem, see [SECURITY.md](../.github/SECURITY.md) instead.

## Unreadable system journals

`log_errors` is `unknown` with a reason when journal access is denied,
`journalctl` fails, or the host does not use systemd. An empty successful
system-journal read is clean. Without `become` or journal group access, expect
`log_errors` to be `unknown` (and `kernel.install_failure_excerpt` to be empty).
Inspect the reason before changing journal permissions or the requested time
window. See
[the finding contract](report-guide.md#status-when-a-check-could-not-run).
