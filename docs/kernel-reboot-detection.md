# Kernel and Reboot Detection

How `vitals_scan` decides whether a host needs a reboot, which kernel is the
latest installed one, and whether the bootloader will actually boot it -- plus
the edge cases where each answer degrades.

All of the probes below are read-only, run with `changed_when: false` and
`failed_when: false`, and are written for the managed host's `/bin/sh` (dash
on Debian/Ubuntu), so a missing tool downgrades the answer instead of failing
the run.

## Reboot required

Each family gets its own probe. Every probe reports three things: whether the
check is *supported* on this host, whether a reboot was *detected*, and the
*source* that produced the answer. The source is carried through to
`reboot_required_source` in the JSON report, the webhook payload, the Slack
line, and the dashboard's host detail.

| Family | Primary check | Fallback |
| --- | --- | --- |
| Debian / Ubuntu | `/run/reboot-required` (then `/var/run/reboot-required`), with the packages from the matching `.pkgs` file | -- |
| RHEL / Fedora / CentOS | `needs-restarting -r` (`dnf-utils`/`yum-utils`) | `dnf needs-restarting --reboothint` on dnf5 hosts where the standalone binary is gone |
| SUSE / openSUSE | `zypper needs-rebooting` (exit `102` = reboot needed) | `/run/reboot-needed`, `/var/run/reboot-needed`, `/run/reboot-required`, `/var/run/reboot-required` |
| Anything else | -- | Running kernel vs. latest installed kernel |

