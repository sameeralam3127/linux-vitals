from __future__ import annotations

import os
import json
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from shutil import which

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK = REPO_ROOT / "tests" / "fixtures" / "render_templates.yml"
ARCHIVE_PLAYBOOK = REPO_ROOT / "tests" / "fixtures" / "report_archiving.yml"
COMPARE_PLAYBOOK = REPO_ROOT / "tests" / "fixtures" / "maintenance_compare.yml"
SLACK_FLEET_PLAYBOOK = REPO_ROOT / "tests" / "fixtures" / "slack_blockkit_fleet.yml"

# Slack's documented Block Kit limits. Exceeding any of them is rejected
# with a bare HTTP 400 that names no cause, so they are asserted here
# rather than discovered in a channel.
SLACK_MAX_BLOCKS = 50
SLACK_MAX_TEXT = 3000
SLACK_MAX_FIELDS = 10


def _ensure_dev_collection_symlink() -> None:
    # FQCN roles (sameeralam3127.linux_vitals.*) resolve via
    # ansible.cfg's collections_path, which points at this repo-local
    # symlink -- create it on demand so a fresh clone/CI needs no manual
    # setup step.
    link = REPO_ROOT / ".dev-collections" / "ansible_collections" / "sameeralam3127" / "linux_vitals"
    if link.is_symlink() or link.exists():
        return
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(REPO_ROOT, target_is_directory=True)
    except FileExistsError:
        # Another pytest-xdist worker created it between the check and here.
        pass


def _ansible_playbook_bin() -> str:
    ansible_playbook = os.environ.get("ANSIBLE_PLAYBOOK_BIN") or which("ansible-playbook")
    assert ansible_playbook, "ansible-playbook must be installed and available on PATH"
    return ansible_playbook


def _base_env(tmp_path: Path) -> dict[str, str]:
    _ensure_dev_collection_symlink()
    env = os.environ.copy()
    env["TEST_OUTPUT_DIR"] = str(tmp_path)
    env["ANSIBLE_CONFIG"] = str(REPO_ROOT / "ansible.cfg")
    env["ANSIBLE_LOCAL_TEMP"] = str(REPO_ROOT / ".ansible" / "tmp")
    env["ANSIBLE_REMOTE_TEMP"] = str(REPO_ROOT / ".ansible" / "tmp")
    env["ANSIBLE_HOME"] = str(REPO_ROOT / ".ansible")
    # Pin the collections path explicitly instead of letting ansible.cfg
    # supply it. An environment variable outranks the config file, and
    # pytest-ansible -- not in requirements-dev.txt, but present in many dev
    # environments -- sets ANSIBLE_COLLECTIONS_PATH to a value that does not
    # include .dev-collections. Roles kept resolving
    # anyway through roles_path, so this stayed invisible until a test needed
    # a *module* from the collection (linux_vitals_cert_facts) and got
    # "couldn't resolve module/action".
    env["ANSIBLE_COLLECTIONS_PATH"] = os.pathsep.join(
        [
            str(REPO_ROOT / ".dev-collections"),
            str(Path.home() / ".ansible" / "collections"),
        ]
    )
    return env


