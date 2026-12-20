# The image .github/scripts/pr-sandbox.sh runs a pull request in.
#
# It is built from the BASE branch's requirement files -- never the pull
# request's -- so installing it runs no contributor code. The pull request's
# tree is mounted read-only only when the container starts, with no network.
#
# Build context: a `git archive` of the base ref (see pr-sandbox.sh), not the
# working tree. The base image is pinned by digest; Dependabot keeps it current.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

# ansible-lint uses git to find the project root.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY requirements-dev.txt requirements.yml /opt/tooling/
COPY requirements /opt/tooling/requirements
COPY molecule/collections.yml /opt/tooling/molecule/collections.yml
COPY .github/scripts/install-tooling.sh .github/scripts/install-collections.sh /opt/tooling/.github/scripts/
COPY .github/constraints /opt/tooling/.github/constraints

WORKDIR /opt/tooling
RUN ./.github/scripts/install-tooling.sh latest

# Collections go to the sandbox user's ~/.ansible/collections: the
# repository's ansible.cfg lists it, and so does the hermetic collection path
# tests/test_notification_delivery.py builds (it leaves out system paths).
RUN useradd --create-home --uid 1000 sandbox
USER sandbox
RUN ANSIBLE_COLLECTIONS_PATH=/home/sandbox/.ansible/collections \
    ./.github/scripts/install-collections.sh latest
WORKDIR /home/sandbox
