#!/usr/bin/env python3
"""Regenerate requirements-git.yml from requirements.yml (run by pre-commit).

requirements-git.yml is the CI fallback for when Ansible Galaxy is down: the
same pinned versions, installed from GitHub tags.

Assumes collections live at github.com/ansible-collections/<namespace.name>
and roles are geerlingguy.<x> -> github.com/geerlingguy/ansible-role-<x>.
"""

import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

HEADER = """\
---
# GENERATED from requirements.yml by bin/sync_requirements_git.py (pre-commit).
# Do not edit by hand. CI fallback for when Ansible Galaxy is down: installs
# the same pinned versions from GitHub tags. Collections must be installed
# with --no-deps (Galaxy would be needed to resolve them).
"""


def validate(req: object) -> list[str]:
    """Return problems that would make the GitHub fallback unusable."""
    if not isinstance(req, dict):
        return ["requirements.yml must be a mapping"]
    errors = []
    for section in ("collections", "roles"):
        entries = req.get(section)
        if not isinstance(entries, list):
            errors.append(f"missing or non-list '{section}:' section")
            continue
        for e in entries:
            if not isinstance(e, dict) or "name" not in e:
                errors.append(f"{section}: entry must be a mapping with a name: {e!r}")
            elif not re.fullmatch(r"\d+\.\d+\.\d+", str(e.get("version", ""))):
                errors.append(
                    f"{section}: {e['name']} needs an exact X.Y.Z version, got {e.get('version')!r}"
                )
    return errors


def main() -> int:
    """Write requirements-git.yml; return a process exit code."""
    req = yaml.safe_load((ROOT / "requirements.yml").read_text())
    if errors := validate(req):
        print("\n".join(f"sync_requirements_git: {e}" for e in errors), file=sys.stderr)
        return 1
    out = [HEADER, "collections:\n"]
    for c in req["collections"]:
        out.append(
            f"  - name: https://github.com/ansible-collections/{c['name']}.git\n"
            f"    type: git\n"
            f'    version: "{c["version"]}"\n'
        )
    out.append("roles:\n")
    for r in req["roles"]:
        owner, _, short = r["name"].partition(".")
        if owner != "geerlingguy":
            print(f"no GitHub mapping for role {r['name']}: edit {__file__}", file=sys.stderr)
            return 1
        out.append(
            f"  - name: {r['name']}\n"
            f"    src: https://github.com/geerlingguy/ansible-role-{short}\n"
            f"    scm: git\n"
            f'    version: "{r["version"]}"\n'
        )
    (ROOT / "requirements-git.yml").write_text("".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