class _DashboardTags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: dict[str, list[dict[str, str | None]]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.setdefault(tag, []).append(dict(attrs))


def _assert_fleet_table_controls(report: str, *, comparison: bool) -> None:
    markup = _DashboardTags()
    markup.feed(report)
    tags = markup.tags

    headers = tags["th"]
    assert all(header.get("scope") == "col" for header in headers)
    sort_keys = [header["data-sort"] for header in headers if "data-sort" in header]
    assert ("comparison" in sort_keys) is comparison

    buttons = tags["button"]
    sort_buttons = [button for button in buttons if button.get("class") == "sort-btn"]
    assert len(sort_buttons) == len(sort_keys)
    assert all(button.get("type") == "button" for button in sort_buttons)

    detail_buttons = [button for button in buttons if button.get("class") == "expand-btn"]
    detail_rows = [row for row in tags["tr"] if "detail-row" in (row.get("class") or "").split()]
    assert detail_rows
    assert [button.get("aria-controls") for button in detail_buttons] == [row["id"] for row in detail_rows]
    assert all(button.get("aria-expanded") == "false" and button.get("aria-label") for button in detail_buttons)
    assert all("is-hidden" in (row.get("class") or "").split() for row in detail_rows)

    fleet_table = next(table for table in tags["table"] if table.get("id") == "host-table")
    assert fleet_table.get("tabindex") == "-1"
    assert any(link.get("href") == "#host-table" for link in tags.get("a", []))
    assert any(field.get("id") == "search" and field.get("aria-label") for field in tags["input"])
    filter_buttons = [button for button in buttons if button.get("class") == "chip"]
    assert filter_buttons
    for button in filter_buttons:
        pressed = "true" if button.get("data-value") == "all" else "false"
        assert button.get("aria-pressed") == pressed
    assert "@media (prefers-reduced-motion: reduce)" in report


def test_templates_render_with_representative_health_data(tmp_path: Path) -> None:
    env = _base_env(tmp_path)

    subprocess.run(
        [
            _ansible_playbook_bin(),
            str(PLAYBOOK),
        ],
        check=True,
        cwd=REPO_ROOT,
        env=env,
    )

    report = (tmp_path / "report.html").read_text(encoding="utf-8")
    slack = (tmp_path / "slack.txt").read_text(encoding="utf-8")
    generic_webhook = json.loads((tmp_path / "generic_webhook.json").read_text(encoding="utf-8"))
    slack_blocks = json.loads((tmp_path / "slack.json").read_text(encoding="utf-8"))
    json_report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))

    assert "LinuxVitals Test Dashboard" in report
    assert "localhost" in report
    _assert_fleet_table_controls(report, comparison=False)
    assert "Default boot entry selects the latest installed kernel" in report
    assert "chronyd.service: Fixed" in report
    # Failed units (#32), surfaced next to self-healing in the host detail
    # and in the JSON report.
    assert "Failed units (1)" in report
    assert "molecule-broken.service" in report
    assert json_report["hosts"][0]["failed_units"]["count"] == 1
    assert json_report["hosts"][0]["failed_units"]["units"] == [
        {"name": "molecule-broken.service", "enabled": True}
    ]
    assert "Standard Maintenance Summary" in slack
    assert "Overall Status: PASS" in slack
    assert "Bootloader: 6.8.0-test (latest selected)" in slack
    assert "Host Breakdown:" in slack
    assert generic_webhook["summary"]["overall_status"] == "PASS"
    assert generic_webhook["hosts"][0]["hostname"] == "localhost"
    assert "Standard Maintenance Summary" in generic_webhook["message"]
    assert json_report["schema_version"] == "2.6"
    assert json_report["summary"]["health_score_pct"] == 100.0
    # Additive (#62): a result built without the unknown fields renders them
    # as zero rather than failing, so the shape never depends on who built it.
    assert json_report["summary"]["unknown_host_count"] == 0
    assert json_report["hosts"][0]["unknown_count"] == 0
    assert generic_webhook["hosts"][0]["unknown_count"] == 0
    assert json_report["hosts"][0]["asset_serial"] == "TEST-SERIAL-0001"
    assert json_report["hosts"][0]["comparison"]["baseline_available"] is False
    assert json_report["generated_at"] == "20260429T120000Z"
    assert json_report["summary"]["overall_status"] == "PASS"
    assert json_report["hosts"][0]["kernel"]["running"] == "6.8.0-test"
    assert json_report["hosts"][0]["reboot"]["required"] is False
    assert json_report["hosts"][0]["reboot"]["source"] == "reboot-required-file"
    assert json_report["hosts"][0]["reboot"]["detection_supported"] is True
    assert json_report["hosts"][0]["reboot"]["pending_packages"] == []
    assert generic_webhook["hosts"][0]["reboot_required_source"] == "reboot-required-file"
    assert "Reboot: No (reboot-required-file)" in slack
    assert json_report["hosts"][0]["security"]["apparmor_status"] == "enabled"
    # CPU load, pressure stalls and swap (#34): the JSON carries the values,
    # and the dashboard shows them under the RAM meter and in the host detail.
    pressure = json_report["hosts"][0]["pressure"]
    assert pressure["load_per_cpu"]["5m"] == 0.4
    assert pressure["psi"]["memory_some"] == 31.2
    assert pressure["psi_status"] == "Warning"
    assert pressure["swap_rate_per_sec"] == 0
    assert "43.2% (OK)</span>" in report
    assert "Load 0.4/CPU (OK)</span>" in report
    assert "PSI 31.2% (Warning)</span>" in report
    assert "Swap 0/s (OK)</span>" in report
    assert "<strong>CPU, pressure &amp; swap</strong>" in report
    assert "memory 31.2 (all tasks 9.8)" in report

    # Filesystem capacity/inode checks (#30): the JSON carries one entry per
    # mount, with numeric fields null (never 0) when a mount's status is
    # Unknown, and the dashboard shows the worst status next to boot space
    # plus a full per-mount breakdown in the host detail.
    filesystems = json_report["hosts"][0]["filesystems"]
    assert filesystems["worst_status"] == "Unknown"
    assert filesystems["worst_mount"] == "/data"
    mounts_by_path = {m["mount"]: m for m in filesystems["mounts"]}
    assert mounts_by_path["/"]["size_used_pct"] == 42.5
    assert mounts_by_path["/"]["status"] == "OK"
    assert mounts_by_path["/data"]["status"] == "Unknown"
    assert mounts_by_path["/data"]["size_used_pct"] is None
    assert mounts_by_path["/data"]["size_used_mb"] is None
    assert mounts_by_path["/data"]["inode_total"] is None
    assert mounts_by_path["/data"]["reason"] == "stat unavailable"
    assert generic_webhook["hosts"][0]["filesystem_worst_status"] == "Unknown"
    assert "Disk Unknown" in report
    assert "<strong>Filesystems</strong>" in report
    assert "42.5% used" in report
    assert "stat unavailable" in report

    # Slack renders the top-level `text` ABOVE the attachment, so it must be
    # one short line. Putting the full plain-text summary there printed the
    # entire old-style message above the new card, duplicated.
    assert slack_blocks["text"] == "LinuxVitals: PASS — 1 host(s) checked, 0 failing hosts, 1 auto-fixed"
    assert "\n" not in slack_blocks["text"]
    assert len(slack_blocks["text"]) < 200
    # The plain-text message itself is unchanged and still carried by the
    # email body and the generic webhook.
    assert "Host Breakdown:" in slack
    attachment = slack_blocks["attachments"][0]
    blocks = attachment["blocks"]
    assert attachment["color"] == "#ecb22e"  # PASS, but a warning-severity host
    assert blocks[0] == {
        "type": "header",
        "text": {"type": "plain_text", "text": "Standard Maintenance Summary", "emoji": True},
    }
    assert ":warning: *Overall status: PASS*" in blocks[1]["text"]["text"]
    counters = {f["text"].split("\n")[0]: f["text"].split("\n")[1] for f in blocks[2]["fields"]}
    assert counters["*Servers checked*"] == "1"
    assert counters["*Auto-fixed*"] == "1"
    assert counters["*Failing hosts*"] == "0"
    table = _host_table(blocks)
    # The whole point of the issue: this was one `|`-joined run-on line.
    assert table[0].split() == ["HOST", "STATUS", "SEV", "KERNEL", "BOOTLDR", "REBOOT", "/BOOT", "LOGINS"]
    assert table[2].split() == ["localhost", "Pass", "WARN", "6.8.0-test", "latest", "no", "Healthy", "0"]
    # Every row is padded to the same width, which is what makes the columns
    # line up in Slack's monospace code block.
    assert len({len(line) for line in table[1:]}) == 1
    # The footer names the project even though the header is customised here.
    context = " ".join(e["text"] for b in blocks if b["type"] == "context" for e in b["elements"])
    assert "LinuxVitals" in context
    _assert_block_kit_within_slack_limits(slack_blocks)


