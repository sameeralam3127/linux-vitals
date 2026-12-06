# LinuxVitals documentation

LinuxVitals is an Ansible collection, `sameeralam3127.linux_vitals`, that runs
agentless health checks across a mixed Linux fleet. It scans each host over
SSH and writes one self-contained HTML dashboard and a JSON report. If you
opt in, it also restarts failed services.

![LinuxVitals dashboard across a healthy, broken, and healed fleet](images/dashboard-cycle.gif)

## Start with what you need

| You want to | Read |
| --- | --- |
| Run it for the first time | [Getting started](getting-started.md) |
| Act on a finding the dashboard raised | [Operator runbook](runbook.md) |
| Understand a dashboard column or a JSON field | [Report guide](report-guide.md) |
| Fix the tool when it misbehaves | [Troubleshooting](troubleshooting.md) |
| Change a threshold, turn on healing, notifications or paging | [Configuration](configuration-reference.md), then [Variables](variable-reference.md) for the full list |
| Know why a host says "reboot required" | [Kernel and reboot detection](kernel-reboot-detection.md) |
| Approve it for production | [Threat model](threat-model.md), [Compatibility policy](compatibility.md), [Performance and scale](performance.md) |
| Change the code | [Architecture](architecture.md), [Testing](testing.md), [CONTRIBUTING.md](../.github/CONTRIBUTING.md) |

## Safety in one paragraph

Every check is read-only. Nothing is installed on managed hosts. The
collection never sets `become`; you grant it in inventory, and the scan only
needs to read privileged state. The one role that changes a host,
`vitals_heal`, is off until you set `linux_vitals_heal_enabled: true`, and it
then tries at most one restart per failed unit, inside the bounds you set.
`vitals_certs` is the only role that makes managed hosts open network
connections, and it is also off by default. Notifications, paging and object
storage connect from the control node, and only once you configure them.
Details: [Threat model](threat-model.md).

## Elsewhere

- [Project site](https://sameeralam3127.github.io/linux-vitals/): command builder and a live demo dashboard
- [Changelog](../CHANGELOG.md) and [releases on Ansible Galaxy](https://galaxy.ansible.com/ui/repo/published/sameeralam3127/linux_vitals/)
- [Roadmap board](https://github.com/users/sameeralam3127/projects/6)
- [Security policy](../.github/SECURITY.md): report vulnerabilities privately
