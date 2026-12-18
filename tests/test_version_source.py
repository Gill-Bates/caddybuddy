#!/usr/bin/env python3
#
# tests/test_version_source.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
#

"""pyproject.toml is the single source of truth for the release version.

A regression that reintroduced a second version file, or fell back to "dev",
would ship mislabelled images.
"""

import tomllib
import unittest
from pathlib import Path

from packaging.requirements import Requirement

from app.utils import version as version_module

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _pyproject() -> dict:
    with (PROJECT_ROOT / "pyproject.toml").open("rb") as handle:
        return tomllib.load(handle)


class VersionSourceTests(unittest.TestCase):
    def test_get_version_matches_pyproject(self) -> None:
        version_module.get_version.cache_clear()
        self.assertEqual(version_module.get_version(), _pyproject()["project"]["version"])

    def test_version_is_release_shaped(self) -> None:
        # Same grammar the release workflow enforces before it moves 'latest'.
        version = _pyproject()["project"]["version"]
        self.assertRegex(version, r"^\d+\.\d+(\.\d+)?(-[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?$")

    def test_the_replaced_files_are_gone(self) -> None:
        # A committed constraints file would be a second resolution next to uv.lock.
        for stale in ("VERSION", "requirements.txt", "constraints.txt"):
            with self.subTest(stale=stale):
                self.assertFalse(
                    (PROJECT_ROOT / stale).exists(),
                    f"{stale} is back; pyproject.toml must stay the only manifest",
                )

    def test_docs_extra_carries_the_zensical_toolchain(self) -> None:
        extras = _pyproject()["project"]["optional-dependencies"]
        names = {req.split("==")[0].split(">=")[0].strip() for req in extras["docs"]}
        self.assertIn("zensical", names)

    def test_every_direct_dependency_is_pinned_exactly(self) -> None:
        # uv.lock resolves the transitive set; the direct pins keep the manifest and the
        # lock in step, and gillbates-* packages are pinned by their release tag.
        for requirement in _pyproject()["project"]["dependencies"]:
            with self.subTest(dependency=requirement):
                parsed = Requirement(requirement)
                if parsed.url is not None:
                    self.assertRegex(parsed.url, r"@gillbates-[a-z-]+-v\d+\.\d+\.\d+#subdirectory=")
                    continue
                self.assertEqual([spec.operator for spec in parsed.specifier], ["=="])
                self.assertNotIn("*", str(parsed.specifier))

    def test_runtime_dependencies_cover_the_web_stack(self) -> None:
        names = {
            req.split("==")[0].split(">=")[0].split("[")[0].strip()
            for req in _pyproject()["project"]["dependencies"]
        }
        for required in ("fastapi", "uvicorn", "jinja2", "sqlalchemy"):
            with self.subTest(dependency=required):
                self.assertIn(required, names)


if __name__ == "__main__":
    unittest.main()