_CERT_CARD = re.compile(r'<div class="detail-item">\s*<strong>TLS certificates.*?</div>', re.DOTALL)


def _cert_card(html: str) -> str:
    cards = _CERT_CARD.findall(html)
    assert len(cards) == 1, cards
    return " ".join(cards[0].split())


def _certificates(**changes: object) -> dict:
    certs = {
        "certificates_found": 124,
        "endpoints_checked": 1,
        "expired": 0,
        "soonest_expiry_days": 89,
        "openssl_available": True,
        "scanned_paths": ["/etc/ssl/certs", "/etc/pki/tls/certs"],
    }
    certs.update(changes)
    return certs


@pytest.mark.parametrize(
    ("overrides", "present", "absent"),
    [
        pytest.param(
            # vitals_certs is opt-in: a host that did not run it gets no card
            # at all, exactly as the JSON report omits the object.
            {},
            None,
            None,
            id="not-run",
        ),
        pytest.param(
            {
                "certificates": _certificates(
                    certificates_found=0, endpoints_checked=0, soonest_expiry_days=None,
                    openssl_available=False, scanned_paths=["/etc/ssl/certs"],
                ),
                "findings": [{
                    "id": "cert_scan_unavailable",
                    "message": "Certificate checks were skipped: no openssl binary was found on this host",
                    "severity": "info",
                }],
            },
            [
                "<strong>TLS certificates</strong>",
                '<span class="pill pill--serious"><span class="dot"></span>unknown</span>',
                "Could not check: no openssl binary on this host",
            ],
            ["TLS certificates (", "No certificate findings", "Expired:"],
            id="openssl-unavailable",
        ),
        pytest.param(
            {"certificates": _certificates()},
            [
                "<strong>TLS certificates (124)</strong>",
                "<span>Endpoints checked: 1</span>",
                "<span>Expired: 0</span>",
                "<span>Soonest expiry: in 89 day(s)</span>",
                "<span>Scanned paths: /etc/ssl/certs, /etc/pki/tls/certs</span>",
                '<span class="muted">No certificate findings.</span>',
            ],
            ["not checked", "unknown", "finding(s)"],
            id="scanned-clean",
        ),
        pytest.param(
            {
                "certificates": _certificates(
                    certificates_found=3, expired=1, soonest_expiry_days=-5,
                    scanned_paths=["/srv/<certs>"],
                ),
                "findings": [
                    {"id": "cert_expired", "message": "Certificate /srv/a.pem expired",
                     "severity": "critical"},
                    {"id": "cert_weak_tls_version", "message": "Endpoint negotiated TLSv1.1",
                     "severity": "warning"},
                    {"id": "reboot_required", "message": "System reboot is required",
                     "severity": "warning"},
                ],
            },
            [
                "<strong>TLS certificates (3)</strong>",
                "<span>Expired: 1</span>",
                "<span>Soonest expiry: expired 5 day(s) ago</span>",
                "<span>Scanned paths: /srv/&lt;certs&gt;</span>",
                '<span class="pill pill--critical"><span class="dot"></span>2 finding(s)</span>',
                "Listed under Findings.",
            ],
            ["No certificate findings", "not checked", "/srv/<certs>"],
            id="scanned-with-findings",
        ),
    ],
)
def test_dashboard_shows_the_certificate_summary_in_every_state(
    tmp_path: Path, overrides: dict, present: list[str] | None, absent: list[str] | None,
) -> None:
    # #191: the certificates object never reached the dashboard, so a clean
    # scan looked exactly like no scan. A scan that ran but could not check
    # anything (no openssl) must say so rather than read as clean (#62).
    completed = subprocess.run(
        [_ansible_playbook_bin(), str(PLAYBOOK), "-e", json.dumps({"fixture_result_overrides": overrides})],
        check=False,
        cwd=REPO_ROOT,
        env=_base_env(tmp_path),
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr

    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    host = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))["hosts"][0]

    if present is None:
        assert "TLS certificates" not in html
        assert "certificates" not in host
        return

    card = _cert_card(html)
    for text in present:
        assert text in card, card
    for text in absent or []:
        assert text not in card, card

    # The JSON report shape is unchanged: the object passes through as is.
    assert host["certificates"] == overrides["certificates"]


