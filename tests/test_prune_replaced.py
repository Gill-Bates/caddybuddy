#!/usr/bin/env python3
#
# tests/test_prune_replaced.py
# Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
# SPDX-License-Identifier: MPL-2.0
#

"""Replaced-object pruning of tools/prune_replaced.py: never delete what a tag still reaches."""

import http.client
from unittest import mock

import prune_replaced as pr
import pytest


def digest(char):
    return "sha256:" + char * 64


class FakeRegistry:
    def __init__(self, tags, delete_status=202):
        self.tags = tags
        self.delete_status = delete_status
        self.deleted = []

    def list_tags(self):
        return list(self.tags)

    def manifest(self, reference):
        index, children = self.tags[reference]
        return 200, index, {"manifests": [{"digest": child} for child in children]}

    def delete(self, value):
        self.deleted.append(value)
        return self.delete_status


def test_replaced_index_and_children_are_deleted_current_ones_kept():
    old_index, old_child, new_index, new_child, shared = (digest(c) for c in "abcde")
    registry = FakeRegistry({"1.0.0": (new_index, [new_child, shared])})
    deleted, kept = pr.prune(registry, [old_index, old_child, shared, new_index])
    assert deleted == [old_index, old_child]
    assert kept == [shared, new_index]
    assert registry.deleted == [old_index, old_child]


def test_already_gone_counts_as_deleted_other_errors_fail():
    gone = digest("a")
    deleted, _ = pr.prune(FakeRegistry({}, delete_status=404), [gone])
    assert deleted == [gone]
    with pytest.raises(pr.ToolError, match="403"):
        pr.prune(FakeRegistry({}, delete_status=403), [gone])


def test_invalid_digest_deletes_nothing():
    registry = FakeRegistry({})
    with pytest.raises(pr.ToolError, match="invalid digest"):
        pr.prune(registry, [digest("a"), "latest"])
    assert registry.deleted == []


def test_unreadable_tag_deletes_nothing():
    registry = FakeRegistry({"1.0.0": (digest("b"), [])})
    registry.manifest = lambda reference: (500, "", None)
    with pytest.raises(pr.ToolError, match="cannot read tag"):
        pr.prune(registry, [digest("a")])
    assert registry.deleted == []


def test_transport_failures_become_tool_errors_and_close_the_connection(monkeypatch):
    broken = mock.Mock()
    broken.request.side_effect = http.client.IncompleteRead(b"")
    monkeypatch.setattr(pr.http.client, "HTTPSConnection", lambda *a, **k: broken)
    monkeypatch.setenv("DOCKERHUB_USERNAME", "u")
    monkeypatch.setenv("DOCKERHUB_TOKEN", "p")
    with pytest.raises(pr.ToolError):
        pr.Registry("owner/caddybuddy", "t").list_tags()
    with pytest.raises(pr.ToolError):
        pr.login("owner/caddybuddy")
    assert broken.close.call_count == 2


def test_login_without_a_token_is_an_error(monkeypatch):
    answer = mock.Mock()
    answer.getresponse.return_value.status = 200
    answer.getresponse.return_value.read.return_value = b"{}"
    monkeypatch.setattr(pr.http.client, "HTTPSConnection", lambda *a, **k: answer)
    monkeypatch.setenv("DOCKERHUB_USERNAME", "u")
    monkeypatch.setenv("DOCKERHUB_TOKEN", "p")
    with pytest.raises(pr.ToolError, match="no token"):
        pr.login("owner/caddybuddy")
    answer.close.assert_called_once()


def test_missing_environment_is_reported_not_raised(monkeypatch, tmp_path, capsys):
    for name in ("IMAGE_NAME", "DOCKERHUB_USERNAME", "DOCKERHUB_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    assert pr.main(["prune", str(tmp_path / "f.json")]) == 1
    monkeypatch.setenv("IMAGE_NAME", "owner/caddybuddy")
    assert pr.main(["prune", str(tmp_path / "f.json")]) == 1
    assert "must be set" in capsys.readouterr().err
