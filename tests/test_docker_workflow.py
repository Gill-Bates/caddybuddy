#!/usr/bin/env python3
#
# tests/test_docker_workflow.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

from __future__ import annotations

from pathlib import Path


def test_smoke_test_explicitly_rejects_caddy_binary_in_runtime_image() -> None:
    workflow = Path(".github/workflows/docker-build.yml").read_text(encoding="utf-8")
    assert "tools/smoke_image.py" in workflow
    script = Path("tools/smoke_image.py").read_text(encoding="utf-8")
    for token in ("command -v caddy", "a caddy binary must not be installed"):
        assert token in script, f"Smoke test is missing required guard: {token!r}"


def test_release_images_are_built_from_the_locked_wheels_of_the_same_run() -> None:
    workflow = Path(".github/workflows/docker-build.yml").read_text(encoding="utf-8")
    assert "name: wheels-${{ matrix.arch }}" in workflow
    assert "tools/private_wheels.py --lock uv.lock verify" in workflow
    assert "--no-cache" not in workflow
    assert "RELEASE_TOKEN: ${{ secrets.RELEASE_TOKEN }}" in workflow


def test_image_build_waits_for_the_ci_gate() -> None:
    workflow = Path(".github/workflows/docker-build.yml").read_text(encoding="utf-8")
    assert "uses: ./.github/workflows/ci.yml" in workflow
    assert "needs: [meta, registry-snapshot, lint-test]" in workflow
    gate = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "workflow_call:" in gate
    assert "ruff check" in gate
    assert "pytest" in gate


def _build_job() -> str:
    workflow = Path(".github/workflows/docker-build.yml").read_text(encoding="utf-8")
    start = workflow.index("\n  build:\n")
    return workflow[start : workflow.index("\n  create-manifest:\n")]


def test_trivy_scans_the_recorded_image_with_a_complete_report() -> None:
    build = _build_job()
    assert "image-ref: ${{ steps.image.outputs.image_id }}" in build
    assert "TRIVY_IGNOREFILE: /dev/null" in build
    for filtered in ("severity:", "ignore-unfixed", "trivyignores", "exit-code"):
        assert filtered not in build, f"the scan must stay unfiltered: {filtered}"
    assert "tools/trivy_report.py status" in build
    assert "--fail-on-findings true" in build
    assert "trivy-${{ matrix.arch }}.json" in build


def test_trivy_report_is_uploaded_even_when_the_gate_fails() -> None:
    build = _build_job()
    step = build[build.index("name: Upload Trivy findings") :]
    assert step.split("uses:", 1)[0].count("if: always()") == 1


def test_push_rechecks_the_scanned_image_and_records_the_push_digest() -> None:
    build = _build_job()
    assert (
        'release_publish.py push --ref "${IMAGE_NAME}:${VERSION}-${ARCH}" --expect-id "$IMAGE_ID"'
        in build
    )
    assert "imagetools inspect" not in build
    assert "run: docker push" not in build
    order = [
        build.index(n)
        for n in (
            "name: Evaluate Trivy report",
            "name: Log in to Docker Hub",
            "name: Push arch-specific image",
            "name: Log out of Docker Hub",
        )
    ]
    assert order == sorted(order)


def _job(name: str, workflow: str = "docker-build.yml") -> str:
    text = Path(f".github/workflows/{workflow}").read_text(encoding="utf-8")
    start = text.index(f"\n  {name}:\n")
    rest = text[start + 1 :]
    nxt = [
        rest.find(f"\n  {n}:\n")
        for n in (
            "build",
            "create-manifest",
            "attest",
            "cleanup-arch-tags",
            "cleanup-dockerhub-tags",
            "create-release",
            "prune-replaced",
        )
    ]
    ends = [i for i in nxt if i > 0]
    return rest[: min(ends)] if ends else rest


def test_only_the_attest_job_holds_attestation_scopes_and_attests_the_index_digest() -> (
    None
):
    text = Path(".github/workflows/docker-build.yml").read_text(encoding="utf-8")
    assert text.count("id-token: write") == 1
    assert text.count("attestations: write") == 1
    attest = _job("attest")
    assert "id-token: write" in attest
    assert "needs.create-manifest.outputs.index_digest" in attest
    assert "subject-digest: ${{ env.INDEX_DIGEST }}" in attest
    for later in ("cleanup-dockerhub-tags", "create-release"):
        assert "attest" in _job(later).split("steps:", 1)[0]


def test_the_index_is_assembled_from_digest_files_and_verified_before_any_tag_moves() -> (
    None
):
    manifest = _job("create-manifest")
    order = [
        manifest.index(n)
        for n in (
            "release_publish.py assemble",
            "name: Log in to registry",
            "release_publish.py publish",
            "release_publish.py latest",
            "name: Log out of registry",
        )
    ]
    assert order == sorted(order)
    assert "imagetools" not in manifest


def test_no_workflow_run_body_interpolates_expressions() -> None:
    import re

    name = "docker-build.yml"
    text = Path(f".github/workflows/{name}").read_text(encoding="utf-8")
    for body in re.findall(r"\n\s+run: (?:\|\n((?:\s{10,}.*\n)+)|(.*)\n)", text):
        assert "${{" not in "".join(body), name


def test_ci_gate_runs_the_standalone_node_tests() -> None:
    gate = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    node_job = gate.split("\n  node-tests:\n", 1)[1].split("\n  wheels:\n", 1)[0]
    assert "needs:" not in node_job.split("steps:", 1)[0]
    assert "run: node --test tests/*.mjs" in node_job


def test_ci_supersedes_only_branch_and_pull_request_runs() -> None:
    gate = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    concurrency = gate.split("\nconcurrency:\n", 1)[1].split("\njobs:\n", 1)[0]
    superseding = (
        "github.event_name == 'pull_request' || "
        "(github.event_name == 'push' && github.ref_type == 'branch')"
    )
    assert "ci-source-${{ github.workflow }}-${{ github.event_name }}-" in concurrency
    assert f"({superseding}) && github.ref || github.run_id" in concurrency
    assert f"cancel-in-progress: ${{{{ {superseding} }}}}" in concurrency
