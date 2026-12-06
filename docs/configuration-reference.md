# Configuration Reference

This groups configuration by what it controls rather than by variable name
(see [variable-reference.md](variable-reference.md) for the flat list).
Precedence for every setting follows standard Ansible rules: extra vars
(`-e`) > inventory/`group_vars` > role defaults.

## Health thresholds

Owned by `vitals_scan`. Override in `group_vars/all.yml`:

```yaml
linux_vitals_ram_warning_threshold: 80
linux_vitals_ram_critical_threshold: 95
linux_vitals_boot_warning_threshold: 20
linux_vitals_disk_warning_threshold: 80          # used %, every real mount
linux_vitals_disk_critical_threshold: 95
linux_vitals_disk_inode_warning_threshold: 80
linux_vitals_disk_inode_critical_threshold: 95
linux_vitals_load_warning_threshold: 1.5         # 5-minute load per online CPU
linux_vitals_load_critical_threshold: 3.0
linux_vitals_psi_warning_threshold: 25           # pressure stall %, CPU, memory and I/O
linux_vitals_psi_critical_threshold: 50
linux_vitals_swap_rate_warning_threshold: 100    # pages swapped per second
linux_vitals_swap_rate_critical_threshold: 1000
linux_vitals_time_offset_warning_ms: 100         # clock offset from the time source
linux_vitals_time_offset_critical_ms: 1000
linux_vitals_security_updates_threshold: 0       # pending security updates allowed
linux_vitals_package_metadata_max_age_days: 7    # an older package cache makes the count unknown
linux_vitals_log_window: "30 minutes ago"
linux_vitals_audit_log_window: "7 days ago"
linux_vitals_log_priority: err
linux_vitals_log_max_lines: 2000
```

