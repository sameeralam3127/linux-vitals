# Threat model

LinuxVitals reads privileged state from every host in a fleet, can restart
services on those hosts, writes a file containing the whole fleet's posture,
and posts a summary of it to a third party. Each of those is worth being
explicit about.

This document describes what the collection does, what it trusts, and where
the sharp edges are. It is the design-level companion to
[SECURITY.md](../.github/SECURITY.md), which covers how to *report* a problem. Claims
here are deliberately checkable against the code; file paths are given so you
can.

## Trust boundaries

```mermaid
flowchart TB
    subgraph CN["Control node -- trusted"]
        ENV[".env<br/>webhook URLs, SMTP credentials"]
        PLAY["ansible-playbook"]
        OUT["reports/<br/>HTML + JSON + snapshots"]
    end
    subgraph MH["Managed hosts -- semi-trusted (data source)"]
        H1["journal, service state,<br/>kernel, mounts, lastb"]
    end
    subgraph EXT["External -- untrusted"]
        SLACK["Slack / generic webhook"]
        SMTP["SMTP relay"]
    end

    ENV -->|"read, no_log"| PLAY
    PLAY -->|"SSH, read-only probes"| H1
    H1 -->|"command output, facts"| PLAY
    PLAY -->|"optional: one systemctl restart"| H1
    PLAY --> OUT
    PLAY -->|"summary only"| SLACK
    PLAY -->|"summary only"| SMTP
```

The three boundaries that matter:

1. **Managed host → control node.** Everything a host returns is data the host
   controls. Some of it (journal lines, `lastb` output, hostnames) reaches the
   report verbatim.
2. **Control node → managed host.** Credentials never cross this boundary.
   Reports are rendered on the control node; managed hosts receive probe
   commands and, when self-healing is on, one `systemctl restart`.
