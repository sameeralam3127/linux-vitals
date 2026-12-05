"""sonar-project.properties records analysis decisions, so keep them honest (#72).

An accepted finding that points at a file which has moved or been deleted
silently stops applying, or worse, starts matching something new. A decision
without a reason is just a silenced scanner. These tests fail in both cases.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
SONAR = REPO_ROOT / "sonar-project.properties"


def _properties() -> dict[str, str]:
    props = {}
    for line in SONAR.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            props[key.strip()] = value.strip()
    return props


def _criteria() -> list[str]:
    return [name.strip() for name in _properties()["sonar.issue.ignore.multicriteria"].split(",")]


def test_every_accepted_finding_points_at_files_that_exist() -> None:
    props = _properties()
    for name in _criteria():
        rule = props.get(f"sonar.issue.ignore.multicriteria.{name}.ruleKey")
        resource = props.get(f"sonar.issue.ignore.multicriteria.{name}.resourceKey")
        assert rule and resource, f"{name} needs both a ruleKey and a resourceKey"
        assert resource != "**", f"{name} must not apply to the whole repository"
        matches = list(REPO_ROOT.glob(resource)) if "*" in resource else [REPO_ROOT / resource]
        assert any(path.exists() for path in matches), (
            f"{name} points at {resource}, which matches nothing: move or delete the decision"
        )


def test_every_accepted_finding_carries_its_reason() -> None:
    # The comment block right above an entry's first line is its reason.
    lines = SONAR.read_text(encoding="utf-8").splitlines()
    for name in _criteria():
        first = next(
            i for i, line in enumerate(lines)
            if line.startswith(f"sonar.issue.ignore.multicriteria.{name}.")
        )
        above = lines[first - 1] if first else ""
        earlier_entry = re.match(r"sonar\.issue\.ignore\.multicriteria\.\w+\.", above)
        assert above.startswith("#") or earlier_entry, (
            f"{name} has no comment saying why the finding is safe"
        )


def test_the_analysis_config_is_not_shipped_in_the_collection() -> None:
    build_ignore = yaml.safe_load((REPO_ROOT / "galaxy.yml").read_text(encoding="utf-8"))["build_ignore"]

    assert "sonar-project.properties" in build_ignore
