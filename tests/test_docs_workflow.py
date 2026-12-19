#!/usr/bin/env python3
#
# tests/test_docs_workflow.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest


def test_docs_toolchain_is_materialized_from_pyproject() -> None:
    pyproject_path = Path("pyproject.toml")
    with pyproject_path.open("rb") as handle:
        pyproject = tomllib.load(handle)

    docs_dependencies = pyproject["project"]["optional-dependencies"]["docs"]
    assert "zensical==0.1.7" in docs_dependencies

    result = subprocess.run(
        [sys.executable, "tools/pyproject-deps.py", "docs"],
        check=True,
        capture_output=True,
        text=True,
    )

    assert result.stdout.splitlines() == docs_dependencies
    assert not Path("docs/requirements-docs.txt").exists()

    gitignore = Path(".gitignore").read_text(encoding="utf-8")
    assert "requirements-docs.txt" in gitignore
    assert "docs/changelog.md" in gitignore
    assert "docs/license.md" in gitignore


def test_docs_workflow_uses_one_reproducible_build_and_root_config() -> None:
    workflow = Path(".github/workflows/docs-build.yml").read_text(encoding="utf-8")

    assert "workflow_run:" in workflow
    assert "schedule:" in workflow
    assert "python3 tools/pyproject-deps.py docs > requirements-docs.txt" in workflow
    assert "cp CHANGELOG.md docs/changelog.md" in workflow
    assert "cp LICENSE docs/license.md" in workflow
    assert "zensical build --config-file zensical.toml --strict --clean" in workflow
    assert "mkdocs" not in workflow
    assert "aquasecurity/trivy-action@ed142fd0673e97e23eac54620cfb913e5ce36c25" in workflow
    # lychee v0.24+ rejects root-relative links (the site lives under /caddybuddy/) without a root dir.
    assert '--root-dir \'${{ runner.temp }}/linkcheck-root\'' in workflow
    assert 'ln -sfn "$GITHUB_WORKSPACE/site" "$RUNNER_TEMP/linkcheck-root/caddybuddy"' in workflow

    config = Path("zensical.toml").read_text(encoding="utf-8")
    assert 'docs_dir = "docs"' in config
    assert 'site_dir = "site"' in config
    assert not Path("mkdocs.yml").exists()
    assert not Path("docs/mkdocs.yml").exists()


@pytest.mark.parametrize("missing", [False, True])
def test_docs_scan_requires_each_frozen_package(tmp_path: Path, missing: bool) -> None:
    requirements = tmp_path / "requirements.txt"
    requirements.write_text("example_pkg==1.2.3\nother==2.0\n", encoding="utf-8")
    packages = [{"Name": "example-pkg", "Version": "1.2.3"}]
    if not missing:
        packages.append({"Name": "other", "Version": "2.0"})
    report = tmp_path / "report.json"
    report.write_text(
        json.dumps({"Results": [{"Class": "lang-pkgs", "Target": "requirements.txt", "Packages": packages}]}),
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, "tools/docs-scan-coverage.py", str(requirements), str(report)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == int(missing)