3. **Control node → external.** Notification bodies leave your network. They
   carry a fleet summary, and -- depending on configuration -- hostnames. A
   page to PagerDuty or Opsgenie carries more than that: see
   [What leaves your network](#what-leaves-your-network).

## What we assume

- **The control node is trusted.** It holds `.env`, the SSH keys, and the
  reports. An attacker with control-node access has already won; nothing here
  defends against that.
- **Root on a managed host is trusted.** A host that is already fully
  compromised can lie to every probe. LinuxVitals reports what a host says
  about itself.
- **A *non-root* user on a managed host is not trusted.** This is the boundary
  that carries real weight: a low-privileged local user who can write to the
  journal, create a file under `/boot`, or provoke a failed login should not
  be able to turn that into code execution anywhere.

## `become` -- what actually needs it

**The collection never sets `become` itself.** There is no `become:` in any
role or shipped playbook; escalation is entirely the operator's decision, made
in inventory. That is deliberate: it means you choose the blast radius, and
`ansible-playbook --list-tasks` tells you the truth about what will run.

What degrades without escalation, rather than failing:

| Probe | Without `become` |
| --- | --- |
| `journalctl` | Explicit system-journal read; denied access reports `unknown`, not a clean zero |
| `lastb` | Fails; reported as unavailable, **not** as zero failed logins (see [#39](https://github.com/sameeralam3127/linux-vitals/issues/39)) |
| `needs-restarting`, `zypper needs-rebooting` | Usually fails; falls back to kernel comparison, and the tool's error stays in the `reboot_reason` ([#150](https://github.com/sameeralam3127/linux-vitals/issues/150)) |
| `getenforce`, `aa-status` | Usually readable unprivileged; a missing `getenforce` on a RedHat-family host reports `unknown` (#150) |
| Bootloader default entry | `grubby`/`grub2-editenv` typically needs root; a config present but unreadable reports `bootloader_mismatch` `unknown` with the tools' stderr, not a silent pass (#150) |
| `service_facts` | Unit list is readable; some states are not |
| `sshd -T` (#36) | Needs root to read host key material; reported `unknown`/unsupported, not guessed at (see [#36](https://github.com/sameeralam3127/linux-vitals/issues/36)) |
| `apt-get -s`, `dnf -C`, `dnf5 --cacheonly`, `yum -C`, `zypper --no-refresh` (#82) | Not needed: `apt-get -s` with `Debug::NoLocking` takes no lock, and the cache-only `dnf`/`yum` calls read the system cache read-only. None refreshes metadata or changes a package |

**Recommendation:** grant `become` narrowly. The scan needs to *read*
privileged state, not to write anything. A sudoers rule limited to the probe
commands is enough for everything except self-healing, and is meaningfully
safer than blanket `NOPASSWD: ALL`:

```sudoers
automation ALL=(root) NOPASSWD: /usr/bin/journalctl, /usr/bin/lastb, \
    /usr/bin/needs-restarting, /usr/sbin/getenforce, /usr/sbin/aa-status, \
    /usr/sbin/grubby, /usr/bin/who, /usr/sbin/sshd
```

Add `/usr/bin/systemctl restart *` only on hosts where you intend to enable
self-healing -- and note that `systemctl` in sudoers is close to a root grant,
since it can start any unit. If that matters to you, keep self-healing off and
treat LinuxVitals as read-only.

## Command injection

**No task uses the `shell` module.** All 20 command tasks in `vitals_scan` use
`ansible.builtin.command` with `argv:` lists, so arguments are passed to
`execve` without a shell parsing them.

Fifteen probes do run `sh -c` (13 inline plus 2 loaded from `files/` via
`lookup('ansible.builtin.file', ...)`) -- kernel enumeration,
bootloader inspection, kernel installation state, the three per-family reboot
checks, login records, rescue-image discovery, pressure/PSI/swap sampling,
firewall detection, SSH hardening, kernel taint, deleted shared libraries, time
sync, and package updates -- and the kernel-install-failure evidence scan runs
`bash -c`, for `pipefail`, to filter the journal with
`grep` on the host. **None of those scripts interpolate a Jinja
variable.** They are static text. The templated values near a command --
`linux_vitals_log_window`, `linux_vitals_audit_log_window`,
`linux_vitals_log_priority` and `linux_vitals_log_max_lines` -- are each a
separate `argv` element: passed straight to `journalctl`, or handed to the
`bash` script as a positional parameter that it only ever expands quoted
(`"$1"`), so none of them is parsed as shell code.

That is the property to preserve, and the one most likely to be broken by a
well-meaning change. **If you add a probe, put host data in its own `argv`
element. Never build a command string.** A `sh -c` script with a `{{ }}` in it
is a command-injection bug, because the values available at that point --
hostnames, mount paths, kernel strings, unit names -- are all attacker-
influenceable on a compromised host.

## Paths built from names you supply

The snapshot layer is the only part of the collection that turns a supplied
name into a filesystem path:
`<linux_vitals_snapshot_dir>/<maintenance id>/<phase>/<inventory_hostname>.json`,
with the shard manifest at `.../.shards/<shard id>.json`. Every component of
that path other than the phase is checked in
[roles/vitals_report/tasks/snapshot.yml](../roles/vitals_report/tasks/snapshot.yml)
before anything is written:

| Component | Checked |
| --- | --- |
| `linux_vitals_maintenance_id` | No `/` or `\`, no leading `.`, no control characters; trimmed ([#153](https://github.com/sameeralam3127/linux-vitals/issues/153)) |
| `linux_vitals_snapshot_shard` | Empty, or letters, digits, `.`, `_`, `-` starting with a letter or digit |
| `inventory_hostname` | No `/` or `\`, no leading `.`, no control characters ([#176](https://github.com/sameeralam3127/linux-vitals/issues/176)) |

The maintenance id is the one of the three that typically arrives on a command
line, which is why it was validated first. A hostname is weaker as an attack
path: it comes from your own inventory, and anyone who can edit that inventory
can already run arbitrary plays from the control node. It is checked anyway for
two reasons. A dynamic inventory can produce a name nobody typed -- a cloud tag
or a container name with a `/` in it -- and the consequence is a snapshot
written above the phase directory where `compare.yml` then looks for a baseline
that is not there, which reads as "this host has no baseline" rather than as an
error. And the trust boundary that carries weight here is a *non-root user on a
managed host*: nothing a host returns should be able to steer a control-node
write, and keeping the whole path under one rule is what makes that checkable.

**Each name is refused, not rewritten.** Sanitising would map two distinct
hostnames onto one filename -- `web/01` and `web_01` both becoming
`web_01.json` -- and one host's snapshot would silently overwrite another's,
which is a worse outcome than a run that stops and says the name is unusable.
The filename is also the host's identity when the postcheck reads the baseline
back, so it has to stay equal to the inventory name.

The hostname check fails only the host it names, in the same way the shard
conflict does, so one badly named host does not cost the rest of the fleet its
snapshots. That host then has no result in the report at all, and the run exits
non-zero (see
[#147](https://github.com/sameeralam3127/linux-vitals/issues/147) for the wider
question of how a host that could not be snapshotted should be reported).

`linux_vitals_snapshot_dir` itself is not validated: it is a path you choose,
not a name interpolated into one, and pointing it somewhere is the whole point
of the variable.

## Self-healing: what it can and cannot modify

`vitals_heal` is the only component that writes to a managed host. Its
contract, from [roles/vitals_heal/tasks/main.yml](../roles/vitals_heal/tasks/main.yml):

**It can:** issue exactly one `service: state=restarted` per unit that is both
(a) reported by `service_facts` as `failed`, and (b) answers `enabled` to
`systemctl is-enabled`. Afterwards it only reads: `systemctl show` on each
unit it tried to restart, polled until the unit settles and, for a unit that
came up, once more after the stability window, with the unit name as its own
`argv` element.

**It cannot:**

- run at all unless `linux_vitals_heal_enabled: true` -- the default is `false`
- start a unit that is stopped but not failed
- start a `disabled`, `static`, `indirect`, or `masked` unit -- the check reads
  `is-enabled` **stdout**, not its exit code, because `is-enabled` answers
  those with rc 0
- retry: one restart per unit, per run
- stop, mask, disable, reconfigure, or install anything
- touch files, packages, users, or the network
- reboot a host -- reboot-required is reported, never acted on

**The residual risk is the enable bit.** By default, self-healing restarts
whatever is enabled and failed. A local user who can get a unit into a failed
state, on a host where they can also influence what that unit executes, gets a
root-context restart of it at your next run. That is a compromised host either
way, but it is the mechanism by which LinuxVitals could become part of a chain.
Three consequences worth deciding deliberately:

- **Enable self-healing per group, not globally.** It is a per-host decision
  about how much you trust that host's unit files.
- **Name what may be restarted.** `linux_vitals_heal_include_services` and
  `linux_vitals_heal_exclude_services`
  ([#148](https://github.com/sameeralam3127/linux-vitals/issues/148)) bound the
  set by unit name, and the exclude list wins. The default is still every
  failed, enabled unit, so this is a decision you have to make rather than one
  the collection makes for you -- but on a host whose unit files you do not
  fully trust, an allowlist is the narrower grant and is now available without
  giving up the rest of the role.
- **Bound when and how much it may act.** `linux_vitals_heal_max_restarts`
  caps restarts per host per run, and
  `linux_vitals_heal_window_start`/`_end` restrict them to a time of day on
  the managed host's clock. Both stand the whole host down rather than letting
  part of a run through, and a window that cannot be evaluated -- an unreadable
  clock -- stands the host down too, so a guardrail that fails does not fail
  open.

None of this changes what `become` grants, and a skipped unit is still
reported: `self_healing.skipped_by_policy` names it and says which guardrail
ruled it out, so a narrowed policy does not hide a failing host.

A remediation claim is stronger than a detection claim, so `Fixed` is only
reported once a restart has held: the unit came up and was still active, on
the same run, after `linux_vitals_heal_stability_seconds`
([#24](https://github.com/sameeralam3127/linux-vitals/issues/24)). When that
check cannot complete, the attempt is reported as `unknown`, not `Fixed`. The
limit is the window itself: a unit that fails after it is still reported
`Fixed`.

## `vitals_certs`: the only role that opens a connection

`vitals_certs` is opt-in (`linux_vitals_certs_enabled: false` by default) and
is worth its own note, because it does two things no other part of the
collection does.

**It makes outbound network connections.** With
`linux_vitals_cert_endpoints` set, each managed host opens a TLS connection to
each configured endpoint. Consequences to accept deliberately:

- **Connections originate on the managed host, not the control node.** A
  host:port you configure is reached from every host in the play, so a fleet of
  200 hosts checking one endpoint makes 200 connections to it. Point endpoints
  at `localhost` to check what that host itself serves, which is the intended
  use; anything else is a fan-out you are choosing.
- **The endpoint list is not a scanner and must not become one.** It is an
  explicit list, empty by default. Enabling the role connects to nothing until
  you name a target.
- **Certificate verification is deliberately disabled** during the handshake.
  The job is to report what is being served, including a certificate that is
  expired, self-signed, or for the wrong name -- verifying would turn exactly
  the cases worth reporting into a handshake failure with no detail. Nothing
  is sent over the connection and no data is exchanged beyond the handshake:
  the socket is closed as soon as the peer certificate is read. **This is a
  reporting tool, not a trust decision.** Never use its output as evidence
  that a certificate chain validates.
- **The handshake will not go below TLS 1.2.** That floor is set explicitly in
  `plugins/modules/linux_vitals_cert_facts.py` rather than inherited from the
  interpreter: Python 3.10 built against OpenSSL 1.1.1 or newer already floors
  it there, but that is a property of how Python was built, and an older build
  floors it at TLS 1.0 instead -- on such a control node the probe would
  negotiate TLS 1.0 outbound. Pinning it makes the floor identical everywhere.
  Verification being off (above) is the only latitude this handshake has; the
  protocol version is not negotiable downward.

  The floor also bounds what the role can *detect*: an endpoint that cannot do
  TLS 1.2 fails the handshake and is reported as an endpoint error, so
  `cert_weak_tls_version` is how you raise the bar above TLS 1.2, not how you
  find a server still serving TLS 1.0
  ([#180](https://github.com/sameeralam3127/linux-vitals/issues/180)).

**It reads directories that hold private keys.** The default
`linux_vitals_cert_fs_paths` include `/etc/letsencrypt/live` and
`/etc/nginx/ssl`, which contain private keys alongside certificates, and
reading them needs `become` on most hosts. Two properties bound this:

- **Only the first PEM `CERTIFICATE` block of a file is read.** A file holding
  no certificate -- a `privkey.pem` -- is skipped entirely, and its contents
  never enter a variable, a fact, or a report.
- **No private key material is ever parsed, stored, or reported.** The fields
  that reach the report are subject, issuer, validity dates, signature
  algorithm, and a SHA-256 fingerprint of the *certificate*. Certificates are
  public by design; the fingerprint is not a secret.

Still, granting `become` so the role can read a key directory is a real
escalation of what the automation account can reach. If that is not acceptable,
set `linux_vitals_cert_fs_paths` to the public certificate paths only, or run
the role against endpoints alone.

**What lands in the report.** Certificate findings name the **path** of each
certificate and the **host:port** of each endpoint, so a report now also
describes where TLS terminates in your estate and which certificates are
closest to expiry. That is useful to an attacker for the same reason it is
useful to you. It is covered by the same handling as the rest of the report --
see below.

## Credentials

Six secrets exist: a Slack webhook URL, a generic webhook URL, any headers
configured for it, SMTP username/password, a PagerDuty routing key, and an
Opsgenie API key.

**A routing key or API key is a bearer token too.** Anyone holding it can open
alerts on that service, which is to say wake your on-call. They are handled
exactly like the webhook URLs.

**An incoming webhook URL is a bearer token.** Anyone holding it can post to
that channel. It is a credential, not an address, and is treated as one
throughout.

How they are handled:

- Loaded from `.env` next to your inventory, or from inventory/`group_vars`/
  extra vars. Explicit variables win; `.env` is the fallback; an unset channel
  is skipped.
- Every task that reads or resolves them is `no_log: true` --
  [config.yml](../roles/vitals_report/tasks/config.yml) has it on all three
  tasks, and every send task in
  [notify.yml](../roles/vitals_report/tasks/notify.yml) and
  [paging.yml](../roles/vitals_report/tasks/paging.yml) has it too. The paging
  events are rendered without the key, and it is added to the request only
  inside the `no_log` send, so the rendered events -- which an error message
  names -- never contain it.
- `no_log` on the *sends* is the load-bearing one. Ansible prints a failing
  task's arguments; without it, one failed POST would publish the webhook URL
  to CI logs, terminal scrollback, and every callback plugin.
- Failures are therefore reported by a separate task that quotes only the
  channel and the HTTP status. The module's own `msg` is never echoed, because
  for some failure modes it embeds the URL. A service's *response* is not
  echoed either: the endpoint URLs are operator-set, and one that echoed the
  request back would put the key in the log.
- Credentials never reach a managed host, a report file, or a notification
  body.

**What this does not cover.** `.env` is plain text on the control node, at
whatever mode you created it with -- `chmod 600` it. Any code you run in that
directory can read it, and that includes a pull request's tests. Keep the
inventory and `.env` outside any clone you test changes in. `.env` and `.envrc` are
gitignored, but a `.env` you place beside an inventory in *another* repo is
that repo's problem. If you need secrets at rest encrypted, use
`ansible-vault` and set the variables directly rather than through `.env`; the
precedence rules already prefer them.

## What ends up in a report

This is the most under-appreciated risk in the project, because the output
looks like a dashboard rather than like data.

A generated report contains, for every host:

- **Identity and inventory:** hostname, IP address, hardware serial
  (`asset_serial`), virtualization type, uptime, last reboot
- **Patch posture:** running kernel, latest installed kernel, bootloader
  default, whether a reboot is pending and which packages want it
- **Security posture:** SELinux mode, AppArmor status, failed-login count, and
  **the last failed login line** -- which carries a username and a source IP
- **Raw journal excerpts:** `log_excerpt` and `kernel_install_failure_excerpt`
  are journal lines copied verbatim. Journals contain whatever applications
  log to them, which in practice means tokens, connection strings, email
  addresses, and internal hostnames

Taken together that is **a fleet inventory cross-referenced with an unpatched-
kernel list** -- a target map. Treat a LinuxVitals report as sensitive at the
level of the hosts it describes.

Concretely:

- **Reports are world-readable by default.** `render.yml` and `snapshot.yml`
  create files with `linux_vitals_report_file_mode` (`0644`) and directories
  with `linux_vitals_report_dir_mode` (`0755`). On a shared control node other
  local users may be able to read them. Set both to `"0600"` and `"0700"`
  respectively to restrict access to the automation user, and keep the output
  in a suitably protected location:
  ```yaml
  linux_vitals_output_path: "/var/lib/linux-vitals/report.html"
  linux_vitals_report_file_mode: "0600"
  linux_vitals_report_dir_mode: "0700"
  ```
- **Do not commit reports.** `reports` is gitignored here; the same directory
  beside an inventory in another repo is not automatically.
- **Archive retention keeps history.** With
  `linux_vitals_report_retention_count: 10` you are holding ten fleet
  snapshots. Include them in whatever retention and disposal policy covers the
  hosts themselves.
- **Snapshots persist longer than reports.** Baseline/postcheck snapshots under
  `linux_vitals_snapshot_dir` are not pruned by the archive retention count.
  Delete maintenance-id directories when the window closes.

### The dashboard as an artifact

The HTML dashboard renders host-controlled strings, so it is an XSS target by
construction. Two properties keep it safe, both worth preserving:

- **No host data reaches JavaScript.** The template's `<script>` block contains
  no Jinja expression at all -- it is static code that reads the DOM. Host
  values exist only as escaped text nodes and attributes.
- **The report is self-contained.** No CDN links, no external requests, no
  remote fonts. Opening a report cannot phone home, and cannot leak the fleet
  posture to a third party by loading a resource.

A change that interpolates a host value into that `<script>` block -- or that
adds an external asset -- breaks a stated security property and should be
treated as a vulnerability, not a feature.

## What leaves your network

Notification bodies, and, only when object storage is switched on, the
reports and snapshots (below). Notification bodies contain the run summary -- counts, health
score, overall status -- and, when
`linux_vitals_slack_include_host_breakdown` is `true` (the default), a
per-host breakdown including hostnames and statuses.

If your hostnames are themselves sensitive, set it to `false`.

**The email attaches the HTML dashboard by default**
(`linux_vitals_email_attach_report: true`). That is every host's detail --
addresses, kernels, findings and their messages, failed logins, log excerpts
-- copied into every recipient's mailbox, where it is kept, forwarded and
indexed under the mail system's rules, not yours. Set
`linux_vitals_email_attach_report: false` if that detail must not sit in
mailboxes. `linux_vitals_slack_include_host_breakdown: false` also stops the
attachment, as well as the email's host table. The email body itself names
each host that needs attention with its findings and address, whatever either
setting says. No other notification channel attaches the report.

The email subject is generated from the run's result, or taken from
`linux_vitals_email_subject`. Either way control characters are replaced with
spaces before it reaches the mail header, so a maintenance id or an override
cannot start a new header.

**Paging is the exception to "only the run summary".** A PagerDuty event or
Opsgenie alert is per host, and carries the inventory name, hostname, IP
address, OS and phase, each finding's message, and for a check that could not
run, the reason it could not -- which can quote a probe's own error output. That
goes to a third party, and unlike the Slack breakdown it has no switch to
reduce it. Leave paging off if that detail must not leave your network.

**Object storage sends the whole evidence set to a bucket**, when
`linux_vitals_storage_enabled` is `true`. That means every host snapshot and
the HTML and JSON reports, with everything listed under
[what ends up in a report](#what-ends-up-in-a-report). Whoever can read the
bucket can read the fleet's detail, and whoever can write to it can change
the baseline a later postcheck compares against. Treat it like the report
directory: a private bucket, read and write limited to the automation's role,
and versioning if you need tamper evidence. Credentials come only from the
AWS chain; the collection has no variable for a key, so none can end up in
a vars file or a log. A fetch only ever reads keys the collection builds
itself, from validated shard ids and the hosts in the play, and writes them
to the paths [above](#paths-built-from-names-you-supply). A key someone else
placed in the bucket therefore cannot steer a control-node write.

For the generic webhook, `linux_vitals_generic_webhook_headers` is the
documented place for an `Authorization` header; it is covered by the same
`no_log` as the URL. Prefer a webhook endpoint you control over a third-party
relay, since the payload describes your fleet.

## SSH

Transport security is Ansible's and OpenSSH's, not this collection's -- but
the account you point it at is your decision, and it is the widest-reaching
one:

- **One key, one purpose.** A dedicated automation key, not an operator's
  personal key.
- **Constrain it.** `from=`, `restrict`, and a `command=` forced command where
  your environment supports it.
- **Prefer a bastion over a flat mesh.** The control node needs to reach every
  host in the fleet; that reachability is the real attack surface, and it
  outlives any single run.
- **Know what the shipped host-key policy actually is.** `ansible.cfg` sets
  `host_key_checking = True`, but its `ssh_args` also set
  `StrictHostKeyChecking=accept-new`. That is trust-on-first-use: a host not
  yet in `known_hosts` is accepted and pinned, and only a *changed* key is
  refused. It is a convenience for onboarding a fleet, and it means the first
  connection to any host is unauthenticated. If you provision `known_hosts`
  out of band -- and for a fleet whose posture you are about to read, you
  should -- override it to `StrictHostKeyChecking=yes`. That config is for
  developing this collection; your project's `ansible.cfg` is the one that
  governs your runs.

## Out of scope

Stated here to match [SECURITY.md](../.github/SECURITY.md):

- A compromised control node, or an already-root attacker on a managed host.
- Wrong or noisy findings. Those are ordinary bugs; open a normal issue.
- Vulnerabilities in Ansible Core, `community.general`, or distribution
  tooling -- report those upstream.
- The harnesses under [molecule/](../molecule/) and [demo/](../demo/), which
  run privileged containers on purpose and ship in neither the published
  collection nor any production path.

## If you find something

Do not open a public issue. Use
[private vulnerability reporting](https://github.com/sameeralam3127/linux-vitals/security/advisories/new),
or the email address in [SECURITY.md](../.github/SECURITY.md). Response targets are
documented there.

## Unreadable system journals

`log_errors` is `unknown` with a reason when journal access is denied,
`journalctl` fails, or the host does not use systemd. An empty successful
system-journal read is clean. Without `become` or journal group access, expect
`log_errors` to be `unknown` rather than zero errors (and
`kernel.install_failure_excerpt` to be empty; `kernel_install_failures` checks
on-disk kernel artefacts instead). Inspect the reason before changing journal
permissions or the requested time window. See
[the finding contract](report-guide.md#status-when-a-check-could-not-run).
