# Variable Reference

Every `linux_vitals_*` variable, grouped by the role whose `defaults/main.yml`
defines it. All four roles share one flat namespace by design -- see
[architecture.md](architecture.md#why-four-roles-one-variable-namespace).
Override any of these in inventory, `group_vars`, or `-e` extra vars.

## Playbook variables -- extra vars only

Read by the shipped playbooks (`healthcheck`, `baseline`, `postcheck`), not
by a role, so they have no `defaults/main.yml` entry. Pass them with `-e`:
a play's `hosts:` is resolved before inventory and group vars are loaded.

| Variable | Default | Description |
|---|---|---|
| `linux_vitals_hosts` | `linux_servers` | The inventory group or host pattern to scan: `all`, a group, or any pattern Ansible accepts (`web:db`, `web:&prod`, `web*`). Lets an existing inventory run with no file edits: `-e linux_vitals_hosts=all`. When it matches no host (after any `--limit`), the playbook fails before scanning, naming this variable, rather than matching nothing and exiting 0 ([#194](https://github.com/sameeralam3127/linux-vitals/issues/194)). |

## `vitals_scan` -- thresholds and windows

| Variable | Default | Description |
|---|---|---|
| `linux_vitals_log_window` | `"30 minutes ago"` | How far back `journalctl` is scanned for entries at `linux_vitals_log_priority` or worse, which feed `log_errors`. Until [#23](https://github.com/sameeralam3127/linux-vitals/issues/23) it matched lines containing `error` or `failed` instead. |
| `linux_vitals_audit_log_window` | `"7 days ago"` | How far back `journalctl` is scanned for kernel/grub/dracut/initramfs failure lines that populate `kernel.install_failure_excerpt` and `kernel.install_failures` as diagnostic evidence. Does not trigger `kernel_install_failures`, which inspects on-disk kernel artefacts instead ([#120](https://github.com/sameeralam3127/linux-vitals/issues/120)). They are matched on the managed host, so the whole window is read there but only matching lines reach the control node. |
| `linux_vitals_log_priority` | `err` | The journal priority `log_errors` counts, passed to `journalctl --priority`. One level means that level or worse, so `err` counts `err`, `crit`, `alert` and `emerg`. A range (`warning..emerg`) or a number (`0`-`7`) also works. Set `warning` to count warnings too. Errors a service writes to stdout/stderr without a priority prefix are stored at `info`, which only `info` (every entry) would count. |
| `linux_vitals_log_max_lines` | `2000` | The most journal lines either scan returns per host: the newest entries for `log_errors`, and the newest matching lines for `kernel.install_failure_excerpt`. Bounds what each host sends to the control node however large its journal is. A count equal to it means at least that many. Below `1`, `log_errors` is `unknown` and the audit excerpt is truncated to zero lines. |
| `linux_vitals_ram_warning_threshold` | `80` | RAM used % at or above which `ram_status` becomes `Warning`. |
| `linux_vitals_ram_critical_threshold` | `95` | RAM used % at or above which `ram_status` becomes `Critical` (and the host fails). |
| `linux_vitals_boot_warning_threshold` | `20` | Boot partition free % below which `boot_space_status` becomes `Low` (and the host fails). |
| `linux_vitals_disk_warning_threshold` | `80` | Filesystem used % at or above which `filesystem_space_low` is raised as `warning`, for every mount in scope. |
| `linux_vitals_disk_critical_threshold` | `95` | Filesystem used % at or above which `filesystem_space_low` is raised as `critical`. |
| `linux_vitals_disk_inode_warning_threshold` | `80` | Inode used % at or above which `filesystem_inodes_low` is raised as `warning`. Checked independently of space: a filesystem can have gigabytes free and still fail writes with an exhausted inode table. |
| `linux_vitals_disk_inode_critical_threshold` | `95` | Inode used % at or above which `filesystem_inodes_low` is raised as `critical`. |
| `linux_vitals_disk_exclude_fstypes` | kernel pseudo-filesystems, `squashfs`, `nfs`/`nfs3`/`nfs4`/`cifs` -- see [defaults](../roles/vitals_scan/defaults/main.yml) | Filesystem types excluded from capacity and inode checks by default. `tmpfs` and `overlay` are deliberately not excluded, since both can back a real, capacity-constrained mount (`tmpfs` for `/tmp` or `/dev/shm`, `overlay` for a container's own root). |
| `linux_vitals_disk_include_mounts` | `[]` | Mount points checked even though their filesystem type is excluded. |
| `linux_vitals_disk_exclude_mounts` | `/etc/hostname`, `/etc/hosts`, `/etc/resolv.conf` | Mount points never checked. Wins over `linux_vitals_disk_include_mounts` for a mount named in both. The default excludes the individual files container runtimes commonly bind-mount over these exact paths, which report the underlying host filesystem's size and inodes rather than a filesystem of their own. |
| `linux_vitals_disk_expected_readonly_mounts` | `[]` | Mount points allowed to be read-only without raising `filesystem_read_only`. |
| `linux_vitals_load_warning_threshold` | `1.5` | 5-minute load average **per online CPU** at or above which `cpu_load_high` is raised as `warning`. `1.0` means every CPU was busy on average, which a healthy batch host reaches routinely, so the default sits above it. [#34](https://github.com/sameeralam3127/linux-vitals/issues/34) |
| `linux_vitals_load_critical_threshold` | `3.0` | 5-minute load average per online CPU at or above which `cpu_load_high` is raised as `critical`. |
| `linux_vitals_psi_warning_threshold` | `25` | Pressure stall % (PSI `some avg60`: the share of the last minute in which at least one task waited) at or above which `pressure_stall_high` is raised as `warning` for that resource: CPU, memory or I/O. PSI needs kernel 4.20+ with PSI enabled; elsewhere it is reported as unsupported and raises nothing. |
| `linux_vitals_psi_critical_threshold` | `50` | Pressure stall % at or above which `pressure_stall_high` is raised as `critical`. |
| `linux_vitals_swap_rate_warning_threshold` | `100` | Pages swapped in plus out per second, over the sample below, at or above which `swap_paging_high` is raised as `warning`. |
| `linux_vitals_swap_rate_critical_threshold` | `1000` | Pages swapped per second at or above which `swap_paging_high` is raised as `critical`. |
| `linux_vitals_swap_sample_seconds` | `2` | Seconds between the two `/proc/vmstat` reads the swap rate is measured over. Every host waits this long once per scan. `0` skips the measurement and `swap_paging_high`; values above `60` are treated as `60`. |
| `linux_vitals_time_offset_warning_ms` | `100` | Absolute clock offset from the time source, in milliseconds, at or above which `time_offset_high` is raised as `warning`. Read from `chronyc -n tracking` or `ntpq -pn` while the time-sync daemon runs and is synchronised. `timedatectl` reports no offset, so a `systemd-timesyncd` host is checked for synchronisation only. A healthy NTP client sits within about 10 ms, so the default is ten times that. [#83](https://github.com/sameeralam3127/linux-vitals/issues/83) |
| `linux_vitals_time_offset_critical_ms` | `1000` | Absolute clock offset, in milliseconds, at or above which `time_offset_high` is raised as `critical`. At a second, log ordering across hosts and clustered stores break; Kerberos's default tolerance is 5 minutes, so this fires well before authentication fails. |
| `linux_vitals_security_updates_threshold` | `0` | `security_updates_pending` is raised when more security updates than this are pending, so `0` means any. On SUSE the count is security patches. [#82](https://github.com/sameeralam3127/linux-vitals/issues/82) |
| `linux_vitals_updates_pending_enabled` | `false` | Raise `updates_pending` (`info`) for pending updates of any kind. Off by default: almost every host has some, and under the default `linux_vitals_fail_on_severity` a default-on finding would fail most of a fleet. |
| `linux_vitals_updates_pending_threshold` | `0` | With `linux_vitals_updates_pending_enabled`, `updates_pending` is raised when more updates than this are pending. |
| `linux_vitals_package_metadata_max_age_days` | `7` | The scan never refreshes package metadata. When the newest cached metadata is older than this many days, or there is none, the counts are not trusted and `security_updates_pending` is raised as `unknown` with the age as its reason. |
| `linux_vitals_required_services` | `[]` | Extra must-run systemd units, checked by exact unit name exactly like `sssd`, `systemd-journald` and the resolved time-sync unit always are: a `required_service_inactive` finding when one is not running. Additive, not a replacement -- the built-in three are always checked regardless, which is why the empty default reproduces every earlier release's behaviour exactly ([#32](https://github.com/sameeralam3127/linux-vitals/issues/32)). E.g. `[nginx.service, postgresql.service, docker.service]`. |
| `linux_vitals_fail_on_severity` | `info` | Severity at or above which a finding fails the host. `info` means any finding fails it, which is the pre-severity behaviour. Raise to `warning`/`critical` to triage. Also moves the fleet health score. |
| `linux_vitals_finding_severity_overrides` | `{}` | Per-finding severity overrides, merged over the shipped map. E.g. `{apparmor_disabled: info}`. |
| `linux_vitals_finding_severities` | see [defaults](../roles/vitals_scan/defaults/main.yml) | The shipped finding-id to severity map. Prefer the overrides variable above; replacing this map means findings added later fall back to `warning`. |
| `linux_vitals_severity_order` | `[info, warning, critical]` | The severity ladder, least to most severe. Extend rather than reorder. |

## `vitals_heal` -- self-healing

| Variable | Default | Description |
|---|---|---|
| `linux_vitals_heal_enabled` | `false` | Opt-in switch. When `false`, `vitals_heal`'s tasks are skipped entirely -- no service restarts are attempted. |
| `linux_vitals_heal_settle_retries` | `10` | After the restarts, how many more times a unit still activating, deactivating or reloading is polled with `systemctl show` before the role stops waiting. A unit that has not settled by then is reported `Manual Intervention Required` with outcome `unknown`, never `Fixed`. |
| `linux_vitals_heal_settle_delay` | `3` | Seconds between those polls. With the retries above, a unit that has not settled is waited on for up to 30 s. A unit that has already settled costs one poll. |
| `linux_vitals_heal_stability_seconds` | `5` | How long a restarted unit that came up must stay active, on the same run, to be reported `Fixed`. A unit that fails or is restarted by systemd inside the window is `Failed to Fix`. Waited out once per host, and only on hosts where a restarted unit came up. A unit that dies later than this is still reported `Fixed`. |
| `linux_vitals_heal_restart_timeout` | `120` | Seconds one restart may block the run before the role stops waiting and lets the settle poll judge the unit. The only other bound is the unit's own `TimeoutStartSec=`, which systemd disables by default for `Type=oneshot`, so one hung start job otherwise blocks the role -- and, under the linear strategy, every other host with it. The default is above systemd's own 90 s default, so a unit with a finite start timeout still reaches its own verdict first. A restart cut short is reported `Manual Intervention Required` with outcome `unknown` and reason `restart_timeout`; the start job itself is not cancelled. `0` waits as long as it takes. [#151](https://github.com/sameeralam3127/linux-vitals/issues/151) |
| `linux_vitals_heal_include_services` | `["*"]` | Which failed units are in scope for a restart. Globs (`*`, `?`) matched against the unit name as `service_facts` reports it, with `.service` optional -- `nginx`, `nginx.service` and `nginx*` all match `nginx.service`. The default puts every failed, enabled unit in scope, which is the pre-guardrail behaviour. An empty list puts nothing in scope. [#148](https://github.com/sameeralam3127/linux-vitals/issues/148) |
| `linux_vitals_heal_exclude_services` | `[]` | Units never to restart, whatever the include list says. Matched the same way. For anything you would not restart unattended: a database or clustered service, where an automatic restart can trigger recovery or failover at the wrong moment, or a `Type=oneshot` job, which a restart runs again from the start. An excluded unit gets no `healing_results` entry and is reported under `self_healing.skipped_by_policy` with reason `excluded`. [#148](https://github.com/sameeralam3127/linux-vitals/issues/148) |
| `linux_vitals_heal_max_restarts` | `0` | The most units one run may restart on one host; `0` means no limit. Over the limit the host is left **entirely** alone -- every in-scope unit is skipped with reason `over_max_restarts` -- rather than restarting an arbitrary first N. Many units failing at once usually has one cause a restart will not fix. [#148](https://github.com/sameeralam3127/linux-vitals/issues/148) |
| `linux_vitals_heal_window_start` | `""` | Start of the time of day, on the managed host's own clock, when self-healing may act, as 24-hour `HH:MM`. Empty means any time. Must be set together with the end; one alone fails the role with a message. The clock is read on the host at the moment of the decision, not from gathered facts. A host whose clock cannot be read is skipped with reason `window_unknown`. [#148](https://github.com/sameeralam3127/linux-vitals/issues/148) |
| `linux_vitals_heal_window_end` | `""` | End of that window, as 24-hour `HH:MM`. An end before the start spans midnight, so `22:00`-`02:00` is the four hours around it. Outside the window every in-scope unit is skipped with reason `outside_window`. Unrelated to `linux_vitals_heal_stability_seconds`, which is how long a restart must hold rather than when one is allowed. [#148](https://github.com/sameeralam3127/linux-vitals/issues/148) |

## `vitals_certs` -- TLS certificate checks (opt-in)

| Variable | Default | Description |
|---|---|---|
| `linux_vitals_certs_enabled` | `false` | Opt-in switch. When `false` the role's tasks are skipped entirely -- no filesystem scan, no TLS connection. |
| `linux_vitals_cert_warning_days` | `30` | Days remaining at or below which a certificate produces a `warning` finding. |
| `linux_vitals_cert_critical_days` | `7` | Days remaining at or below which it produces `critical` instead. An already-expired certificate is always `critical`. |
| `linux_vitals_cert_fs_paths` | see [defaults](../roles/vitals_certs/defaults/main.yml) | Directories and files searched on each host. Missing paths are skipped. |
| `linux_vitals_cert_file_patterns` | `["*.crt", "*.pem", "*.cer"]` | Filename globs treated as certificates. A matching file holding no certificate (a `privkey.pem`) is skipped, not reported as broken. |
| `linux_vitals_cert_max_depth` | `3` | How far below each directory to descend. `2` covers `letsencrypt/live/<domain>/cert.pem`. |
| `linux_vitals_cert_trust_store_paths` | `[/etc/ssl/certs, /etc/pki/tls/certs, /etc/pki/ca-trust]` | Still scanned, but only report when already expired. The system CA bundle is hundreds of certificates that are not yours; reporting their expiry would bury every real finding. Set to `[]` to report on everything. |
| `linux_vitals_cert_endpoints` | `[]` | Live TLS endpoints, as `{host, port, server_name}`. Connections are made **from the managed host**, so `localhost` means what that host serves. Empty by default -- enabling the role must not start scanning the network. |
| `linux_vitals_cert_timeout` | `5` | Seconds to wait for a handshake before recording the endpoint as unreachable. |
| `linux_vitals_cert_weak_signature_algorithms` | `[md5, sha1]` | Matched case-insensitively as a substring, so `sha1` catches `ecdsa-with-SHA1`. |
| `linux_vitals_cert_minimum_tls_version` | `"TLSv1.2"` | Minimum acceptable negotiated version at an endpoint. |

## `vitals_report` -- maintenance workflow

| Variable | Default | Description |
|---|---|---|
| `linux_vitals_phase` | `"adhoc"` | One of `adhoc`, `baseline`, `postcheck`. Set by `playbooks/baseline.yml` / `postcheck.yml`; `healthcheck.yml` leaves it at `adhoc`. |
| `linux_vitals_maintenance_id` | `""` | Required (non-empty) when phase is `baseline` or `postcheck`. Correlates a baseline snapshot with its postcheck. Leading/trailing spaces are trimmed; `/`, `\`, control characters (including tabs and newlines), and a leading `.` are refused because this value names a directory under the snapshot root. Internal spaces remain valid. |
| `linux_vitals_snapshot_dir` | `"{{ inventory_dir }}/reports/snapshots"` | Root directory for per-host, per-phase JSON snapshots. |
| `linux_vitals_baseline_max_age_hours` | `72` | Warn during `postcheck` when a dated baseline is older than this many hours. Set to `0` to disable stale-baseline warnings; undated snapshots remain marked as age unknown. |
| `linux_vitals_snapshot_shard` | `""` | Names this run's part of a snapshot set shared by several runs of one maintenance id (a [sharded fleet](performance.md#sharding-a-large-fleet)). Each run records its hosts in `<maintenance_id>/<phase>/.shards/<shard>.json`; a run that reuses a shard id for hosts it was not recorded with fails before writing any snapshot. Re-running all or some of a shard's hosts is allowed. Empty records the run as shard `default` and only warns on a different host set. Letters, digits, `.`, `_`, `-`, starting with a letter or digit. |
| `linux_vitals_fail_on_status` | `""` | Optional final pipeline gate. Empty never fails the run; `any_fail` fails when failed hosts exceed the threshold; `regression` considers only Pass → Fail hosts during a `postcheck`. Reports and notifications are produced before the gate runs. |
| `linux_vitals_fail_threshold_count` | `0` | Number of failed/regressed hosts tolerated before the optional fleet gate returns non-zero. |

## `vitals_report` -- output and archiving

| Variable | Default | Description |
|---|---|---|
| `linux_vitals_output_path` | `"{{ inventory_dir }}/reports/linux_vitals_report.html"` | Where the HTML dashboard is written. |
| `linux_vitals_report_file_mode` | `"0644"` | Mode for generated HTML/JSON reports, optional metrics/CSV exports, archives, and per-host snapshots. Use `"0600"` to restrict reading to the automation user. |
| `linux_vitals_report_dir_mode` | `"0755"` | Mode for report, optional export, archive, and snapshot directories created by the role. Use `"0700"` to restrict traversal to the automation user. |
| `linux_vitals_json_output_path` | `"{{ inventory_dir }}/reports/linux_vitals_report.json"` | Where the JSON report is written. Set to `""` to skip JSON generation. |
| `linux_vitals_metrics_output_path` | `""` | Optional controller-side Prometheus text 0.0.4 file (use `.prom` for node_exporter's textfile collector). Empty disables generation; does not delete an old file. Must differ from CSV/HTML/JSON paths. |
| `linux_vitals_csv_output_path` | `""` | Optional controller-side 22-column fleet CSV. Empty disables generation; does not delete an old file. Must differ from metrics/HTML/JSON paths. See the [export guide](report-guide.md#optional-prometheus-textfile-and-csv-exports). |
| `linux_vitals_report_title` | `"LinuxVitals Health Check Dashboard"` | Title shown in the dashboard `<title>` and hero heading. |
| `linux_vitals_archive_html_reports` | `true` | Copy the HTML dashboard into `linux_vitals_report_archive_dir` with a UTC timestamp on every run. |
| `linux_vitals_archive_json_reports` | `false` | Same, for the JSON report. |
| `linux_vitals_report_archive_dir` | `"{{ linux_vitals_output_path \| dirname }}/archive"` | Where archived, timestamped copies are stored. |
| `linux_vitals_report_retention_count` | `10` | Keep only the newest N archived HTML/JSON files (per type) of this report; `0` disables pruning. Archives of other reports in the same directory are never counted or pruned. |
| `linux_vitals_archive_timestamp` | `""` | Override the UTC timestamp used for this run's archive filenames (mainly for testing); blank means "now". Pruning matches archives whose timestamp has the same shape, digits where this one has digits, so keep one format. |

## `vitals_report` -- Slack

| Variable | Default | Description |
|---|---|---|
| `linux_vitals_slack_webhook_url` | `""` | Slack incoming webhook URL. Falls back to `.env`'s `SLACK_WEBHOOK_URL` if blank. Empty means Slack is skipped. |
| `linux_vitals_slack_message_header` | `"LinuxVitals Health Check"` | Heading at the top of the Slack message. The footer names LinuxVitals regardless, so the message stays identifiable when this is customised. |
| `linux_vitals_slack_message_footer` | `""` | Optional last line of the Slack message. |
| `linux_vitals_slack_include_host_breakdown` | `true` | Include the per-host breakdown table in the Slack message and the email. `false` also stops the email attaching the dashboard. |
| `linux_vitals_slack_max_hosts` | `20` | Maximum rows in the Slack host-breakdown table. Hosts are ordered worst-first, so the cap drops the least interesting ones and the message gains a `+ N more host(s) not shown` note. Clamped to 25 at render time: the table is one text object and Slack caps those at 3000 characters. |

## `vitals_report` -- email

| Variable | Default | Description |
|---|---|---|
| `linux_vitals_email_enabled` | `false` | Must be `true`, with at least one recipient, for email to send. |
| `linux_vitals_email_to` | `[]` | Recipient list. |
| `linux_vitals_email_cc` | `[]` | CC list. |
| `linux_vitals_email_from` | `"linux-vitals@example.com"` | From address. |
| `linux_vitals_email_host` | `"localhost"` | SMTP host. Falls back to `.env`'s `EMAIL_SMTP_HOST` unless explicitly set to something other than `"localhost"`. |
| `linux_vitals_email_port` | `25` | SMTP port. |
| `linux_vitals_email_secure` | `"never"` | `community.general.mail`'s `secure` mode (`never`, `starttls`, `try`, `always`). |
| `linux_vitals_email_username` | `""` | SMTP username. Falls back to `.env`'s `EMAIL_SMTP_USERNAME`. |
| `linux_vitals_email_password` | `""` | SMTP password. Falls back to `.env`'s `EMAIL_SMTP_PASSWORD`. |
| `linux_vitals_email_subject` | `""` | Email subject line. Empty generates one that carries the result, for example `[LinuxVitals] FAIL · 7 hosts · 2 failing · 1 critical · postcheck lab-2026-10-16`. Any other value replaces it. Control characters, newlines among them, become spaces either way. |
| `linux_vitals_email_format` | `"html"` | `html` sends an inline-styled HTML body; `text` sends a plain-text body with the same content, one short block per host. |
| `linux_vitals_email_attach_report` | `true` | Attach the HTML dashboard (`linux_vitals_output_path`) to the email. Skipped when the dashboard file does not exist, and when `linux_vitals_slack_include_host_breakdown` is `false`. The dashboard is every host's detail, so this puts it in every recipient's mailbox; see [threat-model.md](threat-model.md#what-leaves-your-network). |

## `vitals_report` -- generic webhook

| Variable | Default | Description |
|---|---|---|
| `linux_vitals_generic_webhook_enabled` | `false` | Must be `true`, with a resolved URL, for the webhook to send. |
| `linux_vitals_generic_webhook_url` | `""` | Webhook URL. Falls back to `.env`'s `GENERIC_WEBHOOK_URL` if blank. |
| `linux_vitals_generic_webhook_headers` | `{}` | Extra HTTP headers (e.g. `Authorization`). |
| `linux_vitals_generic_webhook_status_code` | `200` | Expected HTTP status code for a successful POST. |

## `vitals_report` -- paging

| Variable | Default | Description |
|---|---|---|
| `linux_vitals_paging_min_severity` | `critical` | Lowest severity of a `fail` finding that pages (`info`, `warning`, `critical`). A host is paged when it has at least one at or above this; the page's severity is the worst one. An `unknown` finding never pages and never raises a page's severity, whatever severity it carries -- it is listed under `unknown_checks` in the details of a page sent for the same host. [#65](https://github.com/sameeralam3127/linux-vitals/issues/65) |
| `linux_vitals_paging_retry_delay` | `5` | Seconds before an event the service answered with 429 or a 5xx, or that never connected, is re-sent. At most three more attempts. Any other refusal is not retried. |
| `linux_vitals_pagerduty_enabled` | `false` | Send a PagerDuty Events API v2 event for each host that warrants a page. A routing key is then required; a missing one fails the run rather than silently paging nobody. |
| `linux_vitals_pagerduty_routing_key` | `""` | The integration (routing) key. Falls back to `.env`'s `PAGERDUTY_ROUTING_KEY` if blank. A credential. |
| `linux_vitals_pagerduty_events_url` | `https://events.pagerduty.com/v2/enqueue` | Events API v2 endpoint. Change it for a PagerDuty region that uses a different host. |
| `linux_vitals_opsgenie_enabled` | `false` | Send an Opsgenie alert for each host that warrants a page. An API key is then required. Atlassian ended Opsgenie sales on 4 June 2025 and ends support on 5 April 2027. |
| `linux_vitals_opsgenie_api_key` | `""` | The Opsgenie API integration key. Falls back to `.env`'s `OPSGENIE_API_KEY` if blank. A credential. |
| `linux_vitals_opsgenie_alerts_url` | `https://api.opsgenie.com/v2/alerts` | Create Alert endpoint. Change it for the EU instance or another region. |

## `vitals_report` -- object storage

| Variable | Default | Description |
| --- | --- | --- |
| `linux_vitals_storage_enabled` | `false` | Copy snapshots and reports to object storage, and fetch the snapshots a baseline or postcheck run needs from it, so the phases can run on different control nodes. Needs `amazon.aws` and `boto3` on the control node. [#65](https://github.com/sameeralam3127/linux-vitals/issues/65) |
| `linux_vitals_storage_backend` | `s3` | The backend. `s3` is the only one, and covers S3-compatible stores through the endpoint below. |
| `linux_vitals_storage_bucket` | `""` | The bucket. Required when storage is enabled; a blank one fails the run at the start. |
| `linux_vitals_storage_prefix` | `linux-vitals` | Key prefix for every object. Leading and trailing `/` are ignored; `.`/`..` or empty segments are refused. |
| `linux_vitals_storage_region` | `""` | The bucket's region. Blank leaves it to the AWS chain. |
| `linux_vitals_storage_endpoint_url` | `""` | Endpoint of an S3-compatible store such as MinIO. Blank uses Amazon S3. |
| `linux_vitals_storage_profile` | `""` | A profile from the AWS shared config. Blank leaves it to the AWS chain. There is no variable for a key: credentials come from the environment, a profile, or an instance or pod role. |
| `linux_vitals_storage_server_side_encryption` | `true` | Ask for SSE-S3 (AES256) on upload. Turn it off for an S3-compatible store without key management, which refuses it. |
| `linux_vitals_storage_upload_reports` | `true` | Upload the HTML dashboard and JSON report of every run under `<prefix>/reports/`. Snapshots are uploaded regardless in a baseline or postcheck run. |

## Facts computed at runtime (not overridable defaults)

These are set by role tasks, not `defaults/main.yml`, but are useful to
know when writing custom templates or downstream automation against
`linux_vitals_result` / the JSON report:

| Fact | Set by | Description |
|---|---|---|
| `linux_vitals_result` | `vitals_scan` (built), `vitals_heal` (partially updates), `vitals_report` (adds `comparison`) | The full per-host result object rendered into the dashboard/JSON. |
| `linux_vitals_summary` | `vitals_report/tasks/render.yml` | Fleet-wide rollup: `servers_checked`, `critical_error_count`, `failing_host_count` (an additive alias), `auto_fixed_count`, `health_score_pct`, `health_score_band`, `comparison_active`, `regressed_count`, `improved_count`, `new_hosts_count`, `snippet`. |
| `linux_vitals_result.comparison` | `vitals_scan` (default `{baseline_available: false}`), `vitals_report/tasks/compare.yml` (enriched during postcheck) | Before/after comparison for this host; see [report-guide.md](report-guide.md#json-report). |

## `.env` variables (not Ansible variables)

Read from `{{ inventory_dir }}/.env` by `vitals_report/tasks/config.yml`.
See [.env.example](../.env.example).

| Key | Maps to |
|---|---|
| `SLACK_WEBHOOK_URL` | `linux_vitals_slack_webhook_url` fallback |
| `GENERIC_WEBHOOK_URL` | `linux_vitals_generic_webhook_url` fallback |
| `PAGERDUTY_ROUTING_KEY` | `linux_vitals_pagerduty_routing_key` fallback |
| `OPSGENIE_API_KEY` | `linux_vitals_opsgenie_api_key` fallback |
| `EMAIL_SMTP_HOST` | `linux_vitals_email_host` fallback |
| `EMAIL_SMTP_USERNAME` | `linux_vitals_email_username` fallback |
| `EMAIL_SMTP_PASSWORD` | `linux_vitals_email_password` fallback |