def test_dashboard_discloses_stale_and_undated_baseline_ages(tmp_path: Path) -> None:
    def render(name: str, fixture: dict) -> tuple[str, dict]:
        output_dir = tmp_path / name
        result = subprocess.run(
            [
                _ansible_playbook_bin(),
                str(PLAYBOOK),
                "-e",
                json.dumps(fixture),
            ],
            check=False,
            cwd=REPO_ROOT,
            env=_base_env(output_dir),
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return (
            (output_dir / "report.html").read_text(encoding="utf-8"),
            json.loads((output_dir / "report.json").read_text(encoding="utf-8")),
        )

    stale_html, stale_json = render(
        "stale",
        {
            "fixture_phase": "postcheck",
            "fixture_comparison_active": True,
            "fixture_baseline_max_age_hours": 72,
            "fixture_stale_baseline_count": 1,
            "fixture_unknown_baseline_age_count": 0,
            "fixture_baseline_available": True,
            "fixture_baseline_captured_at": "2000-01-01T00:00:00Z",
            "fixture_baseline_age_hours": 234000.0,
            "fixture_baseline_age_unknown": False,
            "fixture_baseline_age_warning": True,
        },
    )
    _assert_fleet_table_controls(stale_html, comparison=True)
    assert "Baseline age limit: 72 hours; 1 older, 0 unknown." in stale_html
    assert "Warning: 1 baseline(s) exceed 72 hours." in stale_html
    assert "Baseline age: 234000.0 hours (captured 2000-01-01T00:00:00Z)" in stale_html
    assert "Older than 72 hours" in stale_html
    assert stale_json["summary"]["stale_baseline_count"] == 1
    assert stale_json["hosts"][0]["comparison"]["baseline_age_warning"] is True

    unknown_html, unknown_json = render(
        "unknown",
        {
            "fixture_phase": "postcheck",
            "fixture_comparison_active": True,
            "fixture_baseline_max_age_hours": 72,
            "fixture_stale_baseline_count": 0,
            "fixture_unknown_baseline_age_count": 1,
            "fixture_baseline_available": True,
            "fixture_baseline_captured_at": None,
            "fixture_baseline_age_hours": None,
            "fixture_baseline_age_unknown": True,
            "fixture_baseline_age_warning": False,
        },
    )
    assert "Warning: 1 baseline age(s) unknown." in unknown_html
    assert "Baseline age unknown" in unknown_html
    assert unknown_json["summary"]["unknown_baseline_age_count"] == 1
    assert unknown_json["hosts"][0]["comparison"]["baseline_age_unknown"] is True


def test_baseline_age_warning_can_be_disabled(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            _ansible_playbook_bin(),
            str(COMPARE_PLAYBOOK),
            "-e",
            json.dumps(
                {
                    "linux_vitals_maintenance_id": "test-window",
                    "linux_vitals_baseline_max_age_hours": 0,
                }
            ),
        ],
        check=True,
        cwd=REPO_ROOT,
        env=_base_env(tmp_path),
        capture_output=True,
        text=True,
    )

    comparisons = json.loads((tmp_path / "comparisons.json").read_text(encoding="utf-8"))
    assert comparisons["host-b"]["baseline_age_hours"] > 72
    assert comparisons["host-b"]["baseline_age_warning"] is False
    assert "WARNING: baseline for host-b" not in result.stdout
    # Disabling the age threshold doesn't turn an undated legacy snapshot into
    # a fresh one.
    assert comparisons["host-d"]["baseline_age_unknown"] is True
    assert "WARNING: baseline for host-d" in result.stdout


