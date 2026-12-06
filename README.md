# LinuxVitals

[![CI](https://github.com/sameeralam3127/linux-vitals/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/sameeralam3127/linux-vitals/actions/workflows/ci.yml)
[![Docs](https://img.shields.io/badge/docs-site-ee0000)](https://sameeralam3127.github.io/linux-vitals/docs/)
[![Ansible Galaxy](https://img.shields.io/badge/galaxy-sameeralam3127.linux__vitals-660198)](https://galaxy.ansible.com/ui/repo/published/sameeralam3127/linux_vitals/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

**Agentless health checks for a mixed Linux fleet.** One Ansible command scans
every host over SSH and gives you one HTML dashboard and one JSON report. If
you opt in, it restarts the failed services it can fix.

**[Documentation](https://sameeralam3127.github.io/linux-vitals/docs/)** ·
[Live demo dashboard](https://sameeralam3127.github.io/linux-vitals/) ·
[Ansible Galaxy](https://galaxy.ansible.com/ui/repo/published/sameeralam3127/linux_vitals/) ·
[Changelog](CHANGELOG.md)

![LinuxVitals dashboard across a healthy, broken, and healed fleet](https://raw.githubusercontent.com/sameeralam3127/linux-vitals/main/docs/images/dashboard-cycle.gif)

*Three runs against the same fleet: healthy, broken, healed. Every frame is a real run.*

## Why LinuxVitals

- **Before and after every change window.** Take a baseline, patch, take a
  postcheck, and see exactly which hosts regressed.
- **One file you can attach to a ticket.** The dashboard is a single
  self-contained HTML file: no server, no CDN, no external requests.
- **Built for mixed fleets.** RHEL, Rocky, Alma, Fedora, Amazon Linux, Ubuntu,
  Debian, openSUSE and SLES, each checked the way that distro works.
- **Honest results.** A check that could not run is reported as `unknown`, not
  as healthy. Unreachable hosts are listed, not dropped, and they lower the
  fleet score.

## Safe by default

| | |
| --- | --- |
| **Read-only** | Every check only reads. Nothing changes on a host unless you set `linux_vitals_heal_enabled: true` |
| **No agent** | Nothing is installed on managed hosts. SSH and the Python Ansible already needs |
| **You own `become`** | The collection never sets it. The scan only needs to read privileged state; [what `become` needs](https://sameeralam3127.github.io/linux-vitals/docs/threat-model/#become----what-actually-needs-it) |
| **Bounded healing** | At most one restart per failed unit, with include/exclude lists, a per-host cap, a time window and a timeout |
| **No outbound calls** | Unless you enable TLS endpoint checks, a notification channel, or object storage |
| **Secrets stay put** | Credentials never reach a managed host or a report |

## Try it in 60 seconds, no fleet required

Needs Docker and `ansible-core`. It starts Ubuntu, Rocky and Fedora
containers, breaks them on purpose, and heals them:

```bash
git clone https://github.com/sameeralam3127/linux-vitals
cd linux-vitals/demo && ./run.sh        # ./run.sh clean removes everything
```

## Quick start

**1. Install** (control node: Python 3.10+, `ansible-core` 2.16+)

```bash
ansible-galaxy collection install sameeralam3127.linux_vitals
```

On ansible-core 2.16, pin `community.general` below 12 first:
[how](https://sameeralam3127.github.io/linux-vitals/docs/getting-started/#requirements).

**2. Point it at your hosts.** Already have an inventory? Use it as it is and
name the group or pattern to scan: `-e linux_vitals_hosts=all` (or
`=webservers`). Without it, the playbooks scan a group called `linux_servers`,
and a pattern that matches no host stops the run rather than scanning nothing.
Starting from scratch? Write one with that group:

```ini
# inventory.ini
[linux_servers]
rhel01   ansible_host=192.0.2.10
ubuntu01 ansible_host=192.0.2.11

[linux_servers:vars]
ansible_user=automation
ansible_become=true
```

**3. Run**

```bash
ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.healthcheck
```

**4. Open the report.** It is written next to your inventory:

```
reports/linux_vitals_report.html   # the dashboard
reports/linux_vitals_report.json   # the same data, for tooling (schema 2.6)
```

By default the run reports and exits `0` even when hosts fail checks. To make
a CI or scheduled job fail on fleet health, set `linux_vitals_fail_on_status`
([recipe](https://sameeralam3127.github.io/linux-vitals/docs/getting-started/#fail-a-ci-pipeline-on-fleet-health)).

## Maintenance windows

```bash
MAINT_ID="$(date +%Y-%m-%d)-patch-window"
ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.baseline  -e linux_vitals_maintenance_id="$MAINT_ID"
# ... patch, reboot ...
ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.postcheck -e linux_vitals_maintenance_id="$MAINT_ID"
```

The postcheck dashboard shows Regressed / Improved / New hosts and a per-host
before/after panel. Step by step: [Running a maintenance window](https://sameeralam3127.github.io/linux-vitals/docs/runbook/#procedure-a-maintenance-window).

## What it checks

| Area | Checks |
| --- | --- |
| **Memory and load** | RAM, load per CPU, pressure stalls (PSI) for CPU, memory and I/O, swap paging rate |
| **Filesystems** | Space and inodes on every real mount, unexpected read-only mounts |
| **Services** | Every failed enabled unit, `sssd`, `journald`, time sync state and clock offset, and the units you name |
| **Logs** | Journal errors in a bounded window, kernel and bootloader install failures |
| **Kernel and boot** | Running vs. latest kernel, bootloader default, reboot required, `/boot` space, rescue image |
| **Patching** | Pending security updates (and, opt-in, all pending updates) from the local package cache, never refreshed |
| **Security** | SELinux, AppArmor, failed logins, firewall, SSH hardening, kernel taint, deleted libraries in use |
| **TLS** *(opt-in)* | Expiry, weak signatures, old TLS versions, served certificate not matching the one on disk |

Each finding has a severity (`info`, `warning`, `critical`) and a stable `id`.
By default any finding fails a host; set `linux_vitals_fail_on_severity:
critical` to triage. What each finding means and what to do about it:
[Operator runbook](https://sameeralam3127.github.io/linux-vitals/docs/runbook/).

## Configuration

Defaults are conservative. The settings most people change:

```yaml
linux_vitals_ram_critical_threshold: 95   # RAM % that fails a host
linux_vitals_disk_critical_threshold: 95  # filesystem used % that is critical
linux_vitals_fail_on_severity: info       # severity that fails a host
linux_vitals_required_services: []        # your own must-run units
linux_vitals_heal_enabled: false          # opt in to service restarts
linux_vitals_certs_enabled: false         # opt in to TLS checks
```

| Opt-in feature | Read first |
| --- | --- |
| Self-healing | [Enabling self-healing safely](https://sameeralam3127.github.io/linux-vitals/docs/runbook/#procedure-enabling-self-healing-safely) |
| Slack, email, webhook, PagerDuty, Opsgenie | [Notifications](https://sameeralam3127.github.io/linux-vitals/docs/configuration-reference/#notifications) |
| TLS certificate checks | [Threat model: `vitals_certs`](https://sameeralam3127.github.io/linux-vitals/docs/threat-model/#vitals_certs-the-only-role-that-opens-a-connection) |
| Prometheus textfile and CSV export | [Optional metrics and CSV destinations](https://sameeralam3127.github.io/linux-vitals/docs/configuration-reference/#optional-metrics-and-csv-destinations) |
| Snapshots and reports in S3, for baseline and postcheck on different runners | [Baseline and postcheck in separate pipeline runs](https://sameeralam3127.github.io/linux-vitals/docs/runbook/#procedure-baseline-and-postcheck-in-separate-pipeline-runs) |

Every variable, with its default: [Variable reference](https://sameeralam3127.github.io/linux-vitals/docs/variable-reference/).
A commented starting file: [examples/group_vars/all.yml.example](examples/group_vars/all.yml.example).

## Documentation

| I want to | Go to |
| --- | --- |
| Install and run it | [Getting started](https://sameeralam3127.github.io/linux-vitals/docs/getting-started/) |
| Act on a finding | [Operator runbook](https://sameeralam3127.github.io/linux-vitals/docs/runbook/) |
| Read the dashboard or the JSON | [Report guide](https://sameeralam3127.github.io/linux-vitals/docs/report-guide/) |
| Fix the tool itself | [Troubleshooting](https://sameeralam3127.github.io/linux-vitals/docs/troubleshooting/) |
| Approve it for production | [Threat model](https://sameeralam3127.github.io/linux-vitals/docs/threat-model/) · [Compatibility policy](https://sameeralam3127.github.io/linux-vitals/docs/compatibility/) · [Performance](https://sameeralam3127.github.io/linux-vitals/docs/performance/) |
| Understand the design | [Architecture](https://sameeralam3127.github.io/linux-vitals/docs/architecture/) |

The site is built from [`docs/`](docs/) on every merge to `main`.

## Contributing

You don't need a fleet, Docker, or Ansible experience to contribute:
`pytest -q` runs locally in about a minute, and CI checks your pull request.
The per-distro Molecule tests run weekly and before every release.

- **First contribution:** each [`good first issue`](https://github.com/sameeralam3127/linux-vitals/issues?q=is%3Aopen+label%3A%22good+first+issue%22)
  lists the files to change and the test to add. Comment to claim one.
- **Something bigger:** [`help wanted`](https://github.com/sameeralam3127/linux-vitals/issues?q=is%3Aopen+label%3A%22help+wanted%22) issues are scoped and wanted.
- **Ran it on real hosts?** Tell us in [Show and tell](https://github.com/sameeralam3127/linux-vitals/discussions/categories/show-and-tell).
  A report from a real fleet is the most useful contribution there is.

Development setup and checks: [CONTRIBUTING.md](.github/CONTRIBUTING.md) and
[Testing](https://sameeralam3127.github.io/linux-vitals/docs/testing/)
([source](docs/testing.md)). Roadmap: [project board](https://github.com/users/sameeralam3127/projects/6).

**Security issues:** report privately, see [SECURITY.md](.github/SECURITY.md).

## License

MIT, see [LICENSE](LICENSE).
