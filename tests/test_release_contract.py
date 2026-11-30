"""Release bookkeeping that must hold before a collection is published.

A wrong version, a published tarball carrying test scaffolding, or a release
that skips the distro matrix all reach users directly, so these are checked on
every pull request.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"


def _load_yaml(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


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