def test_warning_only_failures_are_labeled_as_failing_hosts(tmp_path: Path) -> None:
    subprocess.run(
        [
            _ansible_playbook_bin(),
            str(PLAYBOOK),
            "-e",
            json.dumps(
                {
                    "fixture_failing_host_count": 1,
                    "fixture_final_status": "Fail",
                    "fixture_auto_fixed_count": 0,
                    "fixture_health_score_pct": 0.0,
                    "fixture_health_score_band": "Poor",
                    "fixture_snippet": "1 Servers Checked, 0 Auto-Fixed, 1 Failing Host",
                }
            ),
        ],
        check=True,
        cwd=REPO_ROOT,
        env=_base_env(tmp_path),
    )

    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    slack = (tmp_path / "slack.txt").read_text(encoding="utf-8")
    slack_blocks = json.loads((tmp_path / "slack.json").read_text(encoding="utf-8"))
    webhook = json.loads((tmp_path / "generic_webhook.json").read_text(encoding="utf-8"))
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))

    assert "Failing Hosts: 1" in slack
    assert "Critical Errors" not in slack
    assert "Critical Errors" not in html
    assert slack_blocks["text"] == "LinuxVitals: FAIL — 1 host(s) checked, 1 failing host, 0 auto-fixed"
    counters = {
        field["text"].split("\n")[0]: field["text"].split("\n")[1]
        for block in slack_blocks["attachments"][0]["blocks"]
        if block["type"] == "section" and "fields" in block
        for field in block["fields"]
    }
    assert counters["*Failing hosts*"] == "1"
    assert webhook["summary"]["overall_status"] == "FAIL"
    assert webhook["summary"]["critical_error_count"] == 1
    assert webhook["summary"]["failing_host_count"] == 1
    assert webhook["summary"]["findings_by_severity"]["critical"] == 0
    assert "Critical Errors" not in webhook["message"]
    assert report["summary"]["critical_error_count"] == 1
    assert report["summary"]["failing_host_count"] == 1
    assert report["summary"]["findings_by_severity"]["critical"] == 0


def test_real_render_reports_warning_only_failure_with_failing_host_counts(tmp_path: Path) -> None:
    fixture_vars = yaml.safe_load(ARCHIVE_PLAYBOOK.read_text(encoding="utf-8"))[0]["vars"]
    result = dict(fixture_vars["fixture_linux_vitals_result"])
    result.update(
        {
            "final_status": "Fail",
            "severity": "warning",
            "severity_counts": {"info": 0, "warning": 1, "critical": 0},
            "findings": [
                {
                    "id": "warning_only_failure",
                    "message": "Warning-only finding",
                    "severity": "warning",
                    "status": "fail",
                }
            ],
        }
    )
    extra_vars = tmp_path / "warning_only_failure.json"
    extra_vars.write_text(
        json.dumps({"fixture_linux_vitals_result": result}),
        encoding="utf-8",
    )

    subprocess.run(
        [
            _ansible_playbook_bin(),
            str(ARCHIVE_PLAYBOOK),
            "-e",
            f"@{extra_vars}",
        ],
        check=True,
        cwd=REPO_ROOT,
        env=_base_env(tmp_path),
    )

    report = json.loads(
        (tmp_path / "latest" / "linux_vitals_report.json").read_text(encoding="utf-8")
    )
    summary = report["summary"]
    assert summary["snippet"] == "1 Servers Checked, 0 Auto-Fixed, 1 Failing Host"
    assert summary["critical_error_count"] == summary["failing_host_count"] == 1
    assert summary["findings_by_severity"]["critical"] == 0
    assert summary["auto_fixed_count"] == 0
    assert summary["health_score_pct"] == 0.0
    assert summary["health_score_band"] == "Poor"


def test_reporting_archives_timestamped_outputs_and_prunes_old_reports(tmp_path: Path) -> None:
    env = _base_env(tmp_path)

    subprocess.run(
        [
            _ansible_playbook_bin(),
            str(ARCHIVE_PLAYBOOK),
        ],
        check=True,
        cwd=REPO_ROOT,
        env=env,
    )

    latest_report = tmp_path / "latest" / "linux_vitals_report.html"
    latest_json_report = tmp_path / "latest" / "linux_vitals_report.json"
    archived_html = sorted((tmp_path / "archive").glob("linux_vitals_report-*.html"))
    archived_json = sorted((tmp_path / "archive").glob("linux_vitals_report-*.json"))

    assert latest_report.exists()
    assert latest_json_report.exists()
    assert json.loads(latest_json_report.read_text(encoding="utf-8"))["summary"]["overall_status"] == "PASS"
    assert [path.name for path in archived_html] == [
        "linux_vitals_report-20260428T120000Z.html",
        "linux_vitals_report-20260429T120000Z.html",
    ]
    assert [path.name for path in archived_json] == [
        "linux_vitals_report-20260428T120000Z.json",
        "linux_vitals_report-20260429T120000Z.json",
    ]