`linux_vitals_log_window` / `linux_vitals_audit_log_window` accept anything
`journalctl --since` understands. `log_errors` counts entries at
`linux_vitals_log_priority` or worse, and each journal scan returns at most
`linux_vitals_log_max_lines` lines per host (see
[tuning the journal scans](troubleshooting.md#tuning-the-journal-scans-for-chatty-hosts)).
A host fails (`final_status: Fail`) if RAM usage reaches the critical
threshold, boot space drops below the warning threshold, or any other finding
fires (see [report-guide.md](report-guide.md#findings) for the full list).

Pending updates are read from each host's local package cache, which the scan
never refreshes. `linux_vitals_updates_pending_enabled: true` adds an `info`
finding for pending updates of any kind, above
`linux_vitals_updates_pending_threshold`. It is off by default, because almost
every host has some update pending and the default
`linux_vitals_fail_on_severity` would fail it. What each threshold measures:
[variable-reference.md](variable-reference.md#vitals_scan----thresholds-and-windows).

## Self-healing

Owned by `vitals_heal`. Off by default -- LinuxVitals never restarts a
service unless you opt in:

```yaml
linux_vitals_heal_enabled: true
```

When enabled, exactly one restart is attempted per systemd-enabled failed
service, once per run. A service that's still failed afterward is reported
as `"Failed to Fix"` and adds a finding; it is not retried.

A restart is only reported `"Fixed"` once it has held. Each restarted unit is
polled until it is active, failed or inactive, and a unit that came up must
still be active on the same run after a stability window. One that dies or is
restarted by systemd in that window is `"Failed to Fix"`. One still starting
when the polling budget runs out is `"Manual Intervention Required"` with an
`unknown` finding, because nobody could tell. The budget is configurable:

```yaml
linux_vitals_heal_settle_retries: 10      # extra polls while a unit is still changing state
linux_vitals_heal_settle_delay: 3         # seconds between polls (30 s in total by default)
linux_vitals_heal_stability_seconds: 5    # how long a unit must stay up to count as fixed
linux_vitals_heal_restart_timeout: 120    # seconds one restart may block the run; 0 = forever
```

Hosts where nothing was restarted pay none of this. Raise
`linux_vitals_heal_stability_seconds` for services known to fail some time
after starting; raise the settle budget for units that take longer than 30 s
to leave `activating` after a restart.

A `Type=oneshot` unit is judged differently, because such a unit is `inactive`
when it succeeds rather than active. One with no `RemainAfterExit=yes` that
ends `inactive` with `Result=success` ran to completion, and is reported
`"Fixed"` with reason `ran_successfully`
([#152](https://github.com/sameeralam3127/linux-vitals/issues/152)). Anything
that is not a oneshot keeps the old reading, so a long-running unit that died
and is now inactive is still a manual follow-up, and a oneshot that was killed
or that timed out carries a `Result` other than `success` and is one too.

### The wait self-healing can add to a run

Every wait in the role is bounded by these variables, whatever the units
themselves declare
([#151](https://github.com/sameeralam3127/linux-vitals/issues/151)). Per host:

```text
restarts x linux_vitals_heal_restart_timeout       the restarts themselves
+ linux_vitals_heal_settle_retries x _settle_delay the settle poll, per unsettled unit
+ linux_vitals_heal_stability_seconds              the stability window, once per host
```

The restart bound is what stops a single unit stalling the run. `systemctl
start` waits for the start job, and the only bound systemd itself applies is
the unit's `TimeoutStartSec=` -- disabled by default for `Type=oneshot`. An
enabled oneshot that hangs on a mount, a lock or a metadata service used to
block the task for as long as it hung, and because the shipped playbooks use
the linear strategy every other host waited at that task too, so no host
reached `vitals_report` and the run produced nothing at all.

The default 120 s is above systemd's own 90 s default start timeout, so a unit
with any finite `TimeoutStartSec=` still reaches its own verdict first.
Stopping the wait does not cancel the start job -- systemd carries on with it
-- so the unit is reported `"Manual Intervention Required"` with outcome
`unknown` and reason `restart_timeout`, which raises an `unknown` finding
rather than claiming either a fix or a failure. Raise it for hosts with
legitimately long-running oneshot jobs, exclude those units, or set it to `0`
to wait as long as it takes.

### Bounding what may be restarted

Failed-and-enabled is a statement about the host, not a policy. Three
guardrails narrow it, all off by default so a run that sets none of them
restarts exactly what it always did
([#148](https://github.com/sameeralam3127/linux-vitals/issues/148)):

```yaml
linux_vitals_heal_include_services: ["*"]   # in scope; globs, `.service` optional
linux_vitals_heal_exclude_services: []      # never restart these; wins over the include list
linux_vitals_heal_max_restarts: 0           # 0 = no limit on restarts per host per run
linux_vitals_heal_window_start: ""          # "" = any time; 24-hour HH:MM
linux_vitals_heal_window_end: ""            # an end before the start spans midnight
```

Patterns match the unit name as `service_facts` reports it, with the
`.service` suffix optional, so `nginx`, `nginx.service` and `nginx*` all match
`nginx.service`. Use the exclude list for anything you would not restart
unattended -- a database or clustered service, where an automatic restart can
trigger recovery or failover at the wrong moment, or a `Type=oneshot` backup
or migration job, which a restart runs again from the start.

The include and exclude lists decide per unit. The window and the cap decide
per host, and either stands the whole run down rather than letting part of it
through:

- **Outside the window**, nothing is restarted. The clock is read on the
  managed host when the decision is made -- not from facts gathered at the
  start of the play, which can be well before it. A host whose clock cannot
  be read is left alone, because a window that cannot be evaluated must not
  become no window at all.
- **Over `linux_vitals_heal_max_restarts`**, nothing is restarted. The first
  N of too many units is an arbitrary subset, and many units failing at once
  usually has one cause a restart will not fix -- a full disk, a failed mount,
  a bad config push -- which is when restarting everything is most likely to
  make things worse.

Setting one end of the window without the other fails the role with a message
rather than being guessed at.

Nothing a guardrail removes is dropped silently. Each skipped unit is reported
under `self_healing.skipped_by_policy` with a `reason`
(`excluded`, `not_included`, `outside_window`, `window_unknown`,
`over_max_restarts`) and a sentence saying why, so the report distinguishes
"self-healing tried and could not" from "self-healing never tried". Skipped
units keep whatever findings the scan already raised for them -- a guardrail
suppresses the restart, never the report.

## Maintenance workflow

Owned by `vitals_report`, set via `-e` rather than `group_vars` (a
maintenance id is a per-run value, not a fleet-wide default):

```bash
ansible-playbook -i inventory.ini sameeralam3127.linux_vitals.baseline \
  -e linux_vitals_maintenance_id=2026-07-12-patch-window
```

`linux_vitals_snapshot_dir` (default `{{ inventory_dir }}/reports/snapshots`)
controls where snapshots live if you want them somewhere other than next to
your other reports.

A fleet too large for one run is split into several runs that share the
maintenance id. Give each its own `-e linux_vitals_snapshot_shard=<name>`, so
that a shard id reused for other hosts is refused rather than merged; see
[Sharding a large fleet](performance.md#sharding-a-large-fleet).

## Report output and retention

```yaml
linux_vitals_output_path: "{{ inventory_dir }}/reports/linux_vitals_report.html"
linux_vitals_json_output_path: "{{ inventory_dir }}/reports/linux_vitals_report.json"
linux_vitals_metrics_output_path: ""  # Optional .prom textfile on the controller
linux_vitals_csv_output_path: ""      # Optional fleet CSV on the controller
linux_vitals_report_file_mode: "0644"
linux_vitals_report_dir_mode: "0755"
linux_vitals_report_title: "LinuxVitals Health Check Dashboard"
linux_vitals_archive_html_reports: true
linux_vitals_archive_json_reports: false
linux_vitals_report_archive_dir: "{{ linux_vitals_output_path | dirname }}/archive"
linux_vitals_report_retention_count: 10
```

- The **latest** report always overwrites `linux_vitals_output_path` /
  `linux_vitals_json_output_path`.
- Set `linux_vitals_json_output_path: ""` to skip JSON generation entirely.
- Set `linux_vitals_report_file_mode: "0600"` and
  `linux_vitals_report_dir_mode: "0700"` to keep reports, archives, and
  snapshots private to the automation user on a shared control node.
- Archived copies get a UTC timestamp suffix, e.g.
  `linux_vitals_report-20260712T120000Z.html`. Retention counts and prunes
  only the report's own archives, so several reports with different output
  paths can share one archive directory.
- Set `linux_vitals_report_retention_count: 0` to keep every archived
  report (no pruning).

Example: keep 30 days of HTML history, skip JSON archiving:

```yaml
linux_vitals_archive_html_reports: true
linux_vitals_archive_json_reports: false
linux_vitals_report_retention_count: 30
```

### Optional metrics and CSV destinations

Set either path to enable that export; both are off by default:

```yaml
linux_vitals_metrics_output_path: "/var/lib/node_exporter/textfile_collector/linux_vitals.prom"
linux_vitals_csv_output_path: "{{ inventory_dir }}/reports/linux_vitals_report.csv"
```

These are controller-side writes from the already collected report results,
with the configured report file/directory modes; there is no new discovery or
HTTP endpoint. Choose separate metrics, CSV, HTML and JSON paths, and separate
paths for concurrent runs. Metrics also require unique host identities.
Exports overwrite their files, without the HTML/JSON archive retention policy.
Setting a path back to `""` skips future writes but does not delete the old
file; remove obsolete exports explicitly, especially textfiles that would
otherwise keep being scraped. The [report guide](report-guide.md#optional-prometheus-textfile-and-csv-exports)
has a node_exporter scrape example, metric/CSV semantics and a file-age check.

### Object storage

Off by default. Switch it on to copy each run's snapshots and reports to an S3
bucket, and to fetch the snapshots a baseline or postcheck run needs from it.
That lets the two phases run on different control nodes, such as two CI jobs
([runbook](runbook.md#procedure-baseline-and-postcheck-in-separate-pipeline-runs)).

```yaml
linux_vitals_storage_enabled: false
linux_vitals_storage_backend: s3          # the only backend so far
linux_vitals_storage_bucket: ""           # required when enabled
linux_vitals_storage_prefix: linux-vitals
linux_vitals_storage_region: ""           # blank: the AWS chain decides
linux_vitals_storage_endpoint_url: ""     # MinIO, Ceph RGW, ...
linux_vitals_storage_profile: ""          # blank: the AWS chain decides
linux_vitals_storage_server_side_encryption: true
linux_vitals_storage_upload_reports: true
```

It needs the `amazon.aws` collection (10.x) and `boto3` on the control node.
Neither is a dependency of this collection, and neither is loaded while
storage is off. Credentials come only from the standard AWS chain:
environment, shared profile, or instance or pod role.

What is stored, under the prefix:

| Key | When | Written |
| --- | --- | --- |
| `snapshots/<maintenance id>/<phase>/<host>.json` | baseline and postcheck runs | each run, replacing the last |
| `snapshots/<maintenance id>/<phase>/.shards/<shard>.json` | baseline and postcheck runs | once; never replaced |
| `reports/<report name>-<timestamp>.html` and `.json` | every run, unless `linux_vitals_storage_upload_reports` is `false` | each run adds its own pair |

Before the snapshot step, a baseline or postcheck run fetches this phase's
shard manifests, so the shard checks see shards other control nodes recorded.
A postcheck run also fetches the baseline of each host it targets. Only files
the collection would have written itself are fetched, under names it builds
from the shard ids and the hosts in the play, whatever else the bucket holds.

The upload happens right after the reports are rendered and before any
notification. A failed upload does not stop the notifications or pages. The
run fails afterwards, before the pipeline gate, naming what was not stored. A
failure to list the bucket fails the run before any snapshot is written. A
missing bucket or an unusable prefix fails it at the start.

Nothing in the bucket is ever deleted; set lifecycle rules on the bucket for
retention.

## Notifications

Slack, email and the generic webhook are independent and can be combined.
Each resolves in the same order: an explicit inventory/`group_vars`/extra-vars
value wins; otherwise the matching `.env` value is used; otherwise the channel
is skipped. [Paging](#paging) resolves its keys the same way but is a different
kind of channel -- see below for how it differs.

**Webhook URLs are credentials.** A Slack incoming-webhook URL is all anyone
needs to post to that channel, and `linux_vitals_generic_webhook_headers` is
where an `Authorization` header goes. Keep both out of anything committed to
git -- use `.env` next to your inventory, or a vaulted variable.

The sending tasks run with `no_log`, so a failed notification reports the
channel and the HTTP status without printing the URL, the headers, or the
response. That means a failure looks like this:

```text
TASK [Fail when the Slack notification did not arrive] ***
[ERROR]: Task failed: Action failed: Slack notification failed: HTTP status -1
(the endpoint could not be reached). The webhook URL is withheld from this
message because it is a credential.
```

To debug the URL itself, exercise it by hand (`curl -X POST ...`) rather than
re-running with `-v`, which will not reveal it either.

### Slack

```yaml
linux_vitals_slack_message_header: "Nightly Fleet Health"
linux_vitals_slack_include_host_breakdown: true
linux_vitals_slack_max_hosts: 20
```

The summary is sent as [Block Kit](https://api.slack.com/block-kit): a colour
bar (green, amber, or red), a header, the counters in two columns, and the
per-host detail as a fixed-width table rather than one `|`-joined line per
host. See [report-guide.md](report-guide.md#the-slack-message) for the shape.

On a large fleet, `linux_vitals_slack_max_hosts` is the setting that matters.
Hosts are ordered worst-first, so the cap drops the hosts with nothing wrong
and the message ends with `+ N more host(s) not shown`. Leaving the breakdown
on for a 500-host fleet is fine; it is capped either way. Set
`linux_vitals_slack_include_host_breakdown: false` to drop per-host detail
entirely and keep only the counters.

```dotenv
# .env, next to your inventory
SLACK_WEBHOOK_URL="https://hooks.slack.com/services/your/team/webhook"
```

### Generic webhook

Useful for piping into an internal ChatOps bot, SIEM, or automation
platform. The payload is documented in
[report-guide.md](report-guide.md#generic-webhook-payload).

```yaml
linux_vitals_generic_webhook_enabled: true
linux_vitals_generic_webhook_headers:
  Authorization: "Bearer {{ lookup('ansible.builtin.env', 'WEBHOOK_TOKEN') }}"
```

```dotenv
GENERIC_WEBHOOK_URL="https://example.com/health-events"
```

### Email

```yaml
linux_vitals_email_enabled: true
linux_vitals_email_to:
  - "ops@example.com"
linux_vitals_email_port: 587
linux_vitals_email_secure: "starttls"
```

```dotenv
EMAIL_SMTP_HOST="smtp.example.com"
EMAIL_SMTP_USERNAME="smtp-user"
EMAIL_SMTP_PASSWORD="smtp-password"
```

The email is HTML, with the dashboard attached and a subject that carries the
result. For a plain-text body, no attachment, or a fixed subject:

```yaml
linux_vitals_email_format: "text"
linux_vitals_email_attach_report: false
linux_vitals_email_subject: "Fleet health check"
```

[report-guide.md](report-guide.md#email) describes what the email contains.

Email requires `community.general` (`ansible-galaxy collection install -r
requirements.yml`).

### Paging

PagerDuty and Opsgenie are per-alert services, so unlike the three channels
above they receive one event per host rather than one fleet summary
([#65](https://github.com/sameeralam3127/linux-vitals/issues/65)). Both are off
by default.

```yaml
linux_vitals_pagerduty_enabled: true
linux_vitals_paging_min_severity: critical   # info | warning | critical
```

```dotenv
PAGERDUTY_ROUTING_KEY="your-32-character-routing-key"
```

**What pages.** A host is paged when it has a `fail` finding at or above
`linux_vitals_paging_min_severity`, and the page's own severity is the worst
such finding. A `critical` finding pages as `critical`, a `warning` as
`warning`; Opsgenie priority follows (`P1`, `P3`, `P5`).

**What never does.**

| Finding or host | Pages? | Why |
| --- | --- | --- |
| `fail`, at or above the floor | **Yes** | A known problem |
| `fail`, below the floor | No | Listed in the page's `other_findings` if the host is paged for something else; otherwise only in the report |
| `unknown`, **whatever its severity** | **No** | A check that could not run is not a known problem, and nobody should be woken because a probe could not read a file |
| A host that could not be scanned at all | No | Same case one level up; it is in `summary.unreported_hosts`. Reachability is a monitoring system's job |

An `unknown` finding is **not dropped**. When a host is paged for something
else, its unknown checks are listed under `unknown_checks` in the event's
details (`custom_details` for PagerDuty, `details` for Opsgenie) with the
reason each could not run. A host whose only findings are unknown ones sends
nothing, and is named in a notice in the run output.

**One alert per host, and repeat runs update it.** The dedup key is
`linux-vitals:<inventory name>`, so a scheduled run that finds the same problem
adds to the open alert rather than paging again. Nothing is ever auto-resolved:
the collection keeps no state between runs, so it cannot know a clean host is
one it opened an alert for. Resolve in your paging service, or with its own
event rules.

**Failures fail the run.** A switched-on integration with no key is an error
before anything is sent, because a pager that silently has nowhere to send is
worse than one that says so. A refused event fails the run after the reports
are written, naming the host and the HTTP status. Events are retried only where
a retry can help -- no connection, 429, or 5xx -- up to three more times,
`linux_vitals_paging_retry_delay` seconds apart. As with every other channel,
the key is never printed and neither is the service's response; to see why an
event was refused, send it by hand with `curl`.

**What leaves your network.** Unlike the Slack summary, a page carries
per-host detail: the inventory name, hostname, IP address, OS, and each
finding's message and, for unknown ones, the reason. That goes to a third
party. See [threat-model.md](threat-model.md#what-leaves-your-network).

**Opsgenie.** Atlassian ended Opsgenie sales on 4 June 2025 and ends support on
5 April 2027, so `linux_vitals_opsgenie_enabled` is for teams that still run
it. It takes `linux_vitals_opsgenie_api_key` (or `OPSGENIE_API_KEY` in `.env`)
and `linux_vitals_opsgenie_alerts_url` for the EU instance.

## `.env` file

`vitals_report` reads `{{ inventory_dir }}/.env` -- next to your
inventory, not inside this collection -- if present. See
[.env.example](../.env.example). Values here are only used as a fallback
when the matching Ansible variable is unset; they never override an
explicit inventory/`group_vars`/extra-vars value. `.env` is read with
`no_log: true`, so its contents never appear in verbose task output.