An **unusable** answer is never read as "no reboot needed". If
`needs-restarting` is missing, or exits with anything other than `0`/`1`, the
probe reports `supported=false` and the host falls back to the kernel
comparison, with `reboot_required_source: kernel-comparison` and a
`reboot_reason` saying no distro check was available -- and carrying the
probe's `detail`, so a failing tool (`needs-restarting exited 2: ...`) is not
dropped along the way (#150). The dashboard marks those hosts "no distro
check" under the Reboot column.

The comparison answers only when the latest-kernel probe did: on a host where
`/lib/modules` could not be read at all, neither source is usable, so
`reboot_required_source` stays `unavailable`, nothing is claimed either way,
and the `reboot_reason` says both answers were missing (the finding list shows
`kernel_not_latest` as `unknown` for the same reason).

The Debian probe also reports the packages that asked for the reboot
(`reboot_pending_packages` / "Pending packages" in the host detail), read from
`/run/reboot-required.pkgs`.

## Latest installed kernel

The latest installed kernel is the version-highest entry under `/lib/modules`
that still looks like a real kernel -- it must have a `modules.dep`, or a
matching image in `/boot` (`vmlinuz-<version>`, `vmlinuz-<version>.efi`, or
`kernel-<version>`). A directory left behind by an interrupted package removal
therefore can't masquerade as the latest kernel. If nothing passes that filter
(minimal images, containers, unusual layouts), the probe falls back to the
plain `/lib/modules` listing rather than reporting no kernel at all.

`latest_kernel_selected` compares that version against the running kernel
(`ansible_facts['kernel']`).

A probe that produces no answer at all -- `/lib/modules` unreadable to the
unprivileged run, or genuinely empty -- is an `unknown` `kernel_not_latest`
finding with a reason, never a plain "not on the latest kernel" verdict
(#150): there is nothing to compare against. The reboot comparison is likewise
disabled while the probe is unanswered (see above).

## Bootloader default entry

The default boot entry is resolved in this order, stopping at the first source
that answers:

1. `grubby --default-kernel` (RHEL family) -- returns the kernel path directly.
2. `grub2-editenv`/`grub-editenv` + `grubenv` -- `saved_entry` is resolved as a
   BLS entry id, then a BLS entry title, then a `grub.cfg` menuentry title.
3. `/etc/default/grub`'s `GRUB_DEFAULT` -- resolved the same way when it names
   an entry, or by menuentry index when it's a number.
4. systemd-boot's `loader.conf` -- the `default` value (including a glob such
   as `fedora-*`, which resolves to the version-highest matching entry) is read
   from `loader/entries/`.

Resolved kernel paths are normalised before comparison: symlinks (Debian's
`/vmlinuz`) are followed, paths relative to a separate `/boot` partition are
resolved, and `vmlinuz-`/`linux-`/`kernel-` prefixes and a `.efi` suffix are
stripped.

Three statuses come out of this: `resolved` (a kernel version was determined),
`entry-only` (a default entry exists but its kernel couldn't be resolved), and
`unavailable` (no bootloader configuration was found). A finding fires only for
`resolved` entries that don't point at the latest installed kernel -- the case
where the newest kernel is installed but the host would boot an older one.

`unavailable` splits in two (#150). A host with **no boot configuration at
all** -- a container, an EFI-stub or cloud boot, a UKI without a loader entry --
has nothing to check and raises no finding. A host whose boot environment is
**present but unreadable** (`grub.cfg`/`grubenv`/drop-in entries exist, but
`grubby` and `grub2-editenv` could not read them, most often because the run
lacked privileges) raises `bootloader_mismatch` as an `unknown` finding whose
reason is the tools' own stderr, one line per what each tool said.

## Kernel install state

`kernel_install_failures` checks the on-disk state of the **latest installed
kernel** (`latest_installed_kernel`) rather than matching words in the
journal ([#120](https://github.com/sameeralam3127/linux-vitals/issues/120)).
Matching `(kernel|grub|dracut|initramfs).*(fail|error)` in `--output=short-iso`
journal lines fired on routine kernel-ring messages (ACPI errors, USB
enumeration errors, driver errors) on healthy hosts, while missing package
manager scriptlet failures that only went to `/var/log/dnf.rpm.log` or
`/var/log/apt/term.log`.

For `latest_installed_kernel` (`<ver>`), the probe (`kernel_install_probe.sh`)
checks three artefacts:

| Artefact | Where checked | Failure condition |
| --- | --- | --- |
| Initramfs | `/boot/initramfs-<ver>.img` (RedHat), `/boot/initrd.img-<ver>` (Debian), `/boot/initrd-<ver>` (Suse), or the `initrd` line of a matching BLS / `systemd-boot` entry | Missing or zero size (`stat -L` reports 0 bytes) |
| Module dependencies | `/lib/modules/<ver>/modules.dep` | Missing (`depmod` did not run) |
| Bootloader entry | A matching BLS drop-in under `/boot/loader/entries`, `/boot/efi/loader/entries`, or `/efi/loader/entries`, or a `menuentry` in `grub.cfg` | None found |

When any artefact is missing or zero size, `kernel_install_failures` fires
with `status: fail` and names the kernel version and every missing/empty
artefact in its message. The audit-window journal scan
(`linux_vitals_audit_log_window`, default `7 days ago`) still populates
`kernel.install_failures` and `kernel.install_failure_excerpt` as diagnostic
evidence, but log lines never trigger the finding.

Edge cases follow the finding contract ([#62](https://github.com/sameeralam3127/linux-vitals/issues/62)):

- **Unreadable boot configuration or directories.** On some distributions
  `grub.cfg`, `loader/entries`, or `/boot/efi` is root-only (`0600`/`0700`).
  Initramfs and `modules.dep` checks use `stat(1)`, which only needs execute
  permission on the parent directory, not read permission on the file itself.
  When a required file or directory cannot be accessed without `become`, the
  check raises `kernel_install_failures` with `status: unknown` and the
  permission reason -- unless another artefact is already definitively missing
  or empty, in which case the confirmed failure wins.
- **`systemd-boot` and unified kernel images (UKIs).** `systemd-boot` Type 1
  entries are verified via their BLS `initrd` line relative to the ESP
  (`/boot/efi` or `/efi`). UKIs (BLS `efi` entries or `.efi` images under
  `EFI/Linux/`) bundle the initramfs inside the `.efi` image and are
  recognised when a matching non-empty `.efi` image exists (`bundled`). Any
  UKI or `systemd-boot` layout that cannot be matched to `<ver>` or read
  raises `status: unknown` and never fires `fail`.
- **Hosts with no installed kernel.** Containers and kernel-less hosts report
  `kernel.install_state: unavailable` and raise no `kernel_install_failures`
  finding, matching `bootloader_mismatch` (`kernel_not_latest` already reports
  an unreadable or empty `/lib/modules` as `unknown`).

## Known edge cases

- **`needs-restarting` isn't installed.** RHEL/Fedora minimal images and
  containers often omit `dnf-utils`. The host reports
  `reboot_required_source: kernel-comparison` (or `unavailable`, when the
  latest-kernel comparison cannot answer either) with the probe's reason; the
  `reboot_reason` keeps this detail. Install `dnf-utils` (or `yum-utils` on
  RHEL 7) for a precise answer.
- **`needs-restarting -r` reports a reboot for services, not just kernels.**
  A host can be flagged right after a `glibc`/`systemd` update with no kernel
  change at all. That is the tool's intent, not a false positive.
- **Old zypper.** `zypper needs-rebooting` only exists in zypper 1.14.44+.
  Older SUSE hosts silently fall through to the marker files, which are only
  written when the zypper plugin (or `transactional-update`) is installed.
- **Transactional/immutable hosts** (MicroOS, Silverblue, `rpm-ostree`) stage
  updates into a new snapshot. The marker files and `needs-restarting` describe
  the *booted* snapshot, so a pending snapshot may not be visible here.
- **Live-patched kernels** (kpatch, kgraft, Ubuntu Livepatch) keep the running
  kernel version older than the latest installed one on purpose. Those hosts
  report "latest installed kernel is not running" even though they are patched.
- **`/lib/modules` on containers.** Containers share the host kernel and often
  ship no modules at all; kernel currency findings there aren't meaningful.
- **Unified kernel images without a loader entry.** UKIs auto-discovered from
  `EFI/Linux/*.efi` (no `loader/entries/*.conf`) leave bootloader validation at
  `unavailable`. UKIs *with* an entry file resolve through its `efi` line.
- **Direct/EFI-stub and cloud boot paths.** Hosts with no GRUB and no
  systemd-boot configuration (many cloud images, `kexec`-booted hosts) report
  bootloader status `unavailable` -- expected, not an error.
- **`GRUB_DEFAULT=saved` without a readable `grubenv`.** `GRUB_DEFAULT=saved`
  answers only through a readable `grubenv` (`grubby` and `/etc/default/grub`
  are skipped for `saved`), so if `grub-editenv` cannot read the environment
  block without `become`, resolution stops at `unavailable` -- and, when any
  boot configuration is present, that now raises the `unknown`
  `bootloader_mismatch` finding with the tools' stderr (#150) rather than
  passing silently.
- **`grub.cfg` submenus.** A numeric `GRUB_DEFAULT` counts top-level
  menuentries. A `1>2`-style submenu default resolves to `entry-only` rather
  than guessing.
- **Boot entries pointing at a not-yet-installed kernel.** If the default entry
  names a kernel whose `/lib/modules` directory is gone, `default_matches_latest`
  is `false` -- which is the correct alarm: that host would fail to boot.
