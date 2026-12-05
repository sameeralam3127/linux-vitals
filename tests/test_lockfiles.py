"""CI installs its tooling from hashed lockfiles (#74).

requirements-dev.txt and requirements-docs.txt keep loose minimum versions for
contributors. CI, Molecule, the release build and the Galaxy publish job
install from lockfiles that pin every package to one version and its hashes,
so what runs is what a commit reviewed. .github/scripts/lock-tooling.sh
generates them.

These tests keep that true without network access: every CI install goes
through a lock with --require-hashes, every lock pins and hashes everything,
and each lock still satisfies the file it was generated from. When Dependabot
raises a minimum in requirements-dev.txt without the lock, the last of these
fails, and rerunning the script fixes it.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name

REPO_ROOT = Path(__file__).resolve().parent.parent
CI_LOCK = REPO_ROOT / "requirements" / "ci.txt"
PUBLISH_LOCK = REPO_ROOT / "requirements" / "publish.txt"
DOCS_LOCK = REPO_ROOT / "requirements" / "docs.txt"
FLOOR_LOCK = REPO_ROOT / ".github" / "constraints" / "tooling-floor.txt"
FLOOR_CONSTRAINT = REPO_ROOT / ".github" / "constraints" / "ansible-core-floor.txt"
LOCKS = (CI_LOCK, PUBLISH_LOCK, DOCS_LOCK, FLOOR_LOCK)


def _requirements(path: Path) -> list[Requirement]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Requirement(line.split("#")[0].strip()) for line in lines
            if line.split("#")[0].strip() and not line.lstrip().startswith("-")]


def _pins(lock: Path) -> dict[str, str]:
    """name -> pinned version; asserts every entry is pinned and hashed."""
    text = lock.read_text(encoding="utf-8")
    entries = re.split(r"(?m)^(?=[A-Za-z0-9])", text)
    pins = {}
    for entry in entries:
        head = entry.split("\\", 1)[0].strip()
        if not head or head.startswith("#"):
            continue
        name, sep, version = head.partition("==")
        assert sep and version, f"{lock.name}: {head!r} is not pinned with =="
        assert "--hash=sha256:" in entry, f"{lock.name}: {name} has no hash"
        pins[canonicalize_name(name.split("[")[0].split(";")[0].strip())] = version.split(";")[0].strip()
    assert pins, f"{lock.name} pins nothing"
    return pins


def _installs() -> list[tuple[str, str]]:
    paths = [*(REPO_ROOT / ".github" / "workflows").glob("*.yml"),
             *(REPO_ROOT / ".github" / "scripts").glob("*.sh")]
    found = []
    for path in paths:
        content = path.read_text(encoding="utf-8").replace("\\\n", " ")
        for line in content.splitlines():
            if "pip install" in line and not line.lstrip().startswith("#"):
                found.append((path.relative_to(REPO_ROOT).as_posix(), line.strip()))
    return found


@pytest.mark.parametrize("lock", LOCKS, ids=lambda path: path.name)
def test_every_lock_pins_and_hashes_every_package(lock: Path) -> None:
    _pins(lock)


def test_every_ci_install_is_from_a_lock_with_hashes() -> None:
    allowed = {"requirements/ci.txt", "requirements/publish.txt", "requirements/docs.txt", '"$lockfile"'}
    installs = _installs()
    assert installs, "found no pip install in the workflows or scripts"
    for path, line in installs:
        assert "--require-hashes" in line, f"{path}: installs without --require-hashes: {line}"
        targets = re.findall(r"-r\s+(\S+)", line)
        assert targets and set(targets) <= allowed, f"{path}: installs from something other than a lock: {line}"
        # Nothing but the lock: once the flags and `-r <lock>` are removed,
        # no package name or extra option may be left.
        rest = line.split("pip install", 1)[1]
        rest = re.sub(r"-r\s+\S+|--only-binary\s+:all:|--require-hashes", " ", rest)
        assert not rest.split(), f"{path}: installs more than the lock ({rest.split()}): {line}"


def test_install_tooling_picks_the_right_lock_per_target() -> None:
    script = (REPO_ROOT / ".github" / "scripts" / "install-tooling.sh").read_text(encoding="utf-8")

    assert 'latest) lockfile="$repo_root/requirements/ci.txt"' in script
    assert 'lockfile="$repo_root/.github/constraints/tooling-floor.txt"' in script


@pytest.mark.parametrize(
    ("lock", "source"),
    [(CI_LOCK, "requirements-dev.txt"), (DOCS_LOCK, "requirements-docs.txt")],
    ids=["ci", "docs"],
)
def test_a_lock_satisfies_the_file_it_was_generated_from(lock: Path, source: str) -> None:
    pins = _pins(lock)
    for requirement in _requirements(REPO_ROOT / source):
        name = canonicalize_name(requirement.name)
        assert name in pins, f"{lock.name} does not lock {name}; rerun .github/scripts/lock-tooling.sh"
        assert requirement.specifier.contains(pins[name], prereleases=True), (
            f"{lock.name} pins {name}=={pins[name]}, outside {source}'s {requirement.specifier}; "
            "rerun .github/scripts/lock-tooling.sh"
        )


def test_the_publish_lock_installs_ansible_core_alone_at_the_ci_version() -> None:
    publish = _pins(PUBLISH_LOCK)
    ci = _pins(CI_LOCK)

    assert publish["ansible-core"] == ci["ansible-core"]
    # Its other pins are ansible-core's own dependencies, at the CI versions:
    # nothing in the job that holds the Galaxy key comes from anywhere else.
    assert {name: ci.get(name) for name in publish} == publish
    assert not {"pytest", "ansible-lint", "molecule"} & set(publish)


def test_the_floor_lock_is_at_the_floor() -> None:
    floor = _pins(FLOOR_LOCK)
    [constraint] = _requirements(FLOOR_CONSTRAINT)

    assert SpecifierSet(str(constraint.specifier)).contains(floor["ansible-core"])
    for requirement in _requirements(REPO_ROOT / "requirements-dev.txt"):
        name = canonicalize_name(requirement.name)
        assert name in floor, f"the floor lock does not install {name}"
        if name not in {"ansible-core", "molecule"}:
            assert requirement.specifier.contains(floor[name], prereleases=True), (
                f"tooling-floor.txt pins {name}=={floor[name]}, outside requirements-dev.txt's "
                f"{requirement.specifier}; rerun .github/scripts/lock-tooling.sh"
            )


def test_dependabot_reads_the_ci_locks_but_not_the_floor() -> None:
    config = yaml.safe_load((REPO_ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    pip = [update for update in config["updates"] if update["package-ecosystem"] == "pip"]

    # The root entry covers requirements/ as well. Nothing reads
    # .github/constraints/, where Dependabot would raise ansible-core past the
    # floor.
    assert [update.get("directory") for update in pip] == ["/"]
    assert all("directories" not in update for update in pip)
