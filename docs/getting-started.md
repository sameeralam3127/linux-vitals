# Getting started

From nothing to a fleet dashboard, then to a before/after comparison around a
maintenance window. Every step after "Open the report" is optional.

No fleet to hand? The [demo](../demo/README.md) builds a three-distro fleet in
containers, breaks it on purpose, and needs only Docker and `ansible-core`.

## Requirements

| | |
| --- | --- |
| **Control node** | Python 3.10+, `ansible-core` 2.16+ |
| **Managed hosts** | Linux with `systemd` (RHEL, Fedora, Ubuntu, Debian, SUSE and Amazon Linux families). Nothing is installed on them |
| **Access** | SSH from the control node to each host |
| **Privilege** | `become` for checks that read root-only state (journal, `getenforce`, `/boot` stats) and for service restarts if you enable self-healing. See [what `become` actually needs](threat-model.md#become----what-actually-needs-it) |
| **Collections** | [`community.general`](https://galaxy.ansible.com/community/general) `>=9.0.0`, used only by email notifications. Galaxy installs it with this collection |
| **Object storage** *(optional)* | `amazon.aws` 10.x and `boto3` on the control node, needed only when `linux_vitals_storage_enabled` is `true`. Galaxy does not install them; see [baseline and postcheck in separate pipeline runs](runbook.md#procedure-baseline-and-postcheck-in-separate-pipeline-runs) |

**ansible-core 2.16 only:** `community.general` 12.x needs ansible-core 2.17+,
and Galaxy does not pick an older compatible version for you. Pin it in the
same requirements file so both resolve together:

```yaml
# requirements-ansible216.yml
collections:
  - name: sameeralam3127.linux_vitals
  - name: community.general
    version: ">=9.0.0,<12.0.0"
```

```bash
ansible-galaxy collection install -r requirements-ansible216.yml
```

Don't use this repository's own `requirements.yml` for this. It is for
development on newer ansible-core and allows a wider range.

## 1. Install

```bash
ansible-galaxy collection install sameeralam3127.linux_vitals
```

This installs into your default collections path (`~/.ansible/collections`
unless overridden). You do not need to clone this repository to run it.

Check it is visible:

```bash
ansible-doc -t collection -l | grep linux_vitals
```

## 2. Point it at your hosts

**Already have an inventory?** Use it as it is, and name the group or
pattern to scan with `linux_vitals_hosts`:

```bash
ansible-playbook -i /path/to/your/inventory sameeralam3127.linux_vitals.healthcheck \
  -e linux_vitals_hosts=all          # or a group: -e linux_vitals_hosts=webservers
```

Without it, the playbooks scan a group called `linux_servers`. If the
pattern matches no host, the run fails at once and says so, rather than
scanning nothing.

**Starting from scratch?** Write an inventory with that group:

```ini
# inventory.ini
[linux_servers]
web01 ansible_host=192.0.2.11
web02 ansible_host=192.0.2.12
db01  ansible_host=192.0.2.21

[linux_servers:vars]
ansible_user=automation
ansible_become=true
```

[examples/inventory/hosts.example.ini](../examples/inventory/hosts.example.ini)
is a fuller starting point with a mixed fleet and key paths.

## 3. Run

```bash
ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.healthcheck
```

The scan is read-only. Nothing on a managed host changes unless you turn on
[self-healing](#5-turn-on-self-healing-optional).

## 4. Open the report

```
reports/linux_vitals_report.html    # dashboard
reports/linux_vitals_report.json    # same data, for tooling
```

Reports land **next to your inventory**, not inside the installed collection.
Every path (reports, snapshots, `.env`) resolves from the inventory directory,
so the same command works from Galaxy or from a clone. The
[Report guide](report-guide.md) tours the dashboard and documents the JSON.

## 5. Turn on self-healing (optional)

Off by default. When on, LinuxVitals tries **one** restart of each service
that is enabled at boot and currently `failed`:

```bash
ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.healthcheck \
  -e linux_vitals_heal_enabled=true
```

Before you turn it on for real, read
[Enabling self-healing safely](runbook.md#procedure-enabling-self-healing-safely).
It shows what would be restarted, and how to exclude databases and clustered
services.

## 6. Compare before and after a maintenance window (optional)

Use the same maintenance id for both runs:

```bash
MAINT_ID="$(date +%Y-%m-%d)-patch-window"

ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.baseline \
  -e linux_vitals_maintenance_id="$MAINT_ID"

# ... patch, reboot, change config ...

ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.postcheck \
  -e linux_vitals_maintenance_id="$MAINT_ID"
```

The postcheck dashboard gains a Change column, Regressed / Improved / New
filters, and a per-host "Change vs. baseline" panel. Hosts with no baseline
are marked **New**, not failed. Full procedure:
[Running a maintenance window](runbook.md#procedure-a-maintenance-window).

## 7. Turn on notifications (optional)

```bash
cp .env.example .env    # next to inventory.ini
```

Put the Slack webhook, generic webhook, SMTP or PagerDuty credentials in
`.env`, then set the matching enable flags in `group_vars`.
[examples/group_vars/all.yml.example](../examples/group_vars/all.yml.example)
lists every one. Details per channel: [Notifications](configuration-reference.md#notifications).

## Recipes

### Thresholds per environment

```yaml
# group_vars/production.yml
linux_vitals_ram_warning_threshold: 70
linux_vitals_ram_critical_threshold: 90
linux_vitals_boot_warning_threshold: 25

# group_vars/staging.yml
linux_vitals_ram_warning_threshold: 85
linux_vitals_ram_critical_threshold: 97
```

### Self-healing on one group only

```yaml
# group_vars/web_tier.yml
linux_vitals_heal_enabled: true
```

Everything else keeps the default (`false`), so only `web_tier` hosts are
ever restarted.

### Large fleets

```bash
ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.healthcheck --forks 25
```

Only scan and heal run in parallel across hosts. Reporting runs once on the
controller (`delegate_to: localhost`, `run_once: true`) whatever the fork
count. For hundreds of hosts, see
[Sharding a large fleet](performance.md#sharding-a-large-fleet).

### Run part of a check with tags

```bash
# Scan and report, without self-healing, certificates or notifications
ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.healthcheck \
  --tags discovery,kernel,reporting

# Scan, report, and send notifications (excluding self-healing and certificates)
ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.healthcheck \
  --tags discovery,kernel,reporting,notifications
```

| Tag | Runs |
| --- | --- |
| `discovery` | Facts, services, memory, saturation, filesystems, logs, kernel, boot, security |
| `kernel` | Kernel and reboot-required checks |
| `security` | SELinux, AppArmor, failed logins |
| `boot` | Boot partition, rescue image, and the per-mount filesystem checks |
| `result` | Build the findings list, classify severity, assemble each host's result |
| `self_healing` | Restart attempts (acts only if enabled) |
| `certs` | TLS certificate checks (acts only if enabled; include `discovery,result` to merge into the host result) |
| `reporting` | Build host results, snapshots, comparisons, dashboards, exports, and gate |
| `notifications` | Send Slack, email, webhook, PagerDuty, and Opsgenie notifications (requires `reporting` in the same run) |

`kernel`, `security` and `boot` need `discovery` beside them, because each
host's result reads facts from every part of the scan. A run that selects one
alone stops before scanning and prints the command to use. Include
`reporting`, or the run writes no report.

### Several maintenance windows at once

Maintenance ids are plain strings, so independent windows don't collide:

```bash
ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.baseline \
  -e linux_vitals_maintenance_id=db-cluster-2026-08-01

ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.baseline \
  -e linux_vitals_maintenance_id=web-tier-2026-08-03
```

Each writes to its own `reports/snapshots/<maintenance_id>/` directory.

### Fail a CI pipeline on fleet health

Reporting never fails the run by default. To fail a scheduled job when more
than two hosts are unhealthy:

```yaml
# group_vars/all.yml
linux_vitals_fail_on_status: any_fail
linux_vitals_fail_threshold_count: 2
```

For a maintenance pipeline, fail only on hosts that went from `Pass` at
baseline to `Fail` at postcheck:

```yaml
linux_vitals_fail_on_status: regression
linux_vitals_fail_threshold_count: 0
```

Reports, archives and notifications are all written before the gate task can
return non-zero, so a failed gate still leaves you the evidence.

### Feed the JSON to other tools

```bash
jq '.hosts[] | select(.status == "Fail") | {hostname, findings}' \
  reports/linux_vitals_report.json
```

Or ship `reports/linux_vitals_report.json` with Filebeat or Fluent Bit into
ELK/OpenSearch, or alert on `summary.regressed_count` from a CI or AAP job
artifact. Join on finding `id`, never on `message`: ids are stable across
releases, wording is not.

### Ansible Vault for secrets

Prefer Vault to `.env` when your inventory is already encrypted or kept in an
infrastructure repository:

```yaml
# group_vars/all/vault.yml (ansible-vault encrypted)
linux_vitals_slack_webhook_url: "https://hooks.slack.com/services/..."
linux_vitals_email_password: "..."
```

```bash
ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.healthcheck --ask-vault-pass
```

## Files to copy

| File | What it gives you |
| --- | --- |
| [examples/inventory/hosts.example.ini](../examples/inventory/hosts.example.ini) | A four-host mixed fleet (RHEL, Ubuntu, Fedora, SLES) with `ansible_user`, `become` and a key path set |
| [examples/inventory/large-fleet.example.ini](../examples/inventory/large-fleet.example.ini) | Ten generated nodes, to try the dashboard's search and filter at a realistic size |
| [examples/group_vars/all.yml.example](../examples/group_vars/all.yml.example) | Every tunable variable, commented out, with guidance on `.env` versus inline secrets |
| [examples/playbooks/custom-thresholds.yml](../examples/playbooks/custom-thresholds.yml) | Override thresholds and enable healing for one run without touching `group_vars` |

Addresses use the RFC 5737 documentation range (`192.0.2.0/24`), so nothing
resolves by accident. Replace them before running anything.

## From source, for local development

Clone the repository and make it resolvable as `sameeralam3127.linux_vitals`
through a repo-local symlink. `ansible.cfg`'s `collections_path` already
points there:

```bash
git clone https://github.com/sameeralam3127/linux-vitals.git
cd linux-vitals
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
ansible-galaxy collection install -r requirements.yml

mkdir -p .dev-collections/ansible_collections/sameeralam3127
ln -s "$(pwd)" .dev-collections/ansible_collections/sameeralam3127/linux_vitals
```

`tests/test_templates.py` creates the symlink if it is missing, so `pytest -q`
works on a fresh clone. The block above is for running playbooks by hand.

Why a repo-local symlink and not `~/.ansible/collections`: `ANSIBLE_HOME`
silently moves the *default* collections path to `$ANSIBLE_HOME/collections`,
which breaks FQCN role resolution whenever your shell or CI sets it. An
explicit `collections_path` in `ansible.cfg` avoids that.

To test the exact artifact Galaxy would receive:

```bash
ansible-galaxy collection build
ansible-galaxy collection install sameeralam3127-linux_vitals-*.tar.gz --force
```

The release process is in
[CONTRIBUTING.md](../.github/CONTRIBUTING.md#publishing-to-ansible-galaxy).
