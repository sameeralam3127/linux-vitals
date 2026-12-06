# vitals_scan

Read-only Linux host discovery and health-posture role, part of the
[LinuxVitals](https://github.com/sameeralam3127/linux-vitals) collection
(`sameeralam3127.linux_vitals`).

Gathers facts, then checks each host:

- memory, load per CPU, pressure stalls (PSI) and the swap paging rate;
- space, inodes and unexpected read-only state on every real mount;
- failed systemd units, required services, and time synchronisation state
  and clock offset;
- journal errors and kernel or bootloader install failures;
- the running vs. latest kernel, the bootloader default, reboot required,
  `/boot` space and the rescue image;
- pending security updates, read from the local package cache, which it
  never refreshes;
- security controls: SELinux/AppArmor, failed logins, firewall, SSH
  hardening, kernel taint, and deleted libraries still in use.

It builds one `linux_vitals_result` fact per host with a `final_status`
(`Pass`/`Fail`) and a list of `findings`. A check that could not run is
reported as `unknown` with a reason, never as healthy. Never changes
anything on the managed host.

Per-distro reboot detection, latest-kernel selection, bootloader default
resolution, and their known edge cases are documented in
[docs/kernel-reboot-detection.md](https://github.com/sameeralam3127/linux-vitals/blob/main/docs/kernel-reboot-detection.md).

## Role Variables

See [docs/variable-reference.md](https://github.com/sameeralam3127/linux-vitals/blob/main/docs/variable-reference.md#vitals_scan----thresholds-and-windows)
in the parent collection for the full list: the threshold for each check,
the journal windows, priority and line cap, and finding severities.

## Example

```yaml
- hosts: linux_servers
  roles:
    - role: sameeralam3127.linux_vitals.vitals_scan
```

Typically run as part of `sameeralam3127.linux_vitals.healthcheck` (or
`.baseline` / `.postcheck`) rather than standalone, alongside `vitals_heal`
and `vitals_report`. See the collection's
[architecture doc](https://github.com/sameeralam3127/linux-vitals/blob/main/docs/architecture.md)
for how the four roles compose.

## License

MIT
