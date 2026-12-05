"""Guardrails against a malicious pull request.

Two properties, each of which a well-meant edit could quietly undo:

- The Galaxy key is readable by one job only: the `publish` job, in the
  protected `galaxy` environment, which runs no repository code. A dependency
  installed in the same job as the key could read it from a later step.
- .github/sensitive-paths.txt flags the files that run code on a reviewer's
  machine without being a test (pytest/Ansible/MkDocs config, plugins,
  dependency lists, editor and agent config), and both readers take it from
  the base commit so a pull request cannot unflag itself.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
SENSITIVE_PATHS = REPO_ROOT / ".github" / "sensitive-paths.txt"


def _workflow(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _patterns() -> list[re.Pattern[str]]:
    lines = SENSITIVE_PATHS.read_text(encoding="utf-8").splitlines()
    return [re.compile(line) for line in lines if line.strip() and not line.lstrip().startswith("#")]


def _flagged(path: str) -> bool:
    return any(pattern.search(path) for pattern in _patterns())


def test_only_the_publish_job_can_read_the_galaxy_key() -> None:
    for path in WORKFLOWS.glob("*.yml"):
        for name, job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].items():
            if "secrets.API_KEY" in yaml.safe_dump(job):
                assert (path.name, name) == ("release.yml", "publish"), (
                    f"{path.name}:{name} reads the Galaxy key; only release.yml:publish may"
                )


def test_the_publish_job_is_protected_and_runs_no_repository_code() -> None:
    job = _workflow("release.yml")["jobs"]["publish"]
    runs = " ".join(step.get("run", "") for step in job["steps"])

    assert job["environment"] == "galaxy"
    assert "build" in job["needs"]
    for tool in ("-r requirements-dev.txt", "pytest", "ansible-lint", "install-"):
        assert tool not in runs, f"publish runs {tool!r}; repository code belongs in the build job"
    checkouts = [step for step in job["steps"] if "actions/checkout" in step.get("uses", "")]
    assert all(step["with"].get("sparse-checkout") == "requirements/publish.txt" for step in checkouts)


@pytest.mark.parametrize(
    "path",
    [
        "conftest.py",
        "tests/conftest.py",
        "pytest.ini",
        "ansible.cfg",
        ".ansible-lint",
        "plugins/modules/linux_vitals_cert_facts.py",
        "roles/vitals_scan/filter_plugins/evil.py",
        "requirements-dev.txt",
        "requirements/ci.txt",
        "molecule/requirements.yml",
        "molecule/resources/create.yml",
        "mkdocs.yml",
        ".pre-commit-config.yaml",
        ".github/workflows/ci.yml",
        ".github/sensitive-paths.txt",
        ".claude/settings.json",
        ".vscode/tasks.json",
        ".envrc",
        "demo/run.sh",
    ],
)
def test_code_that_runs_outside_the_tests_is_flagged(path: str) -> None:
    assert _flagged(path)


@pytest.mark.parametrize("path", ["tests/test_paging.py", "roles/vitals_scan/tasks/main.yml", "docs/runbook.md"])
def test_ordinary_changes_are_not_flagged(path: str) -> None:
    # Flag everything and the warning stops being read.
    assert not _flagged(path)


def test_ci_reads_the_list_from_the_base_commit() -> None:
    job = _workflow("ci.yml")["jobs"]["sensitive-paths"]
    runs = " ".join(step.get("run", "") for step in job["steps"])

    assert "git show HEAD^1:.github/sensitive-paths.txt" in runs
    assert "sensitive-paths" not in str(_workflow("ci.yml")["jobs"]["validate"]["needs"]), (
        "the flag is advisory; it must not gate merging"
    )