def test_baseline_postcheck_comparison_detects_improvement_and_regression(tmp_path: Path) -> None:
    env = _base_env(tmp_path)

    subprocess_result = subprocess.run(
        [
            _ansible_playbook_bin(),
            str(COMPARE_PLAYBOOK),
        ],
        check=True,
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    comparisons = json.loads((tmp_path / "comparisons.json").read_text(encoding="utf-8"))

    assert comparisons["host-a"]["baseline_available"] is True
    assert comparisons["host-a"]["status_improved"] is True
    assert comparisons["host-a"]["status_regressed"] is False
    assert comparisons["host-a"]["kernel_changed"] is True
    assert comparisons["host-a"]["baseline_captured_at"].endswith("Z")
    assert comparisons["host-a"]["baseline_age_hours"] < 72
    assert comparisons["host-a"]["baseline_age_unknown"] is False
    assert comparisons["host-a"]["baseline_age_warning"] is False
    assert comparisons["host-a"]["ram_used_pct_delta"] == -36.0
    # Numbers, not numeric strings, on every core. On ansible-core 2.16 a
    # set_fact that renders a numeric scalar stores a string, so these reached
    # report.json as "91.0" there and 91.0 elsewhere (#81). `==` alone would
    # not catch a regression on a newer core, hence the type check.
    for field in ("ram_used_pct_before", "ram_used_pct_after", "ram_used_pct_delta"):
        assert isinstance(comparisons["host-a"][field], float), (field, comparisons["host-a"][field])
    # host-a's baseline was written by 1.x, so its findings are strings. They
    # come back translated to the ids a 2.x run would have given them, with
    # the original wording kept as the message.
    host_a_resolved = comparisons["host-a"]["resolved_findings"]
    assert [f["id"] for f in host_a_resolved] == ["ram_critical", "reboot_required"]
    assert host_a_resolved[0]["message"] == "RAM usage is critical"
    # A baseline from before the status field (#62) meant "something is
    # wrong" by every finding it held.
    assert {f["status"] for f in host_a_resolved} == {"fail"}

    assert comparisons["host-b"]["baseline_available"] is True
    assert comparisons["host-b"]["status_regressed"] is True
    assert comparisons["host-b"]["status_improved"] is False
    assert comparisons["host-b"]["baseline_age_hours"] > 72
    assert comparisons["host-b"]["baseline_age_warning"] is True
    assert [f["id"] for f in comparisons["host-b"]["new_findings"]] == ["ram_critical"]

    assert comparisons["host-c"]["baseline_available"] is False

    # host-d carries the post-severity finding shape. The diff is on finding
    # identity (id and subject), so `reboot_required` -- present in both runs but reworded and
    # retuned from warning to critical -- is neither new nor resolved. A
    # whole-object difference() would report it as both.
    host_d = comparisons["host-d"]
    assert host_d["baseline_available"] is True
    assert host_d["baseline_captured_at"] is None
    assert host_d["baseline_age_hours"] is None
    assert host_d["baseline_age_unknown"] is True
    assert [f["id"] for f in host_d["new_findings"]] == ["boot_space_low"]
    assert [f["id"] for f in host_d["resolved_findings"]] == ["log_errors"]
    assert host_d["resolved_findings"][0]["status"] == "fail"
    # The object carried through is the current run's, so the dashboard shows
    # current wording and current severity rather than the baseline's.
    assert host_d["severity_before"] == "warning"
    assert host_d["severity_after"] == "critical"
    assert "WARNING: baseline for host-b" in subprocess_result.stdout
    assert "WARNING: baseline for host-d" in subprocess_result.stdout

    # host-e is a window spanning the upgrade: a 1.x string baseline against
    # a 2.x postcheck. The two findings that persisted -- one per-host, one
    # per-unit -- are neither new nor resolved; before #77 both were reported
    # as both. A string no release ever emitted keeps its message as its id.
    host_e = comparisons["host-e"]
    assert host_e["new_findings"] == []
    assert [f["id"] for f in host_e["resolved_findings"]] == ["A finding no release of LinuxVitals ever emitted"]

    # host-f: one id, told apart by subject. redis recovered and postgresql
    # failed during the window; an id-only diff reported neither (#77).
    host_f = comparisons["host-f"]
    assert [f["subject"] for f in host_f["new_findings"]] == ["postgresql.service"]
    assert [f["subject"] for f in host_f["resolved_findings"]] == ["redis.service"]


@pytest.mark.parametrize("maintenance_id", [" test-window ", "yes", "true"])
def test_maintenance_id_is_normalized_for_baseline_comparison(
    tmp_path: Path, maintenance_id: str
) -> None:
    env = _base_env(tmp_path)

    subprocess.run(
        [
            _ansible_playbook_bin(),
            str(COMPARE_PLAYBOOK),
            "-e",
            json.dumps({"linux_vitals_maintenance_id": maintenance_id}),
        ],
        check=True,
        cwd=REPO_ROOT,
        env=env,
    )

    comparisons = json.loads((tmp_path / "comparisons.json").read_text(encoding="utf-8"))
    baseline_dir = tmp_path / "snapshots" / maintenance_id.strip() / "baseline"
    manifest = json.loads(
        (baseline_dir / ".shards" / "default.json").read_text(encoding="utf-8")
    )

    assert comparisons["host-a"]["baseline_available"] is True
    assert (baseline_dir / "host-a.json").is_file()
    assert manifest["maintenance_id"] == maintenance_id.strip()


def _host_table(blocks: list) -> list[str]:
    """The host breakdown as its raw table lines, code fence stripped."""
    sections = [
        b["text"]["text"]
        for b in blocks
        if b["type"] == "section" and b.get("text", {}).get("text", "").startswith("*Host breakdown*")
    ]
    assert len(sections) == 1, "expected exactly one host breakdown block"
    body = sections[0].split("```")
    assert len(body) == 3, "host breakdown is not wrapped in a single code fence"
    return body[1].strip("\n").split("\n")


def _assert_block_kit_within_slack_limits(payload: dict) -> None:
    """Structural validity, the way the generic webhook payload is checked.

    Not a schema validator -- it asserts the invariants that actually break a
    real send: the limits Slack enforces, and the shape it requires.
    """
    assert isinstance(payload.get("text"), str) and payload["text"].strip()

    for attachment in payload["attachments"]:
        blocks = attachment["blocks"]
        assert len(blocks) <= SLACK_MAX_BLOCKS, f"{len(blocks)} blocks exceeds Slack's limit"
        assert attachment["color"].startswith("#")

        for block in blocks:
            assert block["type"] in {"header", "section", "divider", "context"}

            if "text" in block:
                text = block["text"]
                assert text["type"] in {"plain_text", "mrkdwn"}
                assert len(text["text"]) <= SLACK_MAX_TEXT
                if block["type"] == "header":
                    # Slack renders no markup in a header and caps it at 150.
                    assert text["type"] == "plain_text"
                    assert len(text["text"]) <= 150

            if "fields" in block:
                assert len(block["fields"]) <= SLACK_MAX_FIELDS
                for field in block["fields"]:
                    assert field["type"] == "mrkdwn"
                    assert 0 < len(field["text"]) <= 2000

            if block["type"] == "context":
                assert 0 < len(block["elements"]) <= 10

            # Every block has to render something; an empty section is a
            # silently blank line in the channel.
            assert "text" in block or "fields" in block or "elements" in block or block["type"] == "divider"


def test_slack_block_kit_caps_hosts_and_orders_worst_first(tmp_path: Path) -> None:
    """A 25-host fleet against a cap of 10.

    Covers what the single-host fixture cannot: the cap, the ordering that
    decides which hosts survive it, the "+ N more" note, and the fact that a
    large fleet still produces a message Slack will accept. Before this
    template existed, ~175 hosts produced a message over Slack's 40,000
    character limit and the send failed with an unexplained HTTP 400.
    """
    env = _base_env(tmp_path)

    subprocess.run(
        [_ansible_playbook_bin(), str(SLACK_FLEET_PLAYBOOK)],
        check=True,
        cwd=REPO_ROOT,
        env=env,
    )

    payload = json.loads((tmp_path / "slack_fleet.json").read_text(encoding="utf-8"))
    _assert_block_kit_within_slack_limits(payload)

    attachment = payload["attachments"][0]
    blocks = attachment["blocks"]
    assert attachment["color"] == "#e01e5a"  # failing hosts present

    table = _host_table(blocks)
    rows = table[2:]  # heading, rule, then one line per host
    assert len(rows) == 10, "linux_vitals_slack_max_hosts was not honoured"
    # One block per host would grow with the fleet; one table does not, which
    # is what keeps a large fleet inside the 50-block limit.
    assert len(blocks) <= 12

    shown = [row.split()[0] for row in rows]
    # 01-03 are critical and 04-08 warning, so a worst-first ordering shows
    # exactly those eight before it reaches any info host.
    assert shown[:3] == ["synthetic-01", "synthetic-02", "synthetic-03"]
    assert shown[:8] == [f"synthetic-{n:02d}" for n in range(1, 9)]
    # The ten "none" hosts are the least interesting, so none of them survive.
    assert not any(host in shown for host in (f"synthetic-{n:02d}" for n in range(16, 26)))

    context_text = " ".join(
        element["text"] for block in blocks if block["type"] == "context" for element in block["elements"]
    )
    assert "+ 15 more host(s) not shown" in context_text

    attention = [b for b in blocks if "Needs attention first" in b.get("text", {}).get("text", "")]
    assert len(attention) == 1
    assert "synthetic-01" in attention[0]["text"]["text"]

    # Host-supplied text reaches the message, so Slack mrkdwn escaping has to
    # happen -- and the payload has to stay valid JSON afterwards.
    rendered = json.dumps(payload)
    assert "&amp;" in rendered and "&lt;" in rendered
    assert " & " not in rendered and "</boot>" not in rendered
    # A backtick in host-supplied text would break out of the code fence and
    # spill the rest of the table into the message as plain text.
    assert rendered.count("```") == 2


# ---------------------------------------------------------------------------
# Time synchronisation (#83)
# ---------------------------------------------------------------------------

TIME_SYNC_CARD = re.compile(
    r'<div class="detail-item">\s*<strong>Time synchronisation</strong>(.*?)</div>', re.DOTALL
)


def _render_time_sync_card(tmp_path: Path, fields: dict) -> str | None:
    fixture_vars = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))[0]["vars"]
    result = {**fixture_vars["fixture_linux_vitals_result"], **fields}
    extra_vars = tmp_path / "time_sync_case.json"
    extra_vars.write_text(json.dumps({"fixture_linux_vitals_result": result}), encoding="utf-8")
    subprocess.run(
        [_ansible_playbook_bin(), str(PLAYBOOK), "-e", f"@{extra_vars}"],
        check=True, cwd=REPO_ROOT, env=_base_env(tmp_path),
    )
    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    match = TIME_SYNC_CARD.search(html)
    return " ".join(match.group(1).split()) if match else None


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        pytest.param(
            {"time_sync_synchronised": True, "time_offset_ms": -0.012, "time_sync_source": "chronyc"},
            '<span>Synchronised: <span class="pill pill--good"><span class="dot"></span>yes</span></span><br>'
            " <span>Offset: -0.012 ms</span><br> <span>Source: chronyc</span>",
            id="synced",
        ),
        pytest.param(
            # Not what the scan produces -- an unsynchronised clock has no
            # offset -- but the card must not hide one it is given.
            {"time_sync_synchronised": False, "time_offset_ms": 1523.457, "time_sync_source": "chronyc"},
            '<span>Synchronised: <span class="pill pill--warning"><span class="dot"></span>no</span></span><br>'
            " <span>Offset: 1523.457 ms</span><br> <span>Source: chronyc</span>",
            id="unsynced-high-offset",
        ),
        pytest.param(
            # ansible-core 2.16 hands the template strings. `unavailable` wins
            # over any synchronised value, so it can never read as synced.
            {"time_sync_synchronised": "True", "time_offset_ms": None, "time_sync_source": "unavailable"},
            '<span>Synchronised: <span class="pill pill--serious"><span class="dot"></span>unknown</span></span><br>'
            ' <span>Offset: <span class="muted">n/a</span></span><br> <span>Source: unavailable</span>',
            id="unknown",
        ),
    ],
)
def test_dashboard_shows_time_sync_state_offset_and_source(tmp_path: Path, fields: dict, expected: str) -> None:
    assert _render_time_sync_card(tmp_path, fields) == expected


