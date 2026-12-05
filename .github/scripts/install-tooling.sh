#!/usr/bin/env bash
# Install the Python dev tooling for one ansible-core target, from a hashed
# lockfile (#74), so CI runs exactly the versions a commit reviewed.
#
#   latest  requirements/ci.txt: requirements-dev.txt locked for Python 3.13,
#           the newest core this collection is developed against. Dependabot
#           bumps it together with requirements-dev.txt.
#   floor   .github/constraints/tooling-floor.txt: the same tooling, with
#           ansible-core at .github/constraints/ansible-core-floor.txt -- the
#           minimum declared in meta/runtime.yml -- and the newest molecule
#           Python 3.10 can run (molecule 26.11 and later need 3.11).
#
# .github/scripts/lock-tooling.sh generates both. pip refuses any package
# whose hash is not in the lock, and any dependency the lock does not pin.
#
# Usable locally too, inside a virtualenv on a Python the floor supports:
#   ./.github/scripts/install-tooling.sh floor
set -euo pipefail

target="${1:-latest}"
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
floor_constraints="$repo_root/.github/constraints/ansible-core-floor.txt"
case "$target" in
  latest) lockfile="$repo_root/requirements/ci.txt" ;;
  *) lockfile="$repo_root/.github/constraints/tooling-floor.txt" ;;
esac

if [[ "$target" != "latest" && "$target" != "floor" ]]; then
  echo "usage: $0 [latest|floor]" >&2
  exit 2
fi

python -m pip install --only-binary :all: --require-hashes -r "$lockfile"

installed="$(python -c 'from ansible.release import __version__; print(__version__)')"
echo "ansible-core ${installed} installed for target '${target}'."

# A floor job that quietly resolved some other core would report the floor as
# tested when it was not. Refuse to continue rather than pass.
if [[ "$target" == "floor" ]]; then
  floor="$(sed -n 's/^ansible-core>=\([0-9]*\.[0-9]*\).*/\1/p' "$floor_constraints")"
  if [[ -z "$floor" || "$installed" != "$floor".* ]]; then
    echo "::error::Expected ansible-core ${floor:-<unparseable>}.x for the floor job, got ${installed}."
    exit 1
  fi
fi
