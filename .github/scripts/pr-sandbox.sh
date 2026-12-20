#!/usr/bin/env bash
# Run a pull request's checks in a throwaway container with no network, no
# secrets, no home directory, no SSH agent and no Docker socket.
#
#   .github/scripts/pr-sandbox.sh [options] PR_NUMBER [-- COMMAND...]
#
# With no COMMAND it runs what ci.yml runs: the syntax check, ansible-lint and
# pytest, on the latest ansible-core. CI already runs every pull request this
# way; use this when you need to poke at one by hand.
#
# Options:
#   --reviewed     run even though the pull request changes a path listed in
#                  .github/sensitive-paths.txt -- say so only after reading
#                  those files
#   --shell        open a shell in the sandbox instead of running the checks
#   --base REF     the trusted ref the image and the path list come from
#                  (default: main, freshly fetched from the remote)
#   --remote NAME  the remote to fetch from (default: origin)
#
# Run it from your own checkout of main, never from a pull request branch. It
# compares itself with the base ref's copy and refuses to run if they differ.
#
# What it does:
#   1. Fetches the pull request's head into a temporary ref. Nothing is checked
#      out, so your working tree -- .env, inventory, reports -- is untouched.
#   2. Lists the changed files that match the base's sensitive-paths list, and
#      stops unless --reviewed is given.
#   3. Builds (once per dependency set) an image from the BASE ref's
#      requirement files, so installing it runs no contributor code.
#   4. Exports the pull request's tree to a temporary directory and mounts it
#      read-only into a container started with --network none and every
#      capability dropped. The checks run on a copy inside the container.
#   5. Deletes the temporary directory and ref on exit.
#
# Not covered: Molecule (it needs the Docker socket, which would hand the pull
# request your Docker host). Add the `run-molecule` label instead; CI runs it.
set -euo pipefail

die() {
  echo "pr-sandbox: $*" >&2
  exit 2
}

usage() {
  sed -n '2,/^set -euo/{/^set -euo/d;s/^# \{0,1\}//;p;}' "${BASH_SOURCE[0]}"
}

reviewed=0
shell=0
base=""
remote="origin"
pr=""
cmd=()

while (($#)); do
  case "$1" in
    --reviewed) reviewed=1 ;;
    --shell) shell=1 ;;
    --base)
      [[ $# -ge 2 ]] || die "--base needs a ref"
      base="$2"
      shift
      ;;
    --remote)
      [[ $# -ge 2 ]] || die "--remote needs a name"
      remote="$2"
      shift
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    --)
      shift
      cmd=("$@")
      break
      ;;
    -*) die "unknown option: $1" ;;
    *)
      [[ -z "$pr" ]] || die "give one pull request number"
      pr="$1"
      ;;
  esac
  shift
done

if [[ ! "$pr" =~ ^[0-9]+$ ]]; then
  usage >&2
  exit 2
fi

self="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"
repo="$(git -C "$(dirname "$self")" rev-parse --show-toplevel)"
cd "$repo"

command -v docker >/dev/null 2>&1 || die "docker is not installed"
docker info >/dev/null 2>&1 || die "the Docker daemon is not running"

if [[ -z "$base" ]]; then
  git fetch --quiet --no-tags "$remote" "+refs/heads/main:refs/remotes/$remote/main"
  base="$remote/main"
fi
base_sha="$(git rev-parse --verify --quiet "$base^{commit}")" || die "unknown base ref: $base"

# A pull request can edit this script too. Only the base's copy is trusted.
self_rel=".github/scripts/pr-sandbox.sh"
if ! git show "$base_sha:$self_rel" 2>/dev/null | cmp -s - "$self"; then
  die "$self_rel differs from the copy on $base. Run it from a checkout of main, or pass --base <ref you trust>."
fi

pr_ref="refs/sandbox/pr-$pr"
work="$(mktemp -d "${TMPDIR:-/tmp}/linux-vitals-pr-$pr.XXXXXX")"
cleanup() {
  rm -rf "$work"
  git update-ref -d "$pr_ref" 2>/dev/null || true
}
trap cleanup EXIT

git fetch --quiet --no-tags "$remote" "+refs/pull/$pr/head:$pr_ref" ||
  die "could not fetch pull request #$pr from $remote"
