#!/usr/bin/env python3
#
# tools/docs-scan-coverage.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Verify that Trivy inventoried every frozen documentation dependency."""

import json
import re
import sys
from pathlib import Path


def normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def check(requirements: Path, report: Path) -> None:
    expected = set()
    for line in requirements.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9_.-]*)==([^\s;]+)", line)
        if not match:
            raise ValueError(f"Unsupported frozen requirement: {line!r}")
        expected.add((normalized(match[1]), match[2]))
    if not expected:
        raise ValueError("Documentation requirements are empty")
    data = json.loads(report.read_text(encoding="utf-8"))
    results = data.get("Results", [])
    packages = {
        (normalized(package["Name"]), package["Version"])
        for result in results
        if result.get("Class") == "lang-pkgs" and Path(result.get("Target", "")).name == "requirements.txt"
        for package in result.get("Packages", [])
    }
    missing = expected - packages
    if missing:
        raise ValueError(f"Trivy did not inventory frozen packages: {sorted(missing)}")


if __name__ == "__main__":
    try:
        check(Path(sys.argv[1]), Path(sys.argv[2]))
    except (IndexError, KeyError, TypeError, OSError, ValueError) as error:
        print(f"ERROR: Documentation scan coverage: {error}", file=sys.stderr)
        sys.exit(1)
    print("INFO: Trivy inventoried all frozen documentation dependencies")