def test_dashboard_shows_no_time_sync_card_for_a_result_without_the_fields(tmp_path: Path) -> None:
    # A result built before #83 (an older role, or this fixture) has no
    # time_sync fields: no card, rather than a card claiming anything.
    fixture_vars = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))[0]["vars"]
    assert not any(key.startswith("time_") for key in fixture_vars["fixture_linux_vitals_result"])
    assert _render_time_sync_card(tmp_path, {}) is None
    assert "Time synchronisation" not in (tmp_path / "report.html").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Pending package updates (#82)
# ---------------------------------------------------------------------------

UPDATES_CARD = re.compile(
    r'<div class="detail-item">\s*<strong>Package updates</strong>(.*?)</div>', re.DOTALL
)


def _render_updates_card(tmp_path: Path, fields: dict) -> str | None:
    fixture_vars = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))[0]["vars"]
    result = {**fixture_vars["fixture_linux_vitals_result"], **fields}
    extra_vars = tmp_path / "updates_case.json"
    extra_vars.write_text(json.dumps({"fixture_linux_vitals_result": result}), encoding="utf-8")
    subprocess.run(
        [_ansible_playbook_bin(), str(PLAYBOOK), "-e", f"@{extra_vars}"],
        check=True, cwd=REPO_ROOT, env=_base_env(tmp_path),
    )
    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    match = UPDATES_CARD.search(html)
    return " ".join(match.group(1).split()) if match else None


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        pytest.param(
            {"updates_pending_count": 14, "security_updates_pending_count": 3, "updates_source": "apt",
             "updates_metadata_age_days": 1},
            '<span>Security: <span class="pill pill--warning"><span class="dot"></span>3 pending</span></span><br>'
            " <span>All updates: 14</span><br> <span>Metadata age: 1 day(s)</span><br> <span>Source: apt</span>",
            id="security-pending",
        ),
        pytest.param(
            # ansible-core 2.16 hands the template strings.
            {"updates_pending_count": "0", "security_updates_pending_count": "0", "updates_source": "zypper",
             "updates_metadata_age_days": "2"},
            '<span>Security: <span class="pill pill--good"><span class="dot"></span>none pending</span></span><br>'
            " <span>All updates: 0</span><br> <span>Metadata age: 2 day(s)</span><br> <span>Source: zypper</span>",
            id="none-pending",
        ),
        pytest.param(
            # Null counts are unknown, never zero.
            {"updates_pending_count": None, "security_updates_pending_count": None, "updates_source": "dnf",
             "updates_metadata_age_days": None},
            '<span>Security: <span class="pill pill--serious"><span class="dot"></span>unknown</span>'
            ' <span class="muted">see Findings</span></span><br> <span>All updates: <span class="muted">unknown</span>'
            '</span><br> <span>Metadata age: <span class="muted">none cached</span></span><br> <span>Source: dnf</span>',
            id="unknown",
        ),
    ],
)
def test_dashboard_shows_pending_updates_and_their_source(tmp_path: Path, fields: dict, expected: str) -> None:
    assert _render_updates_card(tmp_path, fields) == expected


def test_dashboard_shows_no_updates_card_for_a_result_without_the_fields(tmp_path: Path) -> None:
    fixture_vars = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))[0]["vars"]
    assert "updates_source" not in fixture_vars["fixture_linux_vitals_result"]
    assert _render_updates_card(tmp_path, {}) is None