pr_sha="$(git rev-parse "$pr_ref")"
fork_point="$(git merge-base "$base_sha" "$pr_sha")" ||
  die "pull request #$pr shares no history with $base"

echo "Pull request #$pr at ${pr_sha:0:12}; trusted base $base at ${base_sha:0:12}."

# --- 2. Sensitive paths, judged by the base's list -------------------------
patterns="$(git show "$base_sha:.github/sensitive-paths.txt" 2>/dev/null |
  grep -Ev '^[[:space:]]*(#|$)')" || die "$base has no .github/sensitive-paths.txt"
sensitive="$(git diff --name-only --no-renames "$fork_point" "$pr_sha" |
  grep -E -f <(printf '%s\n' "$patterns") || true)"

if [[ -n "$sensitive" ]]; then
  echo
  echo "It changes files that run code outside the tests themselves:"
  while IFS= read -r path; do
    echo "  $path"
  done <<<"$sensitive"
  echo
  echo "Read those changes first:"
  echo "  git diff ${fork_point:0:12} ${pr_sha:0:12} -- <path>"
  if ((!reviewed)); then
    echo "then run this again with --reviewed."
    exit 3
  fi
  if grep -Eq '(^|/)requirements[^/]*\.(txt|yml)$|^requirements/|^molecule/collections\.yml$' <<<"$sensitive"; then
    echo "Note: the sandbox has $base's dependencies, not this pull request's. CI installs the new ones."
  fi
  echo
fi

# --- 3. The image, from the base's requirement files only -------------------
inputs=(
  requirements-dev.txt
  requirements.yml
  requirements
  molecule/collections.yml
  .github/scripts/install-tooling.sh
  .github/scripts/install-collections.sh
  .github/constraints
  .github/sandbox/Dockerfile
)
digest="$(git ls-tree -r "$base_sha" -- "${inputs[@]}" | git hash-object --stdin)"
image="linux-vitals-sandbox:${digest:0:12}"
if ! docker image inspect "$image" >/dev/null 2>&1; then
  echo "Building $image from $base's requirements (once per dependency set)..."
  git archive --format=tar "$base_sha" -- "${inputs[@]}" |
    docker build --file .github/sandbox/Dockerfile --tag "$image" -
fi

# --- 4. Run on a read-only export of the pull request ----------------------
mkdir "$work/src"
git archive --format=tar "$pr_sha" | tar -x -C "$work/src"

# The container copies the read-only tree somewhere writable, then sets it up
# the way ci.yml does: a git index for ansible-lint, and the collection symlink.
# shellcheck disable=SC2016  # expanded inside the container, not here
prelude='set -eu
mkdir -p "$HOME/work"
cp -a /src/. "$HOME/work"
cd "$HOME/work"
git init -q && git add -A
mkdir -p .dev-collections/ansible_collections/sameeralam3127
ln -sfn "$PWD" .dev-collections/ansible_collections/sameeralam3127/linux_vitals
export ANSIBLE_LOCAL_TEMP=.ansible/tmp ANSIBLE_REMOTE_TEMP=.ansible/tmp ANSIBLE_HOME=.ansible
exec "$@"'

checks='set -eu
ansible-playbook playbooks/healthcheck.yml --syntax-check
ansible-playbook playbooks/baseline.yml --syntax-check
ansible-playbook playbooks/postcheck.yml --syntax-check
ansible-lint --offline roles/ playbooks/ molecule/ demo/
pytest -q -n auto --dist loadfile'

if ((shell)); then
  run=(bash)
elif ((${#cmd[@]})); then
  run=("${cmd[@]}")
else
  run=(bash -c "$checks")
fi

tty=()
if [[ -t 0 && -t 1 ]]; then
  tty=(--tty)
fi

echo "Running in a sandbox: no network, no capabilities, read-only source."
docker run --rm --interactive ${tty[@]+"${tty[@]}"} \
  --network none \
  --cap-drop ALL \
  --security-opt no-new-privileges \
  --pids-limit 2048 \
  --hostname sandbox \
  --mount "type=bind,source=$work/src,target=/src,readonly" \
  "$image" bash -c "$prelude" sandbox "${run[@]}"
