"""Release bookkeeping that must hold before a collection is published.

A wrong version, a published tarball carrying test scaffolding, or a release
that skips the distro matrix all reach users directly, so these are checked on
every pull request.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"


def _load_yaml(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _github_release_job() -> dict:
    return _load_yaml(RELEASE_WORKFLOW)["jobs"]["github-release"]


def _step_index(steps: list[dict], predicate) -> int:
    matches = [i for i, step in enumerate(steps) if predicate(step)]
    assert len(matches) == 1, f"expected exactly one matching step, found {len(matches)}"
    return matches[0]


def _run_notes_step(version: str, tmp_path: Path) -> subprocess.CompletedProcess:
    """Run the workflow's own notes step, so the test cannot drift from it."""
    steps = _github_release_job()["steps"]
    script = steps[_step_index(steps, lambda s: s.get("id") == "notes")]["run"]
    shutil.copy(REPO_ROOT / "CHANGELOG.md", tmp_path / "CHANGELOG.md")
    env = {
        **os.environ,
        "VERSION": version,
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_OUTPUT": str(tmp_path / "github_output"),
    }
    # GitHub runs `run:` with `bash -e`.
    return subprocess.run(
        ["bash", "-e", "-c", script], cwd=tmp_path, env=env,
        capture_output=True, text=True, check=False,
    )


def test_release_waits_for_the_molecule_scenarios() -> None:
    needs = _load_yaml(RELEASE_WORKFLOW)["jobs"]["publish"]["needs"]

    assert "molecule" in ([needs] if isinstance(needs, str) else needs)


def test_galaxy_version_matches_changelog_latest_entry() -> None:
    version = _load_yaml(REPO_ROOT / "galaxy.yml")["version"]
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

    # "[Unreleased]" collects entries between releases; publishing moves them
    # under a version heading, so only the newest released heading must agree.
    headings = re.findall(r"^## \[([^\]]+)\]", changelog, re.MULTILINE)
    released = [h for h in headings if h.lower() != "unreleased"]
    assert released, "CHANGELOG.md has no released version headings"
    assert version == released[0], (
        f"galaxy.yml is {version} but the newest released CHANGELOG entry is {released[0]}"
    )


def test_galaxy_build_ignore_excludes_test_scaffolding() -> None:
    build_ignore = _load_yaml(REPO_ROOT / "galaxy.yml")["build_ignore"]

    assert "molecule" in build_ignore
    assert "tests" in build_ignore


def test_github_release_follows_the_galaxy_publish_on_tags_only() -> None:
    job = _github_release_job()

    assert job["needs"] in ("publish", ["publish"])
    assert job["if"] == "startsWith(github.ref, 'refs/tags/v')"


def test_only_the_github_release_job_gets_write_scopes() -> None:
    workflow = _load_yaml(RELEASE_WORKFLOW)

    assert workflow["permissions"] == {"contents": "read"}
    assert _github_release_job()["permissions"] == {
        "contents": "write",
        "id-token": "write",
        "attestations": "write",
    }
    for name, job in workflow["jobs"].items():
        if name != "github-release":
            assert "permissions" not in job, f"{name} must keep the read-only default"


def test_github_release_attests_and_attaches_the_tarball_and_checksums() -> None:
    steps = _github_release_job()["steps"]
    for step in steps:
        if "uses" in step:
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"]), (
                f"{step['uses']} must be pinned to a commit SHA"
            )

    galaxy = _step_index(steps, lambda s: s.get("name") == "Check the tarball is the one Galaxy serves")
    sums = _step_index(steps, lambda s: "> SHA256SUMS" in s.get("run", ""))
    attest = _step_index(
        steps, lambda s: s.get("uses", "").startswith("actions/attest-build-provenance@")
    )
    release = _step_index(steps, lambda s: "gh release create" in s.get("run", ""))

    assert steps[attest]["with"]["subject-path"].endswith(".tar.gz")
    script = steps[release]["run"]
    for flag in ("--verify-tag", "--notes-file", "SHA256SUMS", ".tar.gz"):
        assert flag in script, f"gh release create lost {flag}"
    # Nothing is published until the tarball is known to be Galaxy's and is attested.
    assert galaxy < attest < release and sums < release


def test_release_notes_are_the_changelog_section_for_the_version(tmp_path: Path) -> None:
    version = _load_yaml(REPO_ROOT / "galaxy.yml")["version"]
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    expected = re.search(
        rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)",
        changelog, re.MULTILINE | re.DOTALL,
    ).group(1)

    result = _run_notes_step(version, tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr
    notes = (tmp_path / "release-notes.md").read_text(encoding="utf-8")
    assert notes.strip() and notes == expected
    assert f"path={tmp_path / 'release-notes.md'}" in (tmp_path / "github_output").read_text()


@pytest.mark.parametrize("version", ["9.9.9", "2.2"])
def test_release_notes_step_fails_without_a_matching_section(
    version: str, tmp_path: Path
) -> None:
    # "2.2" must not match "## [2.2.0]".
    result = _run_notes_step(version, tmp_path)

    assert result.returncode != 0
    assert f"no '## [{version}]' section" in result.stdout
