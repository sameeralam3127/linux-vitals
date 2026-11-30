"""MkDocs hook: point links that leave docs/ at the file on GitHub.

The docs are written to read correctly on GitHub, so they link to role
READMEs, examples and .github files with relative paths such as
``../roles/vitals_scan/defaults/main.yml``. Those files are not part of the
built site, so the hook rewrites each such link to its GitHub URL on main.
Links that stay inside docs/ are left for MkDocs to resolve and validate.
"""

from __future__ import annotations

import posixpath
import re

REPO_URL = "https://github.com/sameeralam3127/linux-vitals"

# [text](target) or [text](target "title"); the target has no spaces.
_LINK = re.compile(r"(\]\()([^)\s]+)((?:\s+\"[^\"]*\")?\))")
_FENCE = re.compile(r"^(```|~~~)")


def _rewrite(target: str, page_dir: str) -> str:
    if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.IGNORECASE) or target.startswith(("#", "/")):
        return target

    path, sep, fragment = target.partition("#")
    resolved = posixpath.normpath(posixpath.join("docs", page_dir, path))
    if resolved == "docs" or resolved.startswith("docs/"):
        return target

    kind = "tree" if path.endswith("/") or "." not in posixpath.basename(resolved) else "blob"
    return f"{REPO_URL}/{kind}/main/{resolved}{sep}{fragment}"


def on_page_markdown(markdown, page, config, files):  # noqa: ARG001 -- MkDocs hook signature
    page_dir = posixpath.dirname(page.file.src_uri)
    out = []
    in_fence = False
    for line in markdown.splitlines(keepends=True):
        if _FENCE.match(line.lstrip()):
            in_fence = not in_fence
        if not in_fence:
            line = _LINK.sub(lambda m: m.group(1) + _rewrite(m.group(2), page_dir) + m.group(3), line)
        out.append(line)
    return "".join(out)
