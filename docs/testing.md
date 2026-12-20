# Testing

LinuxVitals has two layers of automated tests:

| Layer | Command | What it proves |
| --- | --- | --- |
| Unit / template | `pytest -q` | Report templates render, reboot/kernel detection logic derives the right facts, the embedded discovery shell scripts are POSIX-clean, fixture host state produces the findings recorded in `tests/golden/`, and notifications are resolved and delivered to listeners on 127.0.0.1. No hosts involved. |
| Molecule scenarios | `molecule test -s <scenario>` | The roles actually run end to end against a live systemd host of each supported distribution. |

Plus `ansible-lint roles/ playbooks/ molecule/ demo/` and
`ansible-playbook playbooks/healthcheck.yml --syntax-check`.

## When tests run

| When | Workflow | What runs | Blocks |
| --- | --- | --- | --- |
| Every push to a pull request, forks included | `ci.yml` | Syntax check, ansible-lint and pytest, on the latest ansible-core and on 2.16 | Merging: `validate` is the required check |
| A maintainer adds the `run-molecule` label to a pull request | `molecule-on-label.yml`, which calls `molecule.yml` | Every Molecule scenario against that pull request | Nothing; the maintainer reads the result |
| Saturday 03:17 UTC, on `main` | `weekly.yml` | All of `ci.yml` and `molecule.yml` | Nothing; a failure opens an issue |
| A `v*` tag | `release.yml` | Every Molecule scenario, then the fast checks, against the tagged commit | Publishing to Galaxy, then the GitHub Release |
| Before each release, by the maintainer | none (local) | The roles against real VMs ([#156](https://github.com/sameeralam3127/linux-vitals/issues/156)) | The release |

A push to a branch with no pull request runs nothing, and merging does not
re-run what the pull request already ran. Each push to a pull request
cancels the run it replaces. `ci.yml`, `molecule.yml` and `weekly.yml` can
also be started by hand from the Actions tab, or with
`gh workflow run <file> --ref <branch>` for a branch in this repository.

**Why Molecule is not on every pull request.** It made every pull request wait
an extra 4 minutes. In 100 CI runs its failures were container artefacts,
one stale assertion in `verify.yml` and one HTTP 504. None of them was the only
sign of a bug in the pull request. pytest and the 2.16 leg are what caught bugs
before merge, so they stay blocking. ansible-lint still lints `molecule/` on each pull
request, and `tests/test_release_contract.py` makes sure a release waits for
the Molecule matrix, and that only the job creating the GitHub Release can
write to the repository.

**Pull requests from forks** run `ci.yml` under the `pull_request` event, with a
read-only token and no secrets. A first-time contributor's run waits for a
maintainer to approve it. Molecule, by label or by hand, runs the same way.
Nothing in this repository uses `pull_request_target`. An advisory
`flag sensitive paths` job lists changed files that run code outside the
tests: config, plugins, dependency lists, editor and agent settings. To run
a pull request on your own machine, use `.github/scripts/pr-sandbox.sh`. See
[Running a pull request locally](https://github.com/sameeralam3127/linux-vitals/blob/main/.github/CONTRIBUTING.md#running-a-pull-request-locally-maintainers).

**`validate` is a gate.** It needs both lint-and-test legs and fails unless
both succeeded. A job whose dependency failed would otherwise be skipped, and
branch protection treats a skipped check as passed.
`tests/test_ci_floor.py` pins these rules.

## Distribution coverage

The Molecule scenarios exercise these container images in CI:

| Scenario | Distribution in the image | Image |
| --- | --- | --- |
| ubuntu | Ubuntu 24.04 | `geerlingguy/docker-ubuntu2404-ansible:latest` |
| debian | Debian 12 | `geerlingguy/docker-debian12-ansible:latest` |
| rocky | Rocky Linux 9 | `geerlingguy/docker-rockylinux9-ansible:latest` |
| fedora | Fedora 44 | `geerlingguy/docker-fedora44-ansible:latest` |
| amazonlinux | Amazon Linux 2023 | `geerlingguy/docker-amazonlinux2023-ansible:latest` |
| opensuse | openSUSE Leap 16.0 | `dokken/opensuse-leap-16.0:latest` |

The image tags are mutable. Other distribution versions, including
Ubuntu 22.04, Debian 11, RHEL/AlmaLinux 8, openSUSE Leap 15 and SLES 15, have
no coverage in this matrix. Fedora 42 and Leap 15.6 were replaced in November
2026, after both reached end of life.

The oldest supported ansible-core (2.16) runs the **rocky** scenario only.
The other scenarios use the current development toolchain.

Containers share the runner's kernel. These runs cannot validate a real
kernel upgrade, bootloader state or a host's actual `/boot` filesystem.
Real-VM coverage is tracked in [#156](https://github.com/sameeralam3127/linux-vitals/issues/156).

When changing a Molecule image or the CI scenario matrix, update this table
in the same pull request. Before each release, compare it with
`molecule/*/molecule.yml` and `.github/workflows/molecule.yml`.

## Golden-file tests

`tests/test_golden_findings.py` is the regression net for what the scan
concludes about a host ([#98](https://github.com/sameeralam3127/linux-vitals/issues/98)).
Each file in `tests/fixtures/state/` is one host's collected state, in the
shape [state-schema.md](state-schema.md) specifies. The test runs every
fixture through the real `vitals_scan` tasks -- `discovery.yml` and the files
it imports, `reboot_facts.yml`, `services.yml`, `result.yml` and
`severity.yml`, unmodified -- and compares the per-host result object with
`tests/golden/<fixture>.json`.
All fixtures run as hosts of one `ansible-playbook` invocation, so the suite
takes seconds.

Only collection is replaced. `setup` and `service_facts` become one `set_fact`
of `ansible_facts`, and each `command` probe becomes a `set_fact` of the
variable it registers. Each probe keeps its production `when:`, and the test
fails if a fixture says a probe ran that the scan would have skipped on that
platform (or the reverse). A task the adapter does not recognise -- a new
module, a new probe -- fails the suite rather than being silently skipped, so a
change that adds a probe also has to teach the adapter and the schema about it.

The fixtures cover four distribution families in three conditions each
(`healthy`, `degraded`, `critical`), and every finding in
`linux_vitals_finding_severities` except `service_manual_followup` fires in at
least one of them; a test enforces that, so a new finding needs a fixture that
fires it. `service_manual_followup` depends on what `vitals_heal` did, not on
collected state, and is covered by `tests/test_self_healing.py`.
`vitals_certs` findings are out of scope while that role is frozen.

**`known_bug_*` fixtures** snapshot output that is known to be wrong -- a
mistyped severity override that passes a host with a finding, a `lastb` that
could not run reported as no failed logins
([#39](https://github.com/sameeralam3127/linux-vitals/issues/39)). They are
there so that the fix produces a visible golden diff. When a fix lands, update
the golden file and rename the fixture if it no longer describes a bug.

**Regenerating.** A golden diff is a behaviour change. When one is intended:

```bash
LINUX_VITALS_UPDATE_GOLDEN=1 pytest tests/test_golden_findings.py
git diff tests/golden/
```

Regenerate only in a pull request that means to change what the scan reports,
and put the diff in it -- the diff is what the reviewer checks. A refactor that
needs regenerated golden files is not a refactor. Never regenerate to make an
unexplained failure go away.

**Types are normalised.** On ansible-core 2.16 a scalar template result is a
string (`"85.0"`) where newer cores keep the number, so the comparison turns
numeric and boolean strings back into values first. One set of golden files
then passes on both the floor and the newest core. The types themselves are
asserted by `test_numeric_coercion.py` and `test_core216_compat.py`.

**Adding a fixture.** Copy the closest existing one, keep its first line a
one-sentence comment saying what the host represents, and give every probe
`ran` and `rc`. Generate its golden file with the command above and read it
before committing: the golden file records whatever the scan does, so a
fixture that does not trigger what its comment claims would freeze the wrong
thing.

**Tagged runs.** The golden run flattens the tasks into one untagged play, so
it exercises neither tags nor the role's include and import structure.
`tests/test_tagged_scan.py` runs the same fixtures through the role itself --
`main.yml`'s includes with `apply: tags`, `discovery.yml`'s imports -- with
collection swapped out the same way but every task keeping its tags. A run
that executes every scan task (untagged, or `--tags discovery,kernel,reporting`)
must reproduce the golden files exactly. Each focused selection
(`--tags kernel,reporting` and so on, without `discovery`) must stop at the
guard in `main.yml` before any probe runs, and name the command that works,
as described under *Tags* in [architecture.md](architecture.md).

**Finding a task.** Tests that read a task's production text look it up by
name with `tests/scan_tasks.py` (`scan_task()`, `discovery_tasks()`) rather
than by file, so moving a task between the role's task files does not break
them.

## Notification delivery tests

`tests/test_notification_delivery.py` runs the real `vitals_report`
`config.yml` and `notify.yml` and checks what actually arrives
([#29](https://github.com/sameeralam3127/linux-vitals/issues/29)). An HTTP
listener stands in for Slack and the generic webhook, and a small SMTP sink
for the mail server. Both run in the test process on 127.0.0.1 with ephemeral
ports. Nothing leaves the machine.

Each scenario is one host in its own generated inventory directory, because
`.env` is read from `inventory_dir`. All scenarios run as `serial: 1` batches
of one `ansible-playbook` invocation, driven by
`tests/fixtures/notification_delivery.yml`. Extra-vars apply to every host, so
the extra-vars precedence case gets a second, one-host run. The tests cover:

- **`.env` precedence**: an inventory or extra-vars value wins over `.env`,
  `.env` is used when inventory is unset, and a channel set in neither is
  skipped. This covers both webhook URLs and the SMTP host, username and
  password.
- **The send path**: the Slack and webhook posts are `POST`s of
  `application/json` whose parsed bodies equal what
  `slack_message.json.j2` and `generic_webhook_payload.json.j2` render. The
  webhook carries its configured headers. The email body is rendered from
  `email_message.html.j2` (default) or `email_message.txt.j2`.
- **Every skip condition**: an empty Slack URL, the generic webhook disabled,
  email disabled, and email with no recipients. Each must report the send
  task as skipped, with nothing arriving for that channel. In the same
  scenario another channel must arrive, so a dead listener cannot pass for a
  skip.

**Your `.env` is never read.** A checkout usually holds a `.env` with real
credentials, so the playbook never runs from it. It runs from a temporary
copy of `ansible.cfg`, `galaxy.yml`, `meta/`, `plugins/` and `roles/`. This is
an allowlist, so a `.env` cannot be copied. Every `ANSIBLE_*` and proxy
variable is removed from the playbook's environment. The copy is then seeded
with decoy `.env` files: at its root, next to the playbook, in the role
directory, and above the inventory directories. They point at a second
listener, which must receive nothing. If `config.yml` ever reads `.env` from
anywhere but `inventory_dir`, these tests fail rather than post with your
credentials.

A failing scenario does not stop the others. Its block is rescued, and the
test names the failed task and its message.

## ansible-core versions

`meta/runtime.yml` declares `requires_ansible: ">=2.16.0"`, and CI tests both
ends of that range rather than only the newest core. Two total failures on
2.16 ([#45](https://github.com/sameeralam3127/linux-vitals/issues/45),
[#49](https://github.com/sameeralam3127/linux-vitals/issues/49)) reached users
through a CI that never ran it, and two more
([#81](https://github.com/sameeralam3127/linux-vitals/issues/81),
[#85](https://github.com/sameeralam3127/linux-vitals/issues/85)) were found the
first time the suite did.

| Job | ansible-core | Python | Collections |
| --- | --- | --- | --- |
| `lint and test (latest ansible-core)` | latest (`requirements/ci.txt`) | 3.13 | `requirements.yml` |
| `lint and test (ansible-core 2.16)` | 2.16.x | 3.10 | `.github/constraints/collections-floor.yml` |
| `molecule (<scenario>)`, all six | latest | 3.13 | `requirements.yml` + `molecule/collections.yml` |
| `molecule (rocky, ansible-core 2.16)` | 2.16.x | 3.10 | `.github/constraints/collections-floor.yml` |

The floor runs the whole pull-request check (syntax check, ansible-lint,
pytest) but Molecule on one distribution only. Every 2.16 failure so far has been a core
failure rather than a distribution one, so one scenario catches that class,
and Rocky stands in for the RHEL estates most likely to sit on an older core.
Python 3.10 is the oldest Python the README supports, so the floor job tests
that claim too.

**How the floor is pinned.** `.github/constraints/ansible-core-floor.txt`
pins the `2.16.x` series. The floor lockfile,
`.github/constraints/tooling-floor.txt`, is `requirements-dev.txt` without its
own `ansible-core` and `molecule` lines, resolved under that constraint, with
the newest Molecule that runs on Python 3.10 (Molecule 26.11 and later need
3.11). `.github/scripts/install-tooling.sh floor` installs it, then refuses to
continue unless the installed core really is `2.16.x`. The latest jobs run
Python 3.13 because ansible-core 2.22 needs it on the control node. The pin in
`requirements-dev.txt` is left alone because a constraints file can narrow a
requirement but not contradict it, and a widened pin would be raised straight
back by Dependabot.

**Hashed lockfiles** ([#74](https://github.com/sameeralam3127/linux-vitals/issues/74)).
CI never installs from `requirements-dev.txt` or `requirements-docs.txt`
directly. Those keep loose minimum versions for contributors. Every CI and
release install is from a lockfile that pins every package, dependencies
included, to one version and its sha256 hashes, installed with
`--require-hashes`, so CI runs exactly what a commit reviewed and a release
published upstream changes nothing until a commit does.

| Lockfile | Generated from | Installed by |
| --- | --- | --- |
| `requirements/ci.txt` | `requirements-dev.txt`, Python 3.13 | CI and Molecule (latest), the release build |
| `requirements/publish.txt` | `requirements-dev.txt`'s `ansible-core` line | the Galaxy publish job, which holds the key |
| `requirements/docs.txt` | `requirements-docs.txt`, Python 3.12 | `docs.yml` |
| `.github/constraints/tooling-floor.txt` | the floor selection above, Python 3.10 | CI and Molecule (2.16) |

`.github/scripts/lock-tooling.sh` regenerates all four (it needs
[uv](https://docs.astral.sh/uv/)). Dependabot's weekly grouped pull request
bumps the three under `requirements/` with `requirements-dev.txt`. The floor
lock lives outside anything Dependabot reads, because Dependabot would raise
`ansible-core` past the floor, so rerun the script to refresh it, for example
after raising the floor. `tests/test_lockfiles.py` fails when an install skips
a lock, a lock entry has no hash, or a lock no longer satisfies the file it
was generated from. That last check is the one a Dependabot bump of
`requirements-dev.txt` alone trips, and rerunning the script fixes it.

**Floor collections.** `community.general` 12 and `community.docker` 5 require
ansible-core 2.17 or later, so the floor jobs install the newest majors that
still support 2.16 (`collections-floor.yml`). See
[#86](https://github.com/sameeralam3127/linux-vitals/issues/86) for what this
means for users on 2.16.

**Raising the floor** is a change to `meta/runtime.yml` and
`ansible-core-floor.txt` together, plus the floor job names in `ci.yml` and
`molecule.yml`, then a rerun of `.github/scripts/lock-tooling.sh`. `tests/test_ci_floor.py` fails if the constraint and
`meta/runtime.yml` disagree, or if `validate`, the check branch protection
requires, disappears.

### Running the floor locally

```bash
python3.10 -m venv .venv-floor && . .venv-floor/bin/activate
./.github/scripts/install-tooling.sh floor
pytest -q
```

That runs the suite on 2.16 against whatever collections you already have
installed, which is what catches core failures such as #81 and #85. To match
CI exactly, also install the floor collections:

```bash
ansible-galaxy collection install -r .github/constraints/collections-floor.yml --force
```

`--force` is needed because `ansible-galaxy` will not downgrade an installed
collection. The collections path is shared with your usual environment, so
switch back afterwards with
`ansible-galaxy collection install -r requirements.yml --force`.

## Molecule scenarios

One scenario per supported distribution:

| Scenario | Image | Stands in for |
| --- | --- | --- |
| `ubuntu` | `geerlingguy/docker-ubuntu2404-ansible` | Ubuntu |
| `debian` | `geerlingguy/docker-debian12-ansible` | Debian |
| `rocky` | `geerlingguy/docker-rockylinux9-ansible` | RHEL-compatible (RHEL, AlmaLinux, CentOS Stream) |
| `fedora` | `geerlingguy/docker-fedora44-ansible` | Fedora, and the newest dnf5/systemd behaviour ahead of RHEL |
| `amazonlinux` | `geerlingguy/docker-amazonlinux2023-ansible` | Amazon Linux 2023 |
| `opensuse` | `dokken/opensuse-leap-16.0` | SUSE family (openSUSE Leap, SLES) |

Each one boots a container with **systemd as PID 1** (privileged, host cgroup
namespace) -- `vitals_scan` reads `service_facts` and `journalctl`, so a
sleep-forever container would exercise none of the paths worth testing.

### Running them

Requires a working Docker daemon. Everything else is installed by
`pip install -r requirements-dev.txt`.

```bash
molecule test -s ubuntu          # one distribution, full create/converge/verify/destroy
molecule test --all              # every scenario, sequentially

molecule converge -s rocky       # leave the container up for debugging
molecule login -s rocky          # shell into it
molecule verify -s rocky         # re-run only the assertions
molecule destroy -s rocky        # clean up
```

The generated dashboard, JSON report, and archive for a run land in that
scenario's ephemeral directory (`molecule converge` prints the path; it is
`~/.ansible/tmp/molecule.*.<scenario>/reports/`).

### What a scenario does

1. **create** -- starts the container and ensures
   `.dev-collections/ansible_collections/sameeralam3127/linux_vitals` links back
   to the repo, so `converge.yml`'s FQCN roles resolve from a fresh clone.
2. **prepare** -- bootstraps a Python interpreter Ansible can use, installs the
   packages the checks look for (chrony, and `yum-utils` on Rocky so
   `needs-restarting` exists), then plants four systemd units:
   - `molecule-flaky.service`, which fails on first start and succeeds on
     restart -- a service `vitals_heal` can genuinely fix;
   - `molecule-broken.service` (`ExecStart=/bin/false`), which can never be
     fixed;
   - `molecule-slow-start.service` (`Type=notify`), which takes about 5 s to
     report ready after its restart -- slow, but fixed
     ([#24](https://github.com/sameeralam3127/linux-vitals/issues/24));
   - `molecule-unstable.service`, which is running when its restart returns
     and exits non-zero about 3 s later -- the case a single post-restart look
     reports as `Fixed` (#24). It is named to sort last, because units are
     restarted in name order and nothing slow may run between its restart and
     the check.
   All four are enabled and left in a failed state. The last two are planted
   by `molecule/resources/tasks/heal_settle_prepare.yml`.
3. **converge** -- runs `vitals_scan` -> `vitals_heal` -> `vitals_report` with
   `linux_vitals_heal_enabled: true`, writing reports into the scenario's
   ephemeral directory instead of `inventory_dir`.
4. **verify** -- asserts against the generated JSON report, the HTML dashboard,
   and the container itself:
   - **discovery**: OS family, package manager, log source, uptime, memory,
     running kernel, boot-space status, security-control status, and that the
     installed time-sync unit was resolved (and, where a container can run it,
     that it is active);
   - **reboot detection**: the source is one this distribution can actually
     provide, so a regression that silently degrades to the kernel-comparison
     fallback fails the scenario (see
     [kernel-reboot-detection.md](kernel-reboot-detection.md));
   - **self-healing**: `molecule-flaky.service` is reported `Fixed`, is counted
     in `auto_fixed_count`, and is genuinely `active` on the host;
     `molecule-broken.service` is *not* fixed and raises a
     "requires manual follow-up" finding; `molecule-slow-start.service` is
     `Fixed` and `molecule-unstable.service` is `Failed to Fix`, and every
     outcome carries an `outcome`, `reason` and `detail`
     (`molecule/resources/tasks/heal_settle_verify.yml`);
   - **reporting**: the JSON summary, the rendered dashboard, and the
     timestamped archive copy;
   - **bounded journal scans**
     ([#23](https://github.com/sameeralam3127/linux-vitals/issues/23)): last,
     because it floods the journal. It writes 5,000 `err` entries with
     `systemd-cat`, confirms the journal kept them all, scans again with
     `linux_vitals_log_max_lines: 200`, and asserts that both probes returned
     at most 200 lines, both counts stopped at exactly 200, both excerpts come
     from the flood (so the newest entries were the ones kept), and no full
     match list was kept
     (`molecule/resources/tasks/journal_bound.yml`).

Each distribution reaches reboot detection by a different route, which is the
point of running all six:

| Scenario | `reboot_required_source` |
| --- | --- |
| `ubuntu` | `reboot-required-file` |
| `debian` | `reboot-required-file` |
| `rocky` | `needs-restarting` |
| `amazonlinux` | `needs-restarting` |
| `fedora` | `dnf-needs-restarting` (dnf5) |
| `opensuse` | `zypper-needs-rebooting` |

### The SUSE image (fallback strategy)

There is no systemd + Ansible-ready openSUSE image from the same publisher as
the others, so the SUSE scenario uses Chef's `dokken/opensuse-leap-16.0`,
which runs systemd as PID 1 but does not promise a Python interpreter.
`prepare.yml` installs `python313`, Leap 16.0's system Python, over `raw` when
`/usr/bin/python3.13` is missing, and the scenario pins
`ansible_python_interpreter` to that path. This is per-scenario configuration
(`vitals_python_package` / `vitals_python_interpreter` in
`molecule/opensuse/molecule.yml`), so swapping in a different SUSE image later
means changing two lines.

If the dokken image ever becomes unavailable, the fallbacks in order of
preference are: build a small `Dockerfile` from `opensuse/leap:16.0` that
installs `systemd` and `python313`; or drop to `opensuse/tumbleweed`, accepting
that it tracks a rolling release rather than the SLES-aligned Leap.

### What containers cannot prove

Containers share the host kernel and have no bootloader, so some findings fire
in every scenario and are deliberately not asserted against:

- `Latest installed kernel is not currently running` -- `/lib/modules` is empty
  in a container, so no installed kernel can match `uname -r`.
- Bootloader validation reports `unavailable` -- there is no `/boot` content,
  no GRUB, and no systemd-boot loader configuration.
- Boot space measures the container's root filesystem -- `/boot` is not a
  separate mount, so it is the filesystem that holds `/boot` (#142). Its value
  reflects the Docker host's storage, not a real boot partition.
- `RAM usage is critical` can fire depending on the Docker host's memory
  pressure at the time.
- `chronyd` does not start in the openSUSE image on GitHub's runners, so that
  scenario sets `vitals_expect_time_sync_active: false`. It still asserts the
  installed unit was *resolved* -- what the scan is responsible for -- just not
  that chrony can discipline a clock it does not own.

Bootloader resolution and latest-kernel filtering are covered instead by the
synthetic-root unit tests in `tests/test_reboot_detection.py`, which run the
real discovery shell scripts against a fabricated `/boot` layout.
