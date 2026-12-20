# Changelog

All notable changes to the `sameeralam3127.linux_vitals` collection are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Changed

- **`kernel_install_failures` now detects broken kernel installs from on-disk
  state rather than matching words in the journal**
  ([#120](https://github.com/sameeralam3127/linux-vitals/issues/120)). The
  previous audit-window regex matched routine kernel-ring messages (such as
  ACPI, USB, or driver errors prefixed with `kernel:`) on healthy hosts while
  missing scriptlet failures logged only to `/var/log/dnf.rpm.log` or
  `/var/log/apt/term.log`. For `latest_installed_kernel` (`<ver>`), the new
  probe (`kernel_install_probe.sh`) inspects:
  - the initramfs (`/boot/initramfs-<ver>.img` on RedHat,
    `/boot/initrd.img-<ver>` on Debian, `/boot/initrd-<ver>` on Suse, or the
    `initrd` path in a matching BLS/`systemd-boot` entry) for missing or
    zero-size files via `stat(1)`;
  - `/lib/modules/<ver>/modules.dep` for missing module dependencies (`depmod`
    did not run);
  - a matching BLS drop-in under `loader/entries/` or a GRUB `menuentry` in
    `grub.cfg`.

  When an artefact or bootloader configuration cannot be inspected (e.g.
  root-only `grub.cfg` or `loader/entries` without `become`) or an
  unrecognised UKI/`systemd-boot` layout is present, the check raises
  `kernel_install_failures` with `status: unknown` and a reason rather than
  firing falsely. Containers and kernel-less hosts report
  `kernel.install_state: unavailable` and raise no finding.
- **Message change:** `kernel_install_failures` no longer reports `"Kernel
  installation or bootloader related failures found in logs"`; it now names the
  kernel version and every missing or empty artefact (`"Incomplete install for
  kernel <ver>: ..."`), or `"Kernel installation state could not be
  inspected"` when `unknown`.
- `linux_vitals_audit_log_window`, `kernel.install_failures`, and
  `kernel.install_failure_excerpt` keep their names and shapes and now bound and
  supply diagnostic journal evidence only; journal lines never trigger
  `kernel_install_failures`.

### Added

- Additive host and JSON report fields under `kernel`: `install_state`
  (`kernel_install_state`), `missing_artefacts`
  (`kernel_install_missing_artefacts`), and `install_artefacts`
  (`kernel_install_artefacts`). The JSON report moves from `schema_version`
  `2.6` to `2.7`.

## [2.3.0] - 2026-12-06

### Added

- **Snapshots and reports can be kept in object storage, so baseline and
  postcheck can run in separate pipeline runs**
  ([#65](https://github.com/sameeralam3127/linux-vitals/issues/65)). Reports
  and snapshots only ever landed on the control node. An ephemeral one, such
  as a CI runner or an AWX/EE pod, lost them, and a postcheck in a later job
  found no baseline. With `linux_vitals_storage_enabled: true` and a
  `linux_vitals_storage_bucket`, a baseline or postcheck run fetches the shard
  manifests and baselines it reads from S3 before the snapshot step. After
  rendering, every run uploads its snapshots, its shard manifest and its HTML
  and JSON reports under `linux_vitals_storage_prefix`. S3-compatible stores
  work through `linux_vitals_storage_endpoint_url`. The feature is off by
  default and uses `amazon.aws` (10.x) and `boto3`, which are only needed
  when it is on. Credentials come from the standard AWS chain. A failed upload
  fails the run only after notifications and pages are sent. Nothing in the
  bucket is pruned. The procedure is in `docs/runbook.md`. The PagerDuty and
  Opsgenie half of #65 shipped earlier.

- **The scan reports pending package updates, and fires on pending security
  updates** ([#82](https://github.com/sameeralam3127/linux-vitals/issues/82)).
  It could not say what a patch window should apply, or whether the window
  applied it. A new probe asks the host's package manager, cache-only and
  read-only: `apt-get -s dist-upgrade` (security = upgrades from a
  `-security` pocket), `dnf5`/`dnf`/`yum` check-update plus their security
  advisories, or `zypper list-updates` plus needed security patches. It never
  refreshes metadata (no `apt-get update`, `dnf makecache` or `zypper
  refresh`), and reports the age of the cache it read. Two new findings:

  - `security_updates_pending` (`warning`): more security updates are pending
    than `linux_vitals_security_updates_threshold` (default `0`). `unknown`,
    with a reason, when nothing trustworthy could be counted: no cached
    metadata, metadata older than `linux_vitals_package_metadata_max_age_days`
    (default `7`), a failed query, or no supported package manager. The counts
    are then `null`, never `0`.
  - `updates_pending` (`info`): opt-in with
    `linux_vitals_updates_pending_enabled`, against
    `linux_vitals_updates_pending_threshold`. Off by default, because almost
    every host has some update pending and the default
    `linux_vitals_fail_on_severity` would fail it.

  The host result gains `updates_pending_count`,
  `security_updates_pending_count`, `updates_source` and
  `updates_metadata_age_days`. The JSON report carries them per host as
  `updates` and moves to `schema_version` `2.6`, and the dashboard shows a
  Package updates card. A host with a pending security update, or whose
  package cache is missing or older than a week, now fails where it passed
  before.

- **The dashboard shows the TLS certificate summary**
  ([#191](https://github.com/sameeralam3127/linux-vitals/issues/191)). The
  JSON report carried the `certificates` object from `vitals_certs`, but the
  HTML dashboard never rendered it, so certificates only appeared there when a
  `cert_*` finding fired and a clean scan looked the same as no scan. Each
  host that ran the role now has a *TLS certificates* card in its detail
  panel: certificates found, endpoints checked, expired count, soonest
  expiry, scanned paths, and the number of `cert_*` findings, or
  `No certificate findings.` when there are none. A host with no `openssl`
  binary shows `unknown` rather than a row of zeros. A host that did not run
  the role has no card, as the JSON report omits the object. The JSON report
  is unchanged.

- **The scan checks whether the clock is actually synchronised, and by how
  much it is off** ([#83](https://github.com/sameeralam3127/linux-vitals/issues/83)).
  `time_sync_absent` and `time_sync_inactive`, which are unchanged, only check
  that chronyd, ntpd or systemd-timesyncd is running. A daemon that runs but
  cannot reach its servers, or a clock that has drifted by minutes, passed.
  The scan now asks the running daemon's own tool, read-only and in the C
  locale: `chronyc -n tracking`, `ntpq -pn`, or `timedatectl show -p
  NTPSynchronized` for systemd-timesyncd and as the fallback when the
  daemon's tool is not installed. Two new findings:

  - `time_unsynchronised` (`warning`): the daemon reports no selected source,
    or `NTPSynchronized=no`. A query that cannot answer (no tool installed,
    the tool failing, output that does not parse) raises it as `unknown`,
    with a reason such as `chronyc exited 1: 506 Cannot talk to daemon`, so a
    clock nobody could read never reads as synchronised.
  - `time_offset_high`: the absolute offset is at or above
    `linux_vitals_time_offset_warning_ms` (default `100`, `warning`) or
    `linux_vitals_time_offset_critical_ms` (default `1000`, `critical`).
    `timedatectl` reports no offset, so a systemd-timesyncd host is checked
    for synchronisation only.

  Neither is raised while the daemon is missing or stopped, which the
  liveness findings already report. The host result gains
  `time_sync_synchronised`, `time_offset_ms` (milliseconds, positive when the
  host is ahead, `null` when nothing measured it) and `time_sync_source`
  (`chronyc`, `ntpq`, `timedatectl`, or `unavailable`). The JSON report
  carries them per host as `time_sync`, and moves to `schema_version` `2.5`.
  The dashboard's host detail shows them in a *Time synchronisation* card,
  where a source of `unavailable` reads as unknown.
  A host whose daemon runs but is not synchronised, or is offset past a
  threshold, now fails where it passed before.

- **Self-healing can be told what it may restart, when, and how much**
  ([#148](https://github.com/sameeralam3127/linux-vitals/issues/148)).
  `vitals_heal` previously restarted every unit that was failed and enabled at
  boot, with nothing to narrow it -- the only scoping was by host group, all
  units or none, which cannot express "restart nginx but never postgresql".
  Four new variables bound it:

  - `linux_vitals_heal_include_services` (default `["*"]`) and
    `linux_vitals_heal_exclude_services` (default `[]`) scope it by unit name.
    Patterns are globs (`*`, `?`) matched against the unit as `service_facts`
    reports it, with `.service` optional, so `nginx`, `nginx.service` and
    `nginx*` all match `nginx.service`. The exclude list wins, so a broad
    include with narrow carve-outs works.
  - `linux_vitals_heal_max_restarts` (default `0`, meaning no limit) caps
    restarts per host per run. Over the cap the host is left **entirely**
    alone rather than having an arbitrary first N restarted: many units
    failing at once usually has one cause a restart will not fix.
  - `linux_vitals_heal_window_start` / `linux_vitals_heal_window_end`
    (both default `""`, meaning any time) restrict restarts to a time of day
    on the managed host's own clock, read at the moment of the decision rather
    than from facts gathered at the start of the play. An end before the start
    spans midnight. A host whose clock cannot be read is left alone, so a
    window that cannot be evaluated does not become no window at all. Setting
    one end without the other fails the role with a message.

  All four default to the role's previous behaviour, so an existing run
  restarts exactly what it did before. These are unrelated to
  `linux_vitals_heal_stability_seconds`, which is how long a restart must hold
  rather than when one is permitted.

- **The report says which failed units self-healing did not attempt**
  ([#148](https://github.com/sameeralam3127/linux-vitals/issues/148)). The JSON
  report's `self_healing` object gains `skipped_by_policy`, one entry per unit
  a guardrail ruled out, with a stable `reason` (`excluded`, `not_included`,
  `outside_window`, `window_unknown`, `over_max_restarts`) and a `detail`
  sentence. This is what tells "self-healing tried and could not" from "it
  never tried", which the absence of a `healing_results` entry cannot. The
  dashboard lists them under the attempts. A skipped unit keeps every finding
  the scan raised for it -- a guardrail suppresses the restart, not the
  report. Report schema moves to `2.3`, additive over `2.2`: nothing was
  removed or renamed, `healing_results` keeps its shape and its three `result`
  values, and the new field is `[]` on a run that configured no guardrails.

- **PagerDuty and Opsgenie paging**
  ([#65](https://github.com/sameeralam3127/linux-vitals/issues/65)). Off by
  default. `linux_vitals_pagerduty_enabled` and `linux_vitals_opsgenie_enabled`
  send one Events API v2 event, or one Opsgenie alert, per host that has a
  finding worth waking someone for, with a stable dedup key
  (`linux-vitals:<inventory name>`) so a scheduled run that finds the same
  problem updates the open alert instead of paging again. Keys come from
  `linux_vitals_pagerduty_routing_key` / `linux_vitals_opsgenie_api_key` or
  `PAGERDUTY_ROUTING_KEY` / `OPSGENIE_API_KEY` in `.env`, and only ever enter
  a request inside a `no_log` task.

  Only a `fail` finding at or above `linux_vitals_paging_min_severity`
  (default `critical`) pages, and the page's severity is the worst such
  finding. An `unknown` finding -- a check that could not run -- **never pages
  and never raises a page's severity, whatever severity it carries**, because
  nobody should be woken by a probe that could not read a file. It is not
  dropped: it is listed with its reason under `unknown_checks` in the details of
  a page sent for the same host, and a host whose only findings are unknown ones
  is named in a notice in the run output. A host that could not be scanned at
  all is not paged either.

  A switched-on integration with no key fails the run rather than silently
  paging nobody, and a refused event fails it after the reports are written,
  naming the host and the HTTP status. Events are retried only on no
  connection, 429 or 5xx. As with every other channel the service's response is
  not echoed, since the endpoint URLs are operator-set. Nothing is
  auto-resolved: the collection keeps no state between runs. Atlassian ended
  Opsgenie sales on 4 June 2025 and ends support on 5 April 2027, so that half
  is for teams that still run it.

  A page carries per-host detail -- inventory name, hostname, IP address, OS and
  finding messages -- to a third party, unlike the Slack summary; see
  [Paging](docs/configuration-reference.md#paging) and the
  [threat model](docs/threat-model.md#what-leaves-your-network).

- Optional controller-side Prometheus text 0.0.4 and 22-column CSV fleet
  exports ([#35](https://github.com/sameeralam3127/linux-vitals/issues/35)).
  Set `linux_vitals_metrics_output_path` and/or `linux_vitals_csv_output_path`
  to enable them; both default to empty/off. They use already collected
  results, retain unknown-check visibility and leave HTML/JSON unchanged.
  Metrics work with node_exporter's textfile collector, without a new HTTP
  endpoint. Exports use the report modes; disabling an export leaves its old
  file in place for the operator to remove. CSV text formula prefixes are
  escaped with an apostrophe.

- **Security posture: firewall state, SSH daemon hardening, kernel taint,
  and reboot-blocking deleted libraries**
  ([#36](https://github.com/sameeralam3127/linux-vitals/issues/36)). The
  security section previously stopped at SELinux/AppArmor mode and failed
  logins. Four new read-only, distro-aware checks, each reporting the
  tool/source that answered so a missing checker is never mistaken for a
  clean result (the same `detection_supported`/`source` contract
  `reboot_required_source` already uses):

  - `firewall_inactive` (**critical**): tries `firewall-cmd --state`, then
    `ufw status verbose`, then a raw `nft list ruleset` / `iptables -S`
    check, in that order. "No firewall tool answered" is itself a confident,
    reportable finding, not an unknown one -- `unknown` is reserved for a
    tool that was present but could not be asked (a permission error, say).
  - `ssh_permit_root_login_insecure`, `ssh_password_authentication_enabled`
    (both **warning**, since a shop may run password auth intentionally --
    a conversation starter for [#8](https://github.com/sameeralam3127/linux-vitals/issues/8)'s
    severity pass) and `ssh_permit_empty_passwords_enabled` (**critical**):
    read from `sshd -T`, the *effective* configuration, never a guess at
    parsing `/etc/ssh/sshd_config`. Needs `become` on most hosts (see
    [docs/threat-model.md](docs/threat-model.md)); without it, or without
    `sshd` installed, the check is `unknown` with a reason rather than
    guessed at.
  - `kernel_tainted` (**warning**): one read of
    `/proc/sys/kernel/tainted`, always unprivileged. A non-zero value is
    decoded into the common taint bits (proprietary module, force-loaded
    module, out-of-tree module, and so on) rather than left as a bare
    number.
  - `reboot_blocking_deleted_libs` (**warning**): an `lsof +L1`-style scan
    for processes still holding a deleted shared library open after a
    patch -- distinct from `reboot_required`, since a process can hold a
    deleted library open for reasons unrelated to a pending kernel update.
    Reports PID and process name only, never full command lines. `lsof` is
    often not installed by default; its absence is `unknown`, not a clean
    result.

  Each host's report gains `firewall`, `ssh_hardening`, `kernel_taint`, and
  `reboot_blocking_processes` objects, and the dashboard's Security Controls
  card shows all four alongside SELinux/AppArmor. No new variables: like
  SELinux/AppArmor, every check always runs; retune severity per finding
  with `linux_vitals_finding_severity_overrides`. TLS/certificate posture
  remains out of scope here (already [#15](https://github.com/sameeralam3127/linux-vitals/issues/15)).

### Changed

- **The Galaxy description leads with patch-window validation**
  ([#193](https://github.com/sameeralam3127/linux-vitals/issues/193)):
  check every host before and after maintenance, and get a per-host
  before/after report and an exit code a pipeline can gate on. Galaxy tags
  gain `patching` and `changemanagement`, and drop `observability`.

- **The shipped playbooks scan any inventory, and fail when they would scan
  nothing** ([#194](https://github.com/sameeralam3127/linux-vitals/issues/194)).
  `healthcheck`, `baseline` and `postcheck` hardcoded `hosts: linux_servers`,
  so a first run against an existing inventory without that group matched no
  host, ran nothing, and exited 0, which read as a clean run. They now target
  `linux_vitals_hosts`, an extra var that takes any group or pattern:
  `-e linux_vitals_hosts=all`. Without it they still target `linux_servers`,
  so existing setups are unchanged. When the pattern matches no host, after
  any `--limit`, each playbook now fails before scanning, with a message
  naming the variable. That last part is the one behaviour change: a run that
  used to exit 0 having scanned nothing now exits non-zero.

- **The email is an email now, not the Slack plain-text fallback**
  ([#145](https://github.com/sameeralam3127/linux-vitals/issues/145)). It was
  `slack_message.txt.j2` sent as plain text: one long `|`-separated line per
  host, hosts in inventory order, no reason given for a host that failed on a
  warning, and the same subject on every run. It has templates of its own:
  - an **HTML body by default**, inline-styled, with the verdict and counts
    once, hosts that need attention worst-first with the findings that failed
    them (and the reason for any check that could not run), what changed since
    the baseline on a postcheck, and a compact table of every host by inventory
    name. `linux_vitals_email_format: text` sends the same content as plain
    text, one short block per host;
  - a **subject that carries the result**, e.g.
    `[LinuxVitals] FAIL · 7 hosts · 2 failing · 1 critical · postcheck lab-2026-10-16`.
    `linux_vitals_email_subject` now defaults to `""`; any value set still
    replaces the generated subject;
  - the **HTML dashboard attached** (`linux_vitals_email_attach_report`,
    default `true`). It puts every host's details into recipients' mailboxes;
    set it to `false` where that is not wanted, see `docs/threat-model.md`. It
    is never attached when `linux_vitals_slack_include_host_breakdown` is
    `false`.

  Anyone filtering mail on the old subject, `LinuxVitals Health Check
  Summary`, should match `[LinuxVitals]` instead or set
  `linux_vitals_email_subject` back to it. The Slack plain-text fallback and
  the generic webhook's `message` field are unchanged.

### Fixed

- **`cert_scan_unavailable` and `cert_endpoint_unreachable` report
  `status: unknown`**
  ([#119](https://github.com/sameeralam3127/linux-vitals/issues/119)).
  When a host has no `openssl`, or an endpoint could not be inspected, the
  findings previously had no `status`, so scoring recorded them as `fail`
  and could count a raised-threshold host as healthy. Both now carry
  `status: unknown` with a reason, contribute to `unknown_count`, and are
  left out of the health score. The finding-contract ratchet also scans
  `roles/vitals_certs/tasks`.

- **The dashboard fleet table works from the keyboard and with screen
  readers.** Column headers announce their sort direction. Host detail
  buttons identify their panels, and filtering keeps expanded states and
  visible results in sync. A skip link reaches the table directly, and RAM
  and pressure indicators include their status as text.
  [#177](https://github.com/sameeralam3127/linux-vitals/issues/177)

- **Boot space measures the filesystem that holds the kernels, not the ESP**
  ([#142](https://github.com/sameeralam3127/linux-vitals/issues/142)).
  With no separate `/boot` mount, `boot_space.yml` fell back to `/boot/efi`.
  On a GRUB host the kernels live on `/` and the EFI system partition holds
  only the bootloader, so the report showed the ESP's free space and judged
  `boot_space_low` against it. A host with `/boot` on `/` and no ESP showed
  `not-mounted` and `Not Available`. Boot space now measures the filesystem
  that contains `/boot`: `/boot` when it is a separate mount, otherwise `/`.
  The ESP is measured only on systemd-boot hosts, which install kernels
  there. `boot_space_status` takes the same values as before; on hosts with
  `/boot` on `/`, `boot_space.mount` now reads `/` and `boot_space_low` can
  fire for a full root filesystem.

- **A focused `--tags` run stops before scanning and names the command that
  works, instead of failing partway through on an undefined fact**
  ([#138](https://github.com/sameeralam3127/linux-vitals/issues/138)).
  The README and `docs/examples.md` gave `--tags kernel,reporting` for a
  kernel-only scan. It, and `security,reporting` and `boot,reporting`, ran
  part of the scan and then stopped on whichever fact that part never set,
  such as `linux_vitals_journalctl`, with no hint of the cause, because a
  host's result reads facts from every part of the scan. `vitals_scan` now
  refuses `kernel`, `security` or `boot` without `discovery` before any probe
  runs, with a message giving the command to use, e.g.
  `--tags discovery,kernel,reporting`. The docs give that command. A run of
  one part on its own is still tracked in #138.

- **Hosts that failed or were unreachable no longer vanish from the report,
  the health score and the postcheck comparison**
  ([#147](https://github.com/sameeralam3127/linux-vitals/issues/147)).

  **Who notices:** anyone reading a report, dashboard or Slack message from a
  run where at least one host could not be scanned. Those runs now read `FAIL`
  with a lower health score, where they previously read `PASS` with a score
  computed over the survivors. `ansible-playbook` already exited non-zero on
  them, so the exit code does not change -- only what a person reads. A run
  where every host answered produces the same numbers as before, and no field
  was removed, renamed or changed type.

  The report was built from `ansible_play_hosts`, which drops a host the
  moment it fails or goes unreachable. Everything downstream counted from that
  list: `servers_checked`, `health_score_pct`, `critical_error_count`, the
  `PASS`/`FAIL` verdict, `regressed_count` and the pipeline gate. Nothing
  named the missing hosts. So ten hosts baselined, patched and rebooted, three
  of which never came back, produced a postcheck dashboard reporting 7 servers
  checked, a health score of 100 % (Excellent), overall `PASS` and 0
  regressed -- with the three hosts that regressed furthest absent from every
  number and every list. An operator could not tell "all good" from "a third
  of my fleet was unreachable". It is [#62](https://github.com/sameeralam3127/linux-vitals/issues/62)'s
  rule, that a check nobody could run must never read as clean, applied at
  fleet level instead of per host.

  - `vitals_report` now compares the hosts the play targeted
    (`ansible_play_hosts_all`, the same list the shard manifest records) with
    the hosts that produced a `linux_vitals_result`, and carries the
    difference in the summary as **`unreported_hosts`**, with
    `unreported_host_count` and `missing_postcheck_count`. Each entry has an
    `inventory_name`, a `status` of `Unknown`, a `reason`, and
    `baseline_available`. That is the shape the finding contract already uses
    for a check that could not run; it is deliberately not a row in `hosts`,
    whose `status` keeps its two values `Pass` and `Fail` so that a consumer
    branching on them is unaffected (docs/compatibility.md).
  - **The health score's denominator is now every targeted host**, not every
    host that answered. A host nobody could scan can never be in the
    numerator, so it lowers the score instead of leaving the sum. The
    Prometheus `linux_vitals_health_score_pct` gauge, which recomputes the
    score, uses the same denominator, and a new
    `linux_vitals_unreported_hosts` gauge carries the count.
  - **`overall_status` is `FAIL` whenever a targeted host produced no result.**
    It is now derived once, in `render.yml`, rather than re-derived in four
    templates, so the JSON report, the webhook payload and both Slack messages
    cannot disagree on the verdict.
  - **Both pipeline gates count them.** `any_fail` counts
    `failing_host_count + unreported_host_count`; `regression` counts
    `regressed_count + missing_postcheck_count`. A host with no baseline
    cannot have regressed, and `any_fail` is the gate that catches it. Before
    this, the gate passed on exactly the run that most needed stopping.
  - **A vanished host is visible wherever a reader looks.** The dashboard has
    a *Not checked* tile and a panel naming each host above the host table --
    a host nobody reached cannot be found by filtering a table it is not in.
    The Slack message has a counter, a block and a red colour bar; the
    plain-text message and the email body list each host; the generic webhook
    payload carries the three summary fields, since its `hosts` array is a
    per-host subset and a host with no result has no fields to subset; the CSV
    export gets a row per host with `status` `Unknown` and blank measurements;
    and the JSON report is at `schema_version` `2.4`.

  The one case that still cannot be reported is a run where *every* host is
  unreachable: the rendering tasks are `run_once` and need one host left in the
  play to run on. `ansible-playbook` exits non-zero, and no report is written
  at all, which is not the same as a report that says everything is fine.
  Documented in `docs/report-guide.md` and `docs/runbook.md`.
- **One hung start job can no longer stall a whole fleet's run**
  ([#151](https://github.com/sameeralam3127/linux-vitals/issues/151)).
  `vitals_heal` restarts a failed unit with `state: restarted`, which runs
  `systemctl start` and waits for the start job. Nothing on the Ansible side
  bounded that wait, and the only bound systemd applies is the unit's own
  `TimeoutStartSec=` -- which it disables by default for `Type=oneshot`. An
  enabled oneshot that failed at boot and then hangs when re-run (on a network
  mount, a lock, a metadata service) blocked the task for as long as it hung,
  and because the shipped playbooks use the linear strategy every other host
  waited at that task too: no host reached `vitals_report`, so the run produced
  no dashboard, no JSON report and no notification at all.

  The restart is now bounded per unit by the new
  `linux_vitals_heal_restart_timeout` (default `120`, `0` to wait as long as
  it takes). Every wait the role can add is now driven by its own variables:
  the restart bound per unit, the settle budget per unit that has not settled,
  and the stability window once per host. Cutting a wait short does not cancel
  the start job -- systemd carries on with it -- so the unit is reported
  `Manual Intervention Required` with outcome `unknown` and the new reason
  `restart_timeout`, which raises an `unknown` finding with the detail as its
  reason (#62) rather than claiming either a fix or a failure. The default is
  above systemd's own 90 s default start timeout, so a unit with any finite
  `TimeoutStartSec=` still reaches its own verdict first and no run that
  completes today is cut short.

- **A oneshot unit that self-healing re-runs successfully is no longer a
  critical manual follow-up**
  ([#152](https://github.com/sameeralam3127/linux-vitals/issues/152)).
  A `Type=oneshot` unit without `RemainAfterExit=yes` is `inactive` when it
  succeeds, not `active`. The outcome logic read every `inactive` unit as
  `still_failed`/`inactive`, so a site's own setup or backup job that
  self-healing had just re-run successfully raised `service_manual_followup`
  at `critical`, landed at the top of Slack's "Needs attention first", and
  carried a `detail` saying it had succeeded.

  The verification polls now also read `Type` and `RemainAfterExit`, and a
  oneshot with no `RemainAfterExit=yes` that ends `inactive` with
  `Result=success` is reported `Fixed` with the new reason `ran_successfully`.
  `Type` is what tells it from a long-running unit that died and is now
  inactive, and `Result` from a oneshot that was killed or timed out; both of
  those keep the outcome they always had, so no real failure turns into a
  pass.

  `result` and `outcome` keep the three values each they have always had --
  only `reason` gained values, always inside an existing `outcome` -- so a
  consumer that reads only `result`, or joins on a `reason` it does not know,
  still reads every entry correctly.
  [compatibility.md](docs/compatibility.md#what-counts-as-breaking) now says
  so, and the outcome tables in
  [report-guide.md](docs/report-guide.md#self-healing-outcomes) and
  [runbook.md](docs/runbook.md) cover both new reasons.
- **`kernel_install_failures` no longer counts the scan's own Ansible
  invocation lines** ([#133](https://github.com/sameeralam3127/linux-vitals/issues/133)).
  A regression in the bounded-journal change released in 2.2.0
  ([#23](https://github.com/sameeralam3127/linux-vitals/issues/23)): that moved
  the match from the control node onto the host and passed the pattern to
  `grep` as an argument, and Ansible writes `ansible-<module> Invoked with
  <args>` to the target journal as every module starts, so the kernel-failure
  probe's arguments -- which contain the pattern itself -- matched that line.
  The bootloader probe's invocation matched too: its embedded script mentions
  GRUB and failure. Both lines are written before `journalctl` runs, so on
  any host whose journal receives module invocations, which includes RHEL by
  default,
  every run counted itself: `kernel_install_failures` was at least 2 on a
  perfectly healthy host, grew by one per run per probe until the lines aged
  out of `linux_vitals_audit_log_window`, and after a few runs the five-line
  excerpt held nothing but the scan's own commands. Under the default
  `linux_vitals_fail_on_severity: info` the host failed. The probe now drops
  those lines on the host, after the pattern match and before the line cap, on
  two exclusions: the marker it already carries in its own arguments, which
  also matches what earlier runs wrote, and the shape of an Ansible invocation
  log, which covers the bootloader probe and any other module. An
  `Invoked with` line records a module starting, never a failure, and no
  kernel-install, dracut, initramfs or bootloader tool writes those words, so
  what a genuine failure logs is unchanged. Either exclusion selecting nothing
  is still a clean read, not an `unknown`.

- **Probes that could not run no longer read as clean on the boot, kernel and
  SELinux checks** ([#150](https://github.com/sameeralam3127/linux-vitals/issues/150)).
  Four silent paths are now reported honestly, in the same way #118 already
  handled the journals:

  - A bootloader whose boot environment is **present but unreadable**
    (`grubby`/`grub2-editenv` failing without privileges) raises
    `bootloader_mismatch` as `unknown`, with the tools' own stderr as the
    `reason`. A host with no boot configuration at all (container, EFI-stub,
    cloud boot) still raises nothing -- there is nothing to check. The probe
    prints an extra `reason=` line only in the second case, and the state
    schema gained an optional `bootloader.reason` (schema stays `1`).
  - A latest-kernel probe that produced **no answer** (`/lib/modules` unreadable
    or empty) raises `kernel_not_latest` as `unknown` instead of a plain
    "not on the latest kernel", and while it is unanswered the reboot fallback
    no longer claims anything from the kernel comparison either —
    `reboot_required_source` stays `unavailable`.
  - A **missing or failing `getenforce`** on a RedHat-family host (e.g. an
    image without `libselinux-utils`) raises `selinux_disabled` as `unknown`
    with a reason; a `getenforce` that ran and said `Disabled` is still a plain
    failure. (A missing `aa-status` on Debian-family hosts remains tracked by
    [#39](https://github.com/sameeralam3127/linux-vitals/issues/39).)
  - A **failing `needs-restarting`** on RedHat family no longer drops the
    tool's error: `reboot_reason` carries the probe's `detail`
    (`needs-restarting exited 2: ...`, `needs-restarting is not installed ...`)
    in both unsupported branches, instead of the reason saying no check is
    available while holding no clue about what the tool said.

  Three new golden fixtures pin each new unknown path
  (`fedora_bootloader_unreadable`, `rocky_kernel_unanswered`,
  `rocky_selinux_unanswered`), and `rocky_degraded`'s golden gains the
  `needs-restarting is not installed` detail in its `reboot_reason`.
  Documented in
  [kernel-reboot-detection.md](docs/kernel-reboot-detection.md#known-edge-cases)
  and [report-guide.md](docs/report-guide.md#unreadable-boot-environment-and-selinux-probes).

### Security

- **CI and the release workflow install their tooling from hashed lockfiles**
  ([#74](https://github.com/sameeralam3127/linux-vitals/issues/74)). CI
  installed `requirements-dev.txt` as written. Those are minimum versions, so
  a package published upstream between two runs changed what CI, the release
  build and the Galaxy publish job ran, with no commit in this repository.
  Every CI install now comes from a lockfile that pins every package,
  dependencies included, to one version and its sha256 hashes, installed with
  `--require-hashes`: `requirements/ci.txt`, `requirements/publish.txt`
  (ansible-core alone, for the job that holds the Galaxy key),
  `requirements/docs.txt`, and `.github/constraints/tooling-floor.txt` for
  the ansible-core 2.16 jobs. `requirements-dev.txt` keeps its minimum
  versions for contributors. Dependabot bumps the lockfiles with it, and
  `.github/scripts/lock-tooling.sh` regenerates them. The unpinned `pip
  install --upgrade pip` steps are gone.

- **Static analysis findings that were reviewed and accepted are recorded,
  each with its reason** ([#72](https://github.com/sameeralam3127/linux-vitals/issues/72)).
  A SonarQube scan raised about 40 findings, most of them deliberate design
  decisions the scanner cannot see the reason for, so every scan raised them
  again and buried any real finding. The new `sonar-project.properties` keeps
  `molecule/` and `demo/` out of analysis, as `SECURITY.md` keeps them out of
  scope. It also records the decisions: the TLS probe's disabled certificate
  and hostname verification (the feature: it reports what an endpoint serves),
  the `EMAIL_SMTP_PASSWORD` regex (a key name, not a secret), the redaction
  tests' sentinel secrets, and file modes in test fixtures. `SECURITY.md`
  links to it, and a test keeps every recorded decision pointing at a file
  that exists. The report and snapshot file modes stay analysed.

- **A host's `inventory_hostname` is validated before it becomes a snapshot
  filename** ([#176](https://github.com/sameeralam3127/linux-vitals/issues/176)).
  `snapshot.yml` already refused a `linux_vitals_maintenance_id` or
  `linux_vitals_snapshot_shard` that was not a single path component (#153),
  but then wrote each host's snapshot to
  `<maintenance id>/<phase>/{{ inventory_hostname }}.json` with no check on
  the hostname. A host named `../host-x`, or any name holding a `/` -- which a
  dynamic inventory can produce from a cloud tag or a container name without
  anyone typing it -- wrote its snapshot above the phase directory, and the
  postcheck then looked for its baseline inside that directory, found nothing,
  and reported the host as having no baseline rather than as an error. A
  `baseline` or `postcheck` run now fails that host, before writing anything,
  with a message naming the host and what is wrong with the name.

  The name is refused rather than rewritten: sanitising would map `web/01` and
  `web_01` onto one filename and let one host's snapshot overwrite another's,
  and the filename is the identity the postcheck reads a baseline back by, so
  it has to stay equal to the inventory name. Only the badly named host fails,
  so the rest of the fleet still gets its snapshots. Ordinary hostnames,
  including fully qualified ones such as `web01.example.com`, are unaffected.

- **The TLS certificate probe's handshake floor is pinned to TLS 1.2**
  (CodeQL `py/insecure-protocol`). `vitals_certs` built its client context
  with `ssl.PROTOCOL_TLS_CLIENT` and left the minimum protocol version to the
  interpreter. On Python 3.10 built against OpenSSL 1.1.1 or newer that is
  already TLS 1.2, so most hosts are unaffected -- but the floor was a
  property of how Python was built rather than of this collection, and an
  older interpreter or OpenSSL floors it at TLS 1.0, which this probe would
  then have negotiated outbound to a managed endpoint. It is now set
  explicitly and asserted by a test.

  While confirming this, `cert_weak_tls_version` turned out to be unable to
  fire at its default threshold -- an endpoint serving obsolete TLS fails the
  handshake and is reported as a connection error rather than as a weak-TLS
  finding. That is tracked separately as
  [#180](https://github.com/sameeralam3127/linux-vitals/issues/180); this
  change documents the limit rather than hiding it.

- **Each release is a GitHub Release with a checksum and build provenance**
  ([#195](https://github.com/sameeralam3127/linux-vitals/issues/195)). The
  release workflow published to Galaxy but never created a GitHub Release, so
  the repository's latest release lagged Galaxy and nothing tied the Galaxy
  tarball to a commit. After the Galaxy publish, a new `github-release` job
  now creates the Release from the tag, with that version's CHANGELOG section
  as notes, and attaches the tarball and a `SHA256SUMS` file. It first checks
  the tarball is byte-identical to the one Galaxy serves, and attests its build
  provenance, so `gh attestation verify <tarball> --repo
  sameeralam3127/linux-vitals` ties a Galaxy download to the tagged commit.
  Only that job gets `contents: write`, `id-token: write` and
  `attestations: write`; the publish job, which holds the Galaxy key, stays
  read-only.

### Documentation

- The documentation is a site now,
  <https://sameeralam3127.github.io/linux-vitals/docs/>, built from `docs/` on
  every merge to `main`, and Galaxy's documentation link points to it. The
  README is shorter and links into the site. The collection tarball no longer
  carries `docs/`; read it on the site or in the repository.
- List tested distribution images, ansible-core floor coverage and container limits.
- The Molecule scenarios test Fedora 44 and openSUSE Leap 16.0 in place of
  Fedora 42 and Leap 15.6, which reached end of life in 2026.
- The security posture checks
  ([#36](https://github.com/sameeralam3127/linux-vitals/issues/36)) are
  listed under this release. An earlier copy of this file, and of the 2.2.0
  GitHub Release notes, listed them under 2.2.0, which did not ship them.

## [2.2.0] - 2026-11-03

### Added

- **Postcheck reports show when each baseline was captured**
  ([#154](https://github.com/sameeralam3127/linux-vitals/issues/154)).
  Snapshots now record a UTC capture timestamp, and comparisons report its age.
  Baselines older than `linux_vitals_baseline_max_age_hours` (72 hours by
  default) are flagged; set the limit to `0` to disable stale-age warnings.
  Undated or malformed timestamps remain visible as an unknown age. The JSON
  summary adds the configured limit and counts of stale and unknown-age
  baselines. Additive within schema `2.2`.

### Changed

- **Failing hosts are labeled accurately in report summaries**
  ([#143](https://github.com/sameeralam3127/linux-vitals/issues/143)). The
  `summary.snippet` and Slack, email and webhook `message` wording now say
  "N Failing Host(s)" instead of "N Critical Error(s)"; they count hosts whose
  final status is `Fail`, regardless of finding severity. Anyone matching
  those labels in the text will need to update their match and should read
  `critical_error_count` for the count instead.

- **`log_errors` now counts journal entries at priority `err` or worse,
  instead of lines containing `error` or `failed`**
  ([#23](https://github.com/sameeralam3127/linux-vitals/issues/23)). The
  keyword match counted benign lines (`failed=0`, `0 errors`, paths such as
  `error_log`, Ansible's own module invocations) and failed hosts on them
  under the default `linux_vitals_fail_on_severity: info`. Anyone who reads
  `log_errors` or the JSON report's `logs.error_count` will see different,
  usually lower, numbers, and `log_excerpt` now shows those entries. Two
  things no longer count: warning-level messages (systemd's
  `Failed with result '...'` lines among them), and errors a service writes
  to stdout or stderr without a syslog priority prefix, which journald stores
  at `info`. Set `linux_vitals_log_priority: warning` to count warnings
  again. The finding id, its severity and the report shape are unchanged.

- `vitals_scan`'s 1,048-line `discovery.yml` is split into one task file per
  concern, which `discovery.yml` imports in order
  ([#27](https://github.com/sameeralam3127/linux-vitals/issues/27)). No
  behaviour change: the same tasks run in the same order with the same tags
  and conditions, and no golden file changed. The layout, and what each file
  has to run after, is in
  [docs/architecture.md](docs/architecture.md#vitals_scan-task-layout).

### Fixed

- **Maintenance snapshot IDs are validated and trimmed consistently**
  ([#153](https://github.com/sameeralam3127/linux-vitals/issues/153)). Anyone
  running a `baseline` or `postcheck` with an ID containing `/`, `\`, a leading
  `.`, or a control character will now get an error before a snapshot is
  written. Leading and trailing spaces are trimmed, so padded IDs use the
  trimmed snapshot directory; an open window whose baseline was written on
  2.1.0 with a padded ID will not find that baseline at the trimmed path.
  `report.json`'s `maintenance_id` is also trimmed. Finish any open maintenance
  windows before upgrading, or rename the snapshot directory to a valid ID.

- **The failed-login check no longer reports a clean host when it could
  not run** ([#39](https://github.com/sameeralam3127/linux-vitals/issues/39)).
  `lastb` reads `/var/log/btmp`, which is `0600`/`0660 root:utmp`; without
  `become` it failed, the probe discarded the error, and the host showed
  *"No failed login attempts found"*. A run without `become`, a host without
  `lastb`, a host with no `/var/log/btmp`, and a failing `lastb` now each
  raise `failed_logins` with `status: unknown` and their own `reason`, and
  `last_failed_login` reads `Not checked: <reason>`. Under the default
  threshold such a host now fails, and it never counts as healthy. **Expect
  this on unprivileged runs and on minimal or container images**, which have
  no `btmp`; see [docs/troubleshooting.md](docs/troubleshooting.md#failed-logins-or-apparmor-reported-as-unknown).

- **A missing `aa-status` is no longer read as "AppArmor disabled"**
  ([#39](https://github.com/sameeralam3127/linux-vitals/issues/39)). On a
  Debian-family host, `apparmor_disabled` is `unknown` with a reason when
  `aa-status` is not installed or cannot read AppArmor's state, and
  `apparmor_status` gains the values `not-installed` and `unknown` beside
  `enabled` and `disabled`. RedHat- and SUSE-family hosts without
  `aa-status` now report `not-installed` rather than `disabled`; they raise
  no AppArmor finding, as before. The `fail` finding's message is now
  *"AppArmor is disabled"*.

- **Self-healing no longer reports a service `Fixed` before the restart has
  held** ([#24](https://github.com/sameeralam3127/linux-vitals/issues/24)).
  `vitals_heal` read each unit's state once, straight after restarting it. A
  `Type=simple` unit counts as started as soon as it forks, so one that died a
  second later was still running at that look and was reported `Fixed`, and
  counted in `auto_fixed_count`. Each restarted unit is now polled with
  `systemctl show` until it is active, failed or inactive, and a unit that came
  up must still be active, on the same run, after a stability window. One that
  dies or is restarted by systemd in that window is `Failed to Fix`.

  When the check itself cannot complete -- the unit is still starting when the
  budget runs out, or its state cannot be read -- the attempt is
  `Manual Intervention Required` and its `service_manual_followup` finding is
  `unknown`, with the reason, instead of defaulting to the optimistic reading.
  Each `healing_results` entry gains `outcome` (`fixed`, `still_failed`,
  `unknown`), a `reason` code that tells "still activating", "failed" and
  "the restart command errored" apart, and a `detail` sentence, which the
  dashboard shows. `result` keeps its three values and their meaning for
  units that settle at once, so nothing that reads `result` changes; adding a
  fourth value would have been a breaking change. Additive within schema
  `2.1`.

  New variables, with defaults that cost nothing on a host where nothing was
  restarted: `linux_vitals_heal_settle_retries` (`10`) and
  `linux_vitals_heal_settle_delay` (`3`) bound the polling at 30 s per
  unsettled unit, and `linux_vitals_heal_stability_seconds` (`5`) is waited
  out once per host. Molecule gains a unit that dies 3 s after starting and a
  `Type=notify` unit that takes 5 s to become ready.

  Restart errors are now visible: `failed_when: false` on the restart had
  hidden every one. A unit whose start job failed (a `Type=notify` or forking
  service that cannot start, such as sssd with a broken config) is still
  `Failed to Fix`, now with a `detail` saying the restart reported an error.
  Only a restart that errored without leaving a failed unit -- the unit not
  found, its state unreadable -- is `Manual Intervention Required` with
  reason `restart_error`.

  One outcome changes because the state now comes from systemd's
  `ActiveState` rather than `service_facts`, which reports only
  `SubState=running` as running: a oneshot `RemainAfterExit=yes` unit that
  restarts cleanly (`active (exited)`) is now `Fixed`, where it used to be
  `Manual Intervention Required`.

- Unreadable, failed or unavailable system journals now raise `log_errors` and
  `kernel_install_failures` as `unknown`, with a reason, instead of reporting
  a clean log ([#118](https://github.com/sameeralam3127/linux-vitals/issues/118)).
  Reads explicitly select the system journal; partial user-only reads are not clean.
- **Journal scans are bounded and filtered on the managed host**
  ([#23](https://github.com/sameeralam3127/linux-vitals/issues/23)). Both
  scans used to ship their whole time window (by default 30 minutes and
  7 days of journal) to the control node, so a chatty host could exhaust the
  control node's memory, and the run got slower the less healthy the fleet
  was. Now the
  error scan asks `journalctl` for entries at `linux_vitals_log_priority`
  (new, default `err`) or worse, the kernel-failure scan is matched by `grep`
  on the host with the same pattern as before, and each returns at most
  `linux_vitals_log_max_lines` (new, default `2000`) lines, the newest ones.
  A count that reaches the cap means at least that many. Only each count and
  its five-line excerpt are kept; the internal facts
  `linux_vitals_log_matches` and `linux_vitals_kernel_failure_matches`, which
  held every matching line, are gone. `kernel_install_failures` matches what
  it always did. The kernel-failure scan runs under `bash` for `pipefail`;
  every supported distribution ships it, and a host without it reports the
  finding as `unknown` rather than clean. A `linux_vitals_log_max_lines`
  below `1` also makes both journal findings `unknown`.
- `last_reboot` reports `Unknown` when `who -b` returns empty,
  whitespace-only, or missing output, and strips the `system boot` prefix
  from normal timestamps
  ([#122](https://github.com/sameeralam3127/linux-vitals/issues/122)).
- **A delivered email no longer fails the run**
  ([#29](https://github.com/sameeralam3127/linux-vitals/issues/29)). Since
  1.2.1, `notify.yml` treated the mail module's `changed` flag as proof of
  delivery, but `community.general.mail` never sets it. Every email that
  arrived was reported as `Email notification failed while talking to
  <host>:<port>`, the run exited non-zero, and with email enabled the generic
  webhook, which is sent after it, never went out. The check now looks for
  the module's success message instead. Any other result, including a server
  that refused some recipients, is still reported as a failure.
- **Retention pruning no longer deletes another report's archives**
  ([#26](https://github.com/sameeralam3127/linux-vitals/issues/26)). Pruning
  matched `<stem>-*<ext>`, so with two reports in one archive directory whose
  names share a prefix -- `linux_vitals_report.html` and a shard's
  `linux_vitals_report-web.html` -- the first report's pruning also counted
  the second's archives. A letter sorts above a digit, so it kept those and
  deleted its own history. Pruning now matches only `<stem>-<timestamp><ext>`
  with a timestamp shaped like this run's. Anything else that the old glob
  happened to match is no longer pruned: a hand-made
  `linux_vitals_report-backup.html`, or archives from before a change to the
  format of `linux_vitals_archive_timestamp`. Delete those by hand if you
  relied on pruning for them.
- **Each run archives the report it rendered.** The archive was a copy of
  `linux_vitals_output_path`, which two runs writing the same output path at
  once could replace in between, archiving the other run's report twice and
  this one's never. The archive is now rendered from the template, which costs
  one more render per archived report. Reports, archives and snapshots were
  already written to a temporary file and renamed into place, so a reader
  never saw a partial one; that is now covered by a test and documented in
  [docs/architecture.md](docs/architecture.md#runs-that-share-a-directory),
  with what concurrent runs can and cannot safely share.

### Added

- **Findings carry a `references` field, additive and empty for now**
  ([#43](https://github.com/sameeralam3127/linux-vitals/issues/43)). Every
  finding in the JSON report and generic webhook payload now has a
  `references` list, meant to name the exact external control identifiers
  it maps to -- a CIS or STIG rule number, for example. This release adds
  only the field itself: no mapping is populated. An approximate or guessed
  control number is worse than none on something an audit might quote, and
  verifying the exact section numbers of the CIS Distribution Independent
  Linux Benchmark (which several findings this collection already has --
  `selinux_disabled`, `apparmor_disabled`, `time_sync_absent`,
  `time_sync_inactive` -- plausibly map to) needs the benchmark document
  itself, not a best guess. `schema_version` moves from `2.1` to `2.2`
  for this reason alone; nothing else in the report changed. The HTML
  dashboard shows each reference as a small badge next to the finding it
  maps, rendering nothing when the list is empty, which is every finding
  today.

- **Filesystem capacity and inode checks** ([#30](https://github.com/sameeralam3127/linux-vitals/issues/30)).
  Until now the only disk check was `/boot`, so a host with `/var` or `/data`
  pinned at 99% full, or a web of small files eating every inode on `/tmp`,
  reported `Pass`. One new probe-free task, `filesystems.yml`, reads the
  per-mount facts Ansible already gathers (`ansible_facts.mounts`) -- no new
  shell-outs or permissions needed. Every real filesystem is in scope except
  the pseudo/network ones listed in `linux_vitals_disk_exclude_fstypes`
  (`proc`, `nfs`, `squashfs`, and the like); add or drop specific mounts with
  `linux_vitals_disk_include_mounts` / `_exclude_mounts`. `tmpfs` and
  `overlay` are deliberately not in that default list -- both back real,
  capacity-constrained mounts in common setups (`tmpfs` for `/tmp` or
  `/dev/shm`, `overlay` for a container's own root), and excluding either
  would silently drop a mount an operator genuinely wants checked. `/` is
  also always in scope regardless of its filesystem type, as a backstop
  independent of that default. `linux_vitals_disk_exclude_mounts` now also
  excludes `/etc/hostname`, `/etc/hosts` and `/etc/resolv.conf` by default:
  container runtimes commonly bind-mount individual host files over these
  exact paths, each reporting the host disk's own size and inodes rather
  than a filesystem of their own. A host whose mount facts come back
  completely empty (some fact-gathering environments can't read the mount
  table at all) is reported as one `Unknown` mount for `/`, rather than as
  an empty, unchecked filesystems list. Five findings, one per mount except
  the last:

  - `filesystem_space_low`: used space at or above 80% / 95%
    (`linux_vitals_disk_warning_threshold`, `_critical_threshold`).
  - `filesystem_inodes_low`: used inodes at or above 80% / 95%
    (`linux_vitals_disk_inode_warning_threshold`, `_critical_threshold`).
  - `filesystem_read_only`: the mount is read-only and not listed in
    `linux_vitals_disk_expected_readonly_mounts` -- always `critical`, since
    an unexpectedly read-only filesystem is usually a remount after an I/O
    error.
  - `filesystem_unavailable`: a mount's size or inode facts could not be
    read; `unknown` with a reason.
  - `filesystem_probe_degraded`: host-level, fires at most once, when one or
    more mounts returned unreadable facts.

  This also fixes a long-standing bug: a `/boot` entry with no size data
  used to compute 0% free and wrongly raise `boot_space_low`. That case now
  resolves `boot_space.status` to the existing `Not Available` value, and
  `filesystem_unavailable` covers `/boot` like any other mount so the gap is
  still reported. Each host gains a `filesystems` object in the JSON report
  (additive, schema `2.2` in this release) with `worst_status`, `worst_mount`, and the
  full per-mount list; numeric fields are `null`, never `0`, when a mount's
  status is `Unknown`. The dashboard shows the worst filesystem status next
  to boot space, and the full per-mount breakdown in the host detail. On a
  fresh checkout of a 5-host fleet with nothing wrong, this adds zero new
  findings; on a host with a full `/var`, it now shows up instead of only
  reading `Pass` on free RAM and `/boot`.

- **`summary.failing_host_count`** is an additive alias for
  `critical_error_count`, which remains unchanged for compatibility. The
  report's schema is `2.2` in this release, moved by the `references` field
  above rather than by this alias.
- **Every failed systemd unit is now reported, and the required-service
  list is configurable**
  ([#32](https://github.com/sameeralam3127/linux-vitals/issues/32)).
  `vitals_scan` used to check exactly three services by name (`sssd`,
  `systemd-journald`, the resolved time-sync unit), so a host with eight
  failed units still reported `Pass` as long as those three were running.
  Each host now gains `failed_units` (unit name and whether it is confirmed
  enabled) and `failed_unit_count` in the JSON report, read from the
  `service_facts` the scan already gathers -- no new command. Disabled,
  masked, static, and missing units are excluded, so the count is not
  "every stopped unit on the host." A new `failed_units_present` finding
  (`warning`) fires on the count of units confirmed enabled; a crashed unit
  whose enabled state service_facts could not preserve is still listed, but
  counted conservatively rather than guessed. A new list variable,
  `linux_vitals_required_services` (default `[]`), lets a fleet declare its
  own must-run units (`nginx`, `postgresql`, `docker`, ...) per group or
  host; each is checked the same way as the built-in three via a new
  `required_service_inactive` finding. The empty default is additive on top
  of the built-in three, which always run regardless -- so leaving the
  variable unset reproduces every earlier release's behaviour exactly. The
  dashboard shows failed units in the host detail next to self-healing
  outcomes.

- **CPU saturation, pressure stall and swap activity checks** ([#34](https://github.com/sameeralam3127/linux-vitals/issues/34)).
  Memory used to be the only pressure signal, so a host pinned at load 40
  with a thrashing swap device reported `Pass` as long as it had free RAM.
  One new read-only probe, `pressure.yml`, reads `/proc/loadavg`, the online
  CPU count, `/proc/pressure/{cpu,memory,io}`, swap use from `/proc/meminfo`,
  and two `/proc/vmstat` reads `linux_vitals_swap_sample_seconds` apart
  (default 2). Three findings, each raised as `warning` or `critical` by
  threshold:

  - `cpu_load_high`: 5-minute load average **per CPU** at or above 1.5 / 3.0
    (`linux_vitals_load_warning_threshold`, `_critical_threshold`).
  - `pressure_stall_high`: one per resource (`subject` `cpu`, `memory` or
    `io`) whose PSI `some avg60` is at or above 25 / 50 %.
  - `swap_paging_high`: pages swapped in plus out per second at or above
    100 / 1000.

  A kernel without PSI (before 4.20, or PSI disabled as openSUSE ships it)
  is reported as unsupported, with `null` values and the kernel's reason,
  never as zero, and raises no PSI finding. A value that could not be read,
  or a probe that could not run, raises the finding as `unknown` with the
  reason (#62). Each host gains a `pressure` object in the JSON report
  (additive, schema `2.2` in this release). The dashboard shows load, worst stall and
  swap rate under each RAM meter, and the full breakdown in the host detail.
  Every scan now waits `linux_vitals_swap_sample_seconds` once per host for
  the swap rate; set it to `0` to skip that.

- **A finding can say that a check could not run**
  ([#62](https://github.com/sameeralam3127/linux-vitals/issues/62)). Until
  now a check that failed to run -- a command missing, a log unreadable --
  produced no finding, so the host read as clean. Every finding now carries a
  `status`: `fail` (the check ran and found something wrong, and what every
  finding has meant so far) or `unknown` (it could not run), with a `reason`
  for `unknown`. An unknown finding is classified like any other, so under
  the default threshold it fails the host. Each host gains `unknown_count`,
  and the summary `unknown_host_count`. The health score counts a host as
  healthy only if it passes **and** every check on it ran, so a raised
  `linux_vitals_fail_on_severity` cannot hide one. The dashboard marks each
  unknown finding with its reason, adds an `N unknown` pill beside the
  host's status, and adds a *Hosts with unknown checks* tile.

  `final_status` is still `Pass` or `Fail`: a third value would be misread by
  any consumer checking `status == "Fail"`. The report's `schema_version`
  moves to `2.1`, additively; nothing existing changed type or meaning, and
  a 2.x baseline's findings are read as `fail`. Journal checks now raise
  `unknown` (#118), and so do the failed-login and AppArmor checks
  ([#39](https://github.com/sameeralam3127/linux-vitals/issues/39), under
  *Fixed*). `tests/test_finding_contract.py` now fails if a
  new scan probe sets `failed_when: false`, so a new check is reviewed
  against the contract before it can reintroduce a false-clean report. See
  [docs/report-guide.md](docs/report-guide.md#status-when-a-check-could-not-run).

- **Tests for notification delivery, skip conditions and `.env` precedence**
  ([#29](https://github.com/sameeralam3127/linux-vitals/issues/29)).
  `tests/test_notification_delivery.py` runs the real `config.yml` and
  `notify.yml` against an HTTP listener and an SMTP sink on 127.0.0.1. It
  asserts that an inventory or extra-vars value wins over `.env`, that `.env`
  is used when inventory is unset (the 1.0.2 regression), that a channel set
  in neither is skipped, and that each skip condition skips its send with
  nothing arriving. It also checks that each Slack post, webhook post and
  email carries what the role's templates render. The run uses a copy of the
  collection seeded with decoy `.env` files, so a developer's real `.env` is
  never read. No behaviour change apart from the email fix above; see
  [docs/testing.md](docs/testing.md#notification-delivery-tests).

- **Snapshot sets record which runs wrote them, and a reused shard id is
  refused** ([#26](https://github.com/sameeralam3127/linux-vitals/issues/26)).
  A large fleet is sharded into several runs that share one
  `linux_vitals_maintenance_id`, and nothing told that apart from two
  different fleets reusing an id: both silently merged into one snapshot set,
  and the postcheck compared whatever was there. Each `baseline` and
  `postcheck` run now records its hosts once, before writing any snapshot, in
  `<snapshot_dir>/<maintenance_id>/<phase>/.shards/<shard>.json`. The new
  `linux_vitals_snapshot_shard` names the shard. A run whose shard id was
  recorded with other hosts fails before writing anything, naming the hosts
  and the fix. Re-running a shard, whole or with `--limit`, and adding new
  shards are allowed. See
  [docs/performance.md](docs/performance.md#sharding-a-large-fleet).

  With the variable left empty, as every existing setup has it, the run is
  shard `default`, and a run with other hosts prints a warning instead of
  failing. Refusing it would break sequential per-group runs that share a
  maintenance id, which work today, so that only becomes an error for runs
  that name their shard. A snapshot set written by an earlier release (host
  snapshots, no `.shards/`) is used as before; the first run to reach it names
  any snapshots in it that it will not overwrite. The `.shards/` directory is
  hidden, so `<phase>/*.json` still lists only host snapshots.

### Documentation

- [docs/compatibility.md](docs/compatibility.md) defines the public
  interface, what counts as a breaking change, and how a variable, field or
  finding is deprecated and removed.
- `docs/architecture.md` and `CONTRIBUTING.md` state the rule for new checks:
  tell "ran and found nothing" from "could not run", and raise an `unknown`
  finding for the second.
- `docs/roadmap.md` moves the notification send-path tests
  ([#29](https://github.com/sameeralam3127/linux-vitals/issues/29)) from
  2.2.0 to 2.3.0
  ([#126](https://github.com/sameeralam3127/linux-vitals/issues/126)).

## [2.1.0] - 2026-10-10

No breaking changes: every entry is additive or a fix, and each new variable
defaults to the 2.0.0 behaviour. `schema_version` stays `2.0`. One fix changes
a type on ansible-core 2.16 only: the comparison's RAM fields were strings
there and are now numbers, as they already were on every newer core (see
*Fixed*).

### Added

- **An opt-in fleet health gate can fail a pipeline**
  ([#41](https://github.com/sameeralam3127/linux-vitals/issues/41)).
  `linux_vitals_fail_on_status: any_fail` makes the run fail when more hosts
  fail than `linux_vitals_fail_threshold_count` (default `0`);
  `regression` counts only hosts that went from `Pass` at baseline to `Fail`
  in a postcheck. The gate is the last task of `vitals_report`, so reports,
  archives and notifications are always written first. The default, empty,
  keeps the exit code independent of fleet health, as before. See
  [docs/getting-started.md](docs/getting-started.md#fail-a-ci-pipeline-on-fleet-health).
  Thanks [@Tiyatrotist](https://github.com/Tiyatrotist).

- **Molecule scenarios for Debian 12 and Amazon Linux 2023**
  ([#105](https://github.com/sameeralam3127/linux-vitals/pull/105)). CI now
  runs six distributions; Debian exercises the `reboot-required-file` path and
  Amazon Linux the `needs-restarting` path. Thanks
  [@Tiyatrotist](https://github.com/Tiyatrotist).

- **Golden-file tests for every scan finding**
  ([#98](https://github.com/sameeralam3127/linux-vitals/issues/98)).
  Fourteen fixture hosts -- Ubuntu, Rocky, Fedora and openSUSE, each healthy,
  degraded and critical, plus two known-bug cases -- run through the real,
  unmodified `vitals_scan` tasks, and the per-host result is compared with a
  snapshot in `tests/golden/`. Every finding the scan can raise from collected
  state fires in at least one fixture. The behaviour changes planned for 2.2
  (#62, #39, #24, #30, #23) will each show up as a golden diff in their pull
  request. The same snapshots pass on ansible-core 2.16 and the
  newest core. No behaviour change; see
  [docs/testing.md](docs/testing.md#golden-file-tests).

- **Report and snapshot permissions are configurable**
  ([#61](https://github.com/sameeralam3127/linux-vitals/issues/61)).
  `linux_vitals_report_file_mode` and `linux_vitals_report_dir_mode` apply to
  generated reports, archives, snapshots, and directories. The existing
  `0644`/`0755` defaults remain unchanged; operators on shared control nodes
  can opt into `0600`/`0700`. Thanks [@GreedyC](https://github.com/GreedyC).

- **CI now tests the ansible-core floor**
  ([#47](https://github.com/sameeralam3127/linux-vitals/issues/47)).
  `meta/runtime.yml` has always declared 2.16, but CI only ever ran the newest
  core, and two total failures on 2.16 (#45, #49) reached users through a
  green build. The validate job (syntax check, ansible-lint, pytest) now also
  runs on ansible-core 2.16 with Python 3.10, and Molecule runs the Rocky
  scenario on it. The floor is pinned by
  `.github/constraints/ansible-core-floor.txt`, checked against
  `meta/runtime.yml` by `tests/test_ci_floor.py`, and documented in
  [docs/testing.md](docs/testing.md#ansible-core-versions).

### Changed

- **`vitals_scan` refuses to run in check mode**
  ([#38](https://github.com/sameeralam3127/linux-vitals/issues/38)). Under
  `--check`, Ansible skips the discovery probes, so the scan used to fail
  a few tasks later on an undefined fact (`object of type 'dict' has no
  attribute 'services'`). It now stops before discovery with one message
  explaining why and saying to run without `--check`. Check mode never
  worked, so no working run is affected. Thanks
  [@Tiyatrotist](https://github.com/Tiyatrotist).

- Set the source checkout's fact cache timeout explicitly to one hour and
  document cache reuse, cold scans, and cleanup of retired hosts
  ([#25](https://github.com/sameeralam3127/linux-vitals/issues/25)).

- Document the `community.general` version constraint needed when installing
  on ansible-core 2.16, and what the `Collection community.general does not
  support Ansible version 2.16.x` warning means
  ([#86](https://github.com/sameeralam3127/linux-vitals/issues/86)). Thanks
  [@rupayon123](https://github.com/rupayon123).

- Build the required-service status map in one shared task for both initial
  scanning and post-healing refresh, preventing the two paths from drifting
  ([#28](https://github.com/sameeralam3127/linux-vitals/issues/28)). Thanks
  [@rupayon123](https://github.com/rupayon123).

- CI Python tooling installs now require binary wheels with
  `--only-binary :all:`, preventing dependency source build scripts from
  running during installation
  ([#74](https://github.com/sameeralam3127/linux-vitals/issues/74)).

### Fixed

- **The comparison's RAM fields were strings on ansible-core 2.16.**
  `comparison.ram_used_pct_before`, `ram_used_pct_after`, and
  `ram_used_pct_delta` reached `report.json` as `"91.0"` on 2.16 -- the
  declared floor -- and as `91.0` on newer cores, so a consumer doing
  arithmetic on the delta got a different type depending on who ran the
  playbook ([#81](https://github.com/sameeralam3127/linux-vitals/issues/81)).
  They are now numbers on every core. The test asserts the type as well as the
  value, because on a newer core the value alone would pass either way.

- **The generic webhook never sent on ansible-core 2.16**, the declared floor,
  in any release since 1.0.0
  ([#85](https://github.com/sameeralam3127/linux-vitals/issues/85)). On 2.16
  the template lookup turns JSON-looking output into a dict before
  `from_json` sees it, and `from_json` raised on the dict. The error happened
  while templating the arguments of a `no_log` task, so the operator saw only
  `"censored"` and never the actionable "Generic webhook notification failed"
  message. The payload is now parsed only when the lookup returns a string,
  and is rendered in its own task outside `no_log` -- as the Slack payload
  already was -- so a template error is visible. The URL and headers, which
  are the credentials, stay masked. The Slack Block Kit payload used the same
  pattern and gets the same fix; it only worked on 2.16 by accident of its
  content.

  `tests/test_core216_compat.py` now rejects a template lookup piped straight
  into `from_json`, since a runtime test passes on any newer core.

### Documentation

- `CONTRIBUTING.md` opens with a short first-pull-request path -- pick a
  labelled issue, run pytest, open the PR, and let CI run Molecule and the
  ansible-core 2.16 suite -- and its stale lint command, role count and
  publishing steps are corrected.
- `docs/roadmap.md` is replanned to end in January 2027, with 2.2.0 -- Trust
  at the end of November and 2.3.0 -- Coverage at the end of January.

## [2.0.0] - 2026-09-24

**Breaking for anything that reads the JSON report, the generic webhook
payload, or the `linux_vitals_result` host fact.** Findings changed from
strings to `{id, message, severity}` objects (see *Changed*), which is why
this is a major release rather than 1.4.0. Before upgrading:

- Update any consumer of `findings`, `comparison.new_findings`, or
  `comparison.resolved_findings` to key on `(.id, .subject)` -- stable, and
  unique within a host -- and to treat `.message` as display text only.
  `schema_version` is now `2.0`, so a consumer can branch on it.
- A maintenance window can span the upgrade: a baseline taken on 1.x is
  translated to 2.0 ids, so a finding that persists through the window is
  reported as neither new nor resolved.
- The pass/fail outcome of a run is unchanged: `linux_vitals_fail_on_severity`
  defaults to `info`, the behaviour of every earlier release.
- The Slack message is restructured and its default header changed (see
  *Added*). Set `linux_vitals_slack_message_header` to keep the old one.

A `requirements.yml` pin of `<2.0.0` keeps you on 1.3.1 until the consumers
are updated.

### Added

- **The Slack summary is now Block Kit, not one plain-text blob**
  ([#52](https://github.com/sameeralam3127/linux-vitals/issues/52)). The
  message gains a colour bar (green / amber / red), a header, the counters in
  two columns, and one block per host with labelled fields -- replacing the
  run-on line of nine `|`-separated fields that soft-wrapped into a paragraph
  at exactly the moment there was most to read. `FAIL` no longer has the same
  visual weight as `Uptime`.

  New `linux_vitals_slack_max_hosts` (default `20`) caps the table rows.
  Hosts are ordered worst-first -- critical, warning, info, then the rest --
  so the cap drops the hosts with nothing wrong, and the message ends with
  `+ N more host(s) not shown`. This fixes a real failure rather than tidying
  output: the old template looped over every host uncapped, so a fleet of
  roughly 175+ produced a message past Slack's 40,000-character limit, and
  Slack refused it with a bare HTTP 400 that `no_log` made almost impossible
  to diagnose.

  The per-host detail is a fixed-width table in a code block. Slack has no
  table primitive, and a code block is the only way to get columns that line
  up. It is also one block rather than one per host, so the block count no
  longer grows with the fleet.

  The top-level `text` field carries a single short line
  (`LinuxVitals: FAIL — 3 host(s) checked, 1 critical, 0 auto-fixed`), which
  doubles as the mobile push preview. It is **not** the full plain-text
  summary: Slack renders that field *above* the attachment, so sending the
  whole summary there printed the old-style message above the new card.
  `slack_message.txt.j2` is unchanged and still carried by the email body and
  the generic webhook's `message` field.

  `linux_vitals_slack_message_header` now defaults to
  `LinuxVitals Health Check` instead of `Standard Maintenance Summary`, and a
  footer naming LinuxVitals is always present so a customised header does not
  make the message unidentifiable in a busy channel.

- **An operator runbook** ([#6](https://github.com/sameeralam3127/linux-vitals/issues/6)),
  at [docs/runbook.md](docs/runbook.md). One section per finding -- what it
  actually means, the commands to confirm it independently, and what to do --
  plus procedures for a maintenance window, a fleet-wide alert, onboarding a
  host, and enabling self-healing safely. It closes with what LinuxVitals gets
  wrong, and where, so nobody chases a phantom: a host missing from a report
  is not a passing host, an absent `failed_logins` finding is not evidence of
  no failed logins, and a service reported `Fixed` may have died again.

  Written against finding ids rather than message text, so rewording a finding
  does not silently invalidate the runbook.


- **`vitals_certs`: TLS certificate expiry and hardening checks**
  ([#15](https://github.com/sameeralam3127/linux-vitals/issues/15)). A fourth,
  opt-in role (`linux_vitals_certs_enabled: false` by default) that reads
  certificates from the filesystem and, optionally, from live TLS endpoints,
  and reports expiry, weak signature algorithms, self-signed served
  certificates, obsolete negotiated TLS versions, and served-versus-on-disk
  mismatches.

  It emits the same `{id, message, severity}` finding shape `vitals_scan`
  produces, so the dashboard, JSON report, comparison, and notifications carry
  certificate findings with no special casing. Run it on its own with
  `--tags certs`.

  **No new dependency on managed hosts.** Parsing shells out to `openssl`,
  which is present on every supported distribution; the handshake uses the
  Python standard library. Nothing is installed, and a host without `openssl`
  reports `cert_scan_unavailable` rather than failing.

  Two defaults exist to keep the signal honest. The system CA trust store is
  scanned but only reported when a certificate is already **expired** --
  reporting normal expiry across hundreds of root certificates that are not
  yours would bury every real finding. And a file matching the certificate
  patterns but holding no certificate -- a `privkey.pem` in a Let's Encrypt
  directory -- is skipped rather than reported as broken.

  Certificate severity is computed rather than looked up, because it depends
  on the certificate: `cert_expiring` is `critical` inside
  `linux_vitals_cert_critical_days` and `warning` inside
  `linux_vitals_cert_warning_days`. See
  [docs/threat-model.md](docs/threat-model.md) for what enabling endpoint
  checks means for outbound connections and for `become`.


- **Severity-based finding classification and alert thresholds**
  ([#8](https://github.com/sameeralam3127/linux-vitals/issues/8)). Every
  finding is now an object with a stable `id`, a human `message`, and a
  `severity` of `info`, `warning`, or `critical`, instead of a bare string.
  Each host carries a rolled-up `severity` (the highest among its findings, or
  `none`) and `severity_counts`; the fleet summary carries
  `hosts_by_severity` and `findings_by_severity`.

  The `id` is the durable identity. It is what severity is keyed on and what
  an external consumer should join against -- `message` wording can now
  change without that being a breaking change. A finding that can occur more
  than once per host also carries `subject` -- the unit for the self-healing
  finding, the path or endpoint for certificate findings -- so nothing has to
  parse the message to find what it refers to, and `(id, subject)` is unique
  within a host.

  The dashboard shows a severity badge per finding (ordered most severe
  first), adds Critical/Warning/Info filter chips and Critical-hosts and
  Warning-hosts tiles. Slack gains a severity line and a "Needs attention
  first" list of the critical hosts. Both JSON outputs carry the new fields.

  Severity is retunable per finding, merged over the shipped map so that
  findings added in a later release keep a sensible default:

  ```yaml
  linux_vitals_finding_severity_overrides:
    apparmor_disabled: info
    reboot_required: critical
  ```

  `linux_vitals_fail_on_severity` decides what fails a host. It defaults to
  `info`, meaning any finding fails it -- **the behaviour of every previous
  release**. Raising it to `warning` or `critical` is what turns severity into
  triage: findings are still all reported, but only ones at or above the
  threshold count against the host. An unrecognised value falls back to
  failing on anything, so a typo in `group_vars` cannot silently pass a broken
  fleet.

### Changed

- **JSON report schema is now `2.0`** (from `1.2`). `findings`, `comparison.new_findings`,
  and `comparison.resolved_findings` changed from arrays of strings to arrays
  of `{id, message, severity}` objects. **A consumer that reads finding
  strings out of the JSON or webhook payload needs updating.** The host object
  gains `severity` and `severity_counts`; `summary` gains `hosts_by_severity`,
  `findings_by_severity`, and `fail_on_severity`; `comparison` gains
  `severity_before` and `severity_after`.

  Snapshots written by an earlier release hold plain strings. A postcheck
  against such a baseline translates each one to the id this release gives
  it, using the fixed set of messages 1.3.1 could emit, so a finding that
  persists through a maintenance window spanning the upgrade is reported as
  neither new nor resolved. A string that matches none of them is compared on
  its message ([#77](https://github.com/sameeralam3127/linux-vitals/issues/77)).

- A severity a finding already carries is now preserved by the classification
  step, rather than being overwritten from the severity map. Findings whose
  level depends on the data rather than on the finding type -- every
  certificate finding -- could not otherwise be classified at all. Precedence
  is: an explicit operator override, then a severity the producing role
  computed, then the shipped map, then `warning`.

- The baseline/postcheck comparison now diffs on finding identity --
  `(id, subject)` -- rather than on the whole finding. A finding whose wording
  or severity changed between the two runs is no longer reported as both new
  and resolved. `subject` is part of the identity because an id repeats
  within a host: two failed services are both `service_manual_followup`, and
  one that newly failed alongside one already failing must still be reported
  as new ([#77](https://github.com/sameeralam3127/linux-vitals/issues/77)).

### Fixed

- **`examples/group_vars/all.yml.example` recommended a path that does not
  work.** It suggested anchoring `linux_vitals_output_path` to `playbook_dir`
  and stated that `.env` is loaded from `{{ playbook_dir }}/.env`. Neither has
  been true for some time: every path that should live in the operator's
  project resolves from `inventory_dir`, and
  [docs/architecture.md](docs/architecture.md) has a section explaining that
  `playbook_dir` was abandoned precisely because it resolves *inside the
  installed collection* when invoked by FQCN. Anyone following the example
  would have put `.env` beside their playbook and silently got no
  notifications at all.

  `tests/test_examples.py` now guards this, along with: no example file
  references `playbook_dir`; every file under `examples/` is referenced by at
  least one doc; every variable the example documents actually exists in a
  role's defaults; and example inventory addresses stay inside the RFC 5737
  documentation range.

## [1.3.1] - 2026-09-12

### Fixed

- **`vitals_report` failed on ansible-core 2.16, the declared floor.** The five
  `.env` patterns in `config.yml` were Jinja string literals containing both a
  double and a single quote, to describe the optional quoting around a value.
  2.16's templating cannot lex that literal and failed the task with
  `unexpected char` before the regex was ever applied -- and because the task
  correctly carries `no_log: true`, the operator saw only `"censored"` and had
  no way to tell a parse error from a secret-handling failure
  ([#49](https://github.com/sameeralam3127/linux-vitals/issues/49)).

  The patterns now capture the rest of the line and clean it up with filters,
  keeping quote characters out of the regex. Verified identical on 2.16.3 and
  2.20.4 across quoted, single-quoted, unquoted, spaced, empty, absent and
  comment-bearing lines.

  This also fixes two silent pre-existing bugs: the old pattern anchored `$`
  immediately after the optional closing quote, so `URL=https://a/b # note` and
  `URL="https://a/b#frag"` matched nothing at all and the channel was skipped
  without a word. Both now resolve. A trailing comment is stripped only when
  whitespace precedes the `#`, so a fragment inside a URL survives.

- `tests/test_core216_compat.py` asserts statically that no Jinja string
  literal mixes both quote characters, since a runtime test passes on any core
  newer than 2.16. It verifies its own detection against the pre-fix pattern.
  Deliberately narrow: an escaped backslash alone is fine, and the two such
  literals in `vitals_heal` and `vitals_scan` were checked against a real
  2.16.3 rather than assumed broken.

## [1.3.0] - 2026-09-12

### Fixed

- **The scan could fail at `Build per-host report object` with
  `type AnsibleUnsafeText doesn't define __round__ method`.**
  `vitals_scan`'s `result.yml` rounded `linux_vitals_memory_used_mb` and
  `linux_vitals_memory_total_mb` directly. Both are produced by a `set_fact`
  template in `discovery.yml`, and on ansible-core 2.16 -- the floor declared
  in `meta/runtime.yml` -- a numeric template result is stored as a plain
  string. Jinja's `round` has no string handling, so the run died at the last
  task of the scan, after all thirty preceding tasks had succeeded, producing
  no dashboard, no JSON report and no notification. This was not intermittent
  and did not depend on fact caching: on 2.16 it failed every run, on every
  host ([#45](https://github.com/sameeralam3127/linux-vitals/issues/45)).

  Both are now coerced with `float` before rounding, which is a no-op on a
  value that is already numeric. These were the only two of the collection's
  nine `round(` call sites at risk; the other seven round a parenthesised
  expression whose operands already carry `float`.

- `tests/test_numeric_coercion.py` rejects `round()` applied to a bare variable
  in any task file or template. This is a static check on purpose: a runtime
  test passes on a core that coerces implicitly, so it could not have caught
  the original bug. The test verifies its own detection against the pre-fix
  expression so it cannot silently stop matching.

### Added

- **Role argument specs.** Each role now ships a `meta/argument_specs.yml`
  documenting every variable its `defaults/main.yml` defines, with a type, a
  default, and a description. `ansible-doc -t role
  sameeralam3127.linux_vitals.vitals_scan` (and the other two) now renders
  usable documentation, which matters most for operators who installed the
  collection from Galaxy and have no repository to read
  ([#40](https://github.com/sameeralam3127/linux-vitals/issues/40)).

  Ansible also validates the declared types at role entry, so a malformed
  override is now reported by name instead of failing deep inside a Jinja
  expression or silently coercing. No variable is marked `required`: every one
  has a working default and the roles stay runnable with no configuration at
  all. `linux_vitals_maintenance_id`, the one conditionally-required variable,
  is still asserted by `vitals_report`'s `snapshot.yml`, which can give a
  better message than an argspec can.

- `tests/test_argument_specs.py` asserts that each spec and its
  `defaults/main.yml` describe the same variables with the same defaults, that
  every option carries a type and a description, and that none is marked
  required -- so the two files cannot drift apart unnoticed.

### Changed

- **Collection dependencies are upper-bounded.** `requirements.yml` and
  `molecule/collections.yml` now bound the major version
  (`community.general >=9.0.0,<13.0.0`, `community.docker >=3.10.0,<6.0.0`)
  rather than only the lower bound, so a breaking upstream major cannot turn a
  green build red with nothing in the diff to explain it, and CI on an
  unchanged commit installs the same majors it did before. Patch and minor
  updates still flow ([#42](https://github.com/sameeralam3127/linux-vitals/issues/42)).

  `galaxy.yml`'s `dependencies:` is deliberately unchanged: that block
  constrains consumers of the published collection, where an over-tight bound
  causes real conflicts in someone else's environment.

### Fixed

- `test_galaxy_version_matches_changelog_latest_entry` compared `galaxy.yml`
  against the newest changelog heading of any kind, so the `[Unreleased]`
  section that `CONTRIBUTING.md` tells contributors to add always failed it.
  It now skips `[Unreleased]` and compares against the newest *released*
  heading, which is what the test's stated intent -- catching a version bump
  with no changelog entry, or the reverse -- actually requires.

### Documentation

- `docs/roadmap.md` groups every open issue into a twelve-month quarterly plan,
  ordered by dependency rather than by priority label alone.
- `CONTRIBUTING.md`'s "Adding or changing a variable" checklist gains the
  argument-spec step.

## [1.2.1] - 2026-08-21

### Security

- **A failed notification printed the credential it was sent with.** Neither
  webhook task in `vitals_report`'s `notify.yml` set `no_log`, and
  `ansible.builtin.uri` does not treat `url` or `headers` as secret. A Slack
  incoming-webhook URL *is* the bearer token for that channel, so any non-2xx
  response, DNS failure, timeout, or `-v` run published it -- along with any
  `Authorization` header configured through
  `linux_vitals_generic_webhook_headers` -- into CI logs, terminal scrollback,
  and any callback plugin or ARA database. Reproduced against the shipped code:
  a post to an unreachable endpoint printed the token verbatim
  ([#22](https://github.com/sameeralam3127/linux-vitals/issues/22)).

  All three sends now run with `no_log`, and each is followed by a task that
  reports the failure quoting only the channel and the HTTP status, so a broken
  notification is still diagnosable without disclosing the secret. The module's
  own `msg` is deliberately not echoed, because some failure modes embed the
  URL in it.

  The email send did not leak in testing -- `community.general.mail` masks
  `password` through its own argspec and does not echo its arguments on this
  path -- but it now carries the same treatment as defence in depth, covering
  the SMTP username and the message body.

### Changed

- `return_content: true` dropped from both webhook posts. Nothing consumed the
  response, and capturing it only widened what a careless `debug` could print.

### Added

- `tests/test_notification_redaction.py` drives the real `notify.yml` at a dead
  endpoint, once per channel and at `-vv`, and asserts the credential never
  appears in the output while the failure stays actionable. Verified to fail
  against the pre-fix code, so it cannot rot into a test that passes either way.

## [1.2.0] - 2026-08-16

Molecule scenarios that run the roles against a live systemd host of every
supported distribution ([#5](https://github.com/sameeralam3127/linux-vitals/issues/5)) --
and the three runtime bugs they immediately found, none of which syntax
checks, linting, or template tests could have caught.

### Added

- **Molecule scenarios for Ubuntu 24.04, Rocky Linux 9, Fedora 42, and
  openSUSE Leap 15**, each booting a container with systemd as PID 1 and
  running `vitals_scan` -> `vitals_heal` -> `vitals_report` end to end. The
  scenarios share one set of playbooks under `molecule/resources/` and differ
  only in image and per-distro expectations.
- **Self-healing is exercised for real**: each scenario plants two enabled
  systemd units, one that fails on first start and succeeds on restart and one
  that can never start, then asserts the first is reported `Fixed` (and is
  genuinely `active` on the host) while the second raises a "requires manual
  follow-up" finding.
- **Per-distro reboot detection is asserted against the source that
  distribution should use** -- `reboot-required-file` on Ubuntu,
  `needs-restarting` on Rocky, `dnf-needs-restarting` on Fedora,
  `zypper-needs-rebooting` on openSUSE -- so a regression that silently
  degrades to the kernel-comparison fallback fails the run.
- CI matrix job running all four scenarios on every push and pull request.
- **[docs/testing.md](docs/testing.md)**, covering both test layers, how to run
  and debug a scenario, the SUSE image fallback strategy, and what containers
  cannot prove.

### Fixed

- **Self-healing never restarted anything.** `vitals_heal` selected services
  with `state == 'failed'` *and* a `status` containing `enabled`, but
  `service_facts` describes a failed systemd unit as `state: stopped` with
  `status: failed` -- the unit-file state is replaced by `failed`, so no unit
  could ever match both conditions. Failed units are now identified by either
  field, and "is this enabled at boot" is answered per unit with
  `systemctl is-enabled` (read from stdout, since it exits 0 for `static` and
  `indirect` too).
- **Healing outcomes never reached the report.** `vitals_scan` builds
  `linux_vitals_result` before `vitals_heal` runs, so `services_healed`,
  `healing_results`, and the "requires manual follow-up" findings were always
  empty in the dashboard and JSON report even when healing had happened.
  `vitals_heal` now rebuilds the result after a healing pass.
- **The scan crashed on any host without a separate `/boot` mount.**
  `linux_vitals_boot_mount` chained two `| first` lookups through
  `| default(..., true)`; with neither `/boot` nor `/boot/efi` in
  `ansible_facts['mounts']` -- the common case for cloud images that keep
  `/boot` on the root filesystem, and for containers -- both sides resolved to
  Undefined and the play failed with "No first item, sequence was empty".
  Boot-space status now degrades to `Not Available` instead.
- **`selinux_status` was reported as an empty string on Debian hosts.**
  `getenforce` is absent there, so the command returned an empty `stdout`,
  which `| default('not-installed')` does not replace (it only substitutes for
  Undefined). The dashboard showed a blank SELinux field instead of
  `not-installed`.

## [1.1.0] - 2026-08-07

Distro-specific hardening of reboot-required, latest-kernel, and bootloader
default detection ([#2](https://github.com/sameeralam3127/linux-vitals/issues/2)).

### Added

- **Reboot detection now reports *how* it decided.** Every host carries
  `reboot_required_source`, `reboot_detection_supported`,
  `reboot_required_packages`, and a human-readable `reboot_reason` alongside
  `reboot_required`. These surface in the JSON report (`reboot.source`,
  `reboot.detection_supported`, `reboot.pending_packages`, `reboot.reason`),
  the generic webhook payload, the Slack host breakdown, and the dashboard's
  host detail.
- **Debian/Ubuntu pending packages.** The packages that requested the reboot
  are read from `/run/reboot-required.pkgs` and reported per host.
- **SUSE `zypper needs-rebooting`.** Used when available (exit `102` means a
  reboot is needed), falling back to the marker files for older zypper.
- **dnf5 hosts.** When the standalone `needs-restarting` binary is absent,
  `dnf needs-restarting --reboothint` is used before giving up.
- **BLS boot entries.** `saved_entry`/`GRUB_DEFAULT` values that name a Boot
  Loader Specification drop-in (RHEL 8+/Fedora, SUSE) now resolve by entry id
  and by entry title, not just by `grub.cfg` menuentry title.
- **systemd-boot.** `loader.conf`'s `default` -- including a glob such as
  `fedora-*`, resolved to the version-highest match -- is read from
  `loader/entries/`, so bootloader validation works on hosts with no GRUB.
- **[docs/kernel-reboot-detection.md](docs/kernel-reboot-detection.md)**,
  documenting the per-distro detection order and the known edge cases
  (live-patched kernels, transactional/immutable hosts, auto-discovered UKIs,
  `grub.cfg` submenus, containers, and more).
- Tests covering the derived reboot facts, each distro probe, and bootloader
  resolution (BLS id, `grub.cfg` index, systemd-boot glob, no bootloader),
  plus a POSIX-syntax check of every embedded discovery script.

### Fixed

- **An unusable distro check was read as "no reboot needed".** A missing
  `needs-restarting` (RHEL minimal images without `dnf-utils`) or a
  non-`0`/`1` exit produced `reboot_required: false` -- indistinguishable from
  a genuinely up-to-date host. Those hosts now fall back to the running-vs-latest
  kernel comparison and report `reboot_required_source: kernel-comparison`.
- **Stale `/lib/modules` directories could masquerade as the latest kernel.** A
  directory left behind by an interrupted removal (no `modules.dep`, no image in
  `/boot`) made a fully patched host report its kernel as outdated forever.
  Directories are now filtered to ones that still look like an installed kernel,
  with the unfiltered listing kept as a fallback.
- **Kernel-comparison fallback referenced a fact defined in the same
  `set_fact`.** The non-Debian/RedHat/SUSE branch of `linux_vitals_reboot_required`
  read `linux_vitals_latest_kernel_selected` from the task that was defining it
  (the same class of bug as 1.0.1/1.0.2). Reboot facts are now derived in their
  own task file after discovery facts are set.
- **`--tags kernel` skipped the bootloader finalize tasks.** The two
  `Finalize bootloader ...` tasks carried no tags, so the documented
  `--tags kernel,reporting` run left `linux_vitals_bootloader_default_matches_latest`
  undefined and failed while building the result. Both are now tagged
  `discovery`/`kernel`.
- **Bootloader kernel paths weren't normalised.** Entries pointing at a symlink
  (Debian's `/vmlinuz`), at a path relative to a separate `/boot` partition, or
  at a `.efi`/`kernel-`-prefixed image compared unequal to the installed kernel
  version and produced spurious "default boot entry does not select the latest
  installed kernel" findings.

### Changed

- JSON report schema is now `1.2` (additive: the new `reboot.*` fields).

## [1.0.2] - 2026-07-12

### Fixed

- **`.env`-based notification config never actually worked.** `linux_vitals_dotenv_slack_webhook_url` (and the four other `linux_vitals_dotenv_*` secrets: generic webhook URL, SMTP host/username/password) referenced `linux_vitals_dotenv_contents` from *within the same `set_fact` call* that defined it -- the same same-task self-reference bug as the 1.0.1 bootloader fix, except here it failed silently (Ansible's `regex_findall` on an Undefined value fell through the `| default('', true)` chain to an empty string) instead of erroring, so it went undetected through every prior test and release. Every channel that relied on `.env` as a fallback (rather than an explicit inventory/`group_vars` value) was silently skipped. Split `vitals_report/tasks/config.yml`'s first task into two sequential tasks. Verified by re-running against the live Multipass fleet: the Slack notification task changed from `skipping` to `ok` and the webhook received an actual HTTP POST.

## [1.0.1] - 2026-07-12

Fixes found by running `playbooks/baseline.yml` / `playbooks/postcheck.yml` against a real 10-node Ubuntu fleet (Multipass) for the first time -- none of these were reachable from the macOS-only testing available during initial development.

### Fixed

- **Service-name resolution was non-deterministic.** Every `<candidates> | intersect(<present services>) | first` lookup (time-sync, `sssd`, `systemd-journald`) used `intersect()`, whose result order is not guaranteed to follow either input list -- it could return a different match on every run against the identical host state, occasionally picking a present-but-inactive unit (e.g. `ntp.service`, stopped) over the actually-running one. Replaced with `<candidates> | select('in', <present services>) | list | first`, which deterministically preserves the candidate list's priority order.
- **`linux_vitals_time_sync_candidates` never included Debian/Ubuntu's actual service names.** It only listed `chronyd*` (RHEL's name) and `ntp*`, missing `chrony.service`/`chrony` (the real unit installed by Debian/Ubuntu's `chrony` package) and `systemd-timesyncd.service`/`systemd-timesyncd` (Ubuntu's out-of-the-box default). Every stock Ubuntu host was reporting a false "chronyd or ntp is not installed" finding despite `systemd-timesyncd` running the whole time. Both are now in the candidate list.
- **Systemd alias units report `state: active`, not `state: running`.** `chronyd.service` is often a symlink alias to `chrony.service` on Debian/Ubuntu; `ansible.builtin.service_facts` reports alias units with `state: active` rather than `running`. The `sssd`/`systemd-journald`/time-sync "is it up" checks, and the self-healing restart-success check, only accepted `running` and treated a perfectly healthy aliased service as down. Both now accept `state in ['running', 'active']`.
- **Same-task variable self-reference in bootloader validation.** `linux_vitals_bootloader_validation_message` referenced `linux_vitals_bootloader_default_matches_latest` from within the *same* `set_fact` call that defined it -- Ansible templates every key in a `set_fact` dict against the variable context that existed *before* the task ran, so this was always undefined at evaluation time. It only surfaced as a hard failure once bootloader detection actually reached `status: resolved` (i.e. on a real host with working `grubby`/`grub2-editenv`, never on the macOS dev machine). Split into two sequential tasks.

## [1.0.0] - 2026-07-12

Published to [Ansible Galaxy](https://galaxy.ansible.com/ui/repo/published/sameeralam3127/linux_vitals/).

### Added

- Initial release of LinuxVitals as an Ansible collection (`sameeralam3127.linux_vitals`), rebranded from the `smart_os_health_check` role-based project.
- Three composable roles: `vitals_scan` (read-only discovery and findings), `vitals_heal` (opt-in one-shot self-healing, disabled by default), and `vitals_report` (HTML/JSON dashboard, archive retention, Slack/email/generic-webhook notifications).
- `playbooks/healthcheck.yml`, runnable locally or via FQCN once installed (`sameeralam3127.linux_vitals.healthcheck`).
- Example inventory and `group_vars` under `examples/`.
- Baseline/postcheck maintenance workflow: `playbooks/baseline.yml` and `playbooks/postcheck.yml` snapshot each host's result under a shared `linux_vitals_maintenance_id` and automatically compute a before/after comparison (status change, RAM delta, kernel change, reboot-required change, new/resolved findings) for the postcheck run.
- Redesigned, self-contained HTML dashboard: executive KPI row with a health-score ring (pass-rate band: Excellent/Good/Fair/Poor), a searchable and sortable host table with expandable per-host detail rows, status/comparison filter chips, light/dark themes (OS-aware plus a manual toggle), a print/export stylesheet, and a per-host serial number field as a first piece of asset-level drilldown data.
- JSON report (schema 1.1) now includes maintenance phase/id, health-score and comparison rollups, and each host's `asset_serial` and `comparison` object.
- Full documentation suite under `docs/` (installation, quickstart, configuration reference, variable reference, report guide, examples, troubleshooting, architecture) plus `CONTRIBUTING.md`.
- `examples/playbooks/custom-thresholds.yml`, a working example of overriding thresholds and enabling self-healing for a single run.
- Per-role `README.md` for `vitals_scan`, `vitals_heal`, and `vitals_report` (required by Ansible Galaxy's import validation -- the first publish attempt failed with "No role readme found").

### Packaging

- Excluded `tests/`, `pytest.ini`, and `requirements.yml` from the published tarball via `galaxy.yml`'s `build_ignore` -- they're dev/CI-only; `galaxy.yml`'s own `dependencies:` block is what Galaxy uses to resolve `community.general` for installed-collection consumers.
- Verified end-to-end: built the tarball with `ansible-galaxy collection build`, installed it into an isolated collections path, and confirmed all three playbooks resolve and execute via FQCN (`sameeralam3127.linux_vitals.healthcheck` / `.baseline` / `.postcheck`) from that installed artifact, independent of the dev symlink.

### Changed

- All `smart_os_health_check_*` variables, facts, templates, and default report filenames renamed to the `linux_vitals_*` / `linux_vitals_report.*` convention.
- Report output path and the `.env` secrets loader now resolve relative to `inventory_dir` instead of `playbook_dir`, so both local development and installed-collection usage read/write files in the operator's own project rather than inside the installed package.

### Fixed

- Removed a byte-identical duplicate bootloader-detection task that ran the grub probe twice per host.
- Replaced a gawk-only bootloader parser with a portable POSIX `sh` implementation (bash/dash/system `sh` verified) and added numeric `GRUB_DEFAULT` index resolution.
- Stopped counting `lastb`'s trailing `btmp begins ...` footer line as a failed login attempt.
- Fixed a Jinja filter-precedence bug where `* 100 | round(1)` rounded the literal `100` instead of the computed percentage.
- HTML-escaped journal/`lastb`-derived free text in the dashboard template.
- Added `no_log: true` to the tasks that load webhook/SMTP secrets from `.env`.

### Security

- Removed real lab IP addresses previously committed in `inventory/hosts.ini` and `inventory/multipass-10.ini`; replaced with RFC 5737 documentation-range examples under `examples/inventory/`.
