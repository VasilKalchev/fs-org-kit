"""
tests/test_runner.py - unit tests for fs_org_kit.runner

Run with: python -m pytest tests/test_runner.py -v
"""

import dataclasses
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from fs_org_kit.discovery import discover_rules
from fs_org_kit.inherit import resolve_entries
from fs_org_kit.runner import (
    Invocation,
    _resolve_active_targets,
    collect_invocations,
    invoke_script,
    main,
    run_invocation,
)

from conftest import minimal_meta


@pytest.fixture
def catalog():
    """Real discovered catalog from the project's own bundled rules/."""
    with tempfile.TemporaryDirectory() as td:
        cat, issues = discover_rules(Path(td))
        assert issues == []
        return cat


class TestResolveActiveTargets:
    def test_existing_path_is_active(self, tmp_path):
        real_dir = tmp_path / "exists"
        real_dir.mkdir()
        resolved, _ = resolve_entries({"exists/": {"purpose": "P"}}, "paths")
        active = _resolve_active_targets(resolved, tmp_path)
        assert [k for k, _ in active] == ["exists/"]

    def test_a_path_that_isnt_on_disk_is_simply_skipped(self, tmp_path):
        """A catalog says where things go, not that every location
        currently exists - whether one should is a rule's question."""
        resolved, _ = resolve_entries({"gone/": {"purpose": "P"}}, "paths")
        assert _resolve_active_targets(resolved, tmp_path) == []

    def test_pattern_key_expands_to_every_real_match(self, tmp_path):
        (tmp_path / "clients" / "acme").mkdir(parents=True)
        (tmp_path / "clients" / "globex").mkdir(parents=True)
        resolved, _ = resolve_entries({"clients/*/": {"purpose": "P"}}, "paths")
        active = _resolve_active_targets(resolved, tmp_path)
        assert sorted(p.name for _, p in active) == ["acme", "globex"]
        assert all(k == "clients/*/" for k, _ in active)

    def test_pattern_key_matching_nothing_is_skipped_the_same_way(self, tmp_path):
        resolved, _ = resolve_entries({"clients/*/": {"purpose": "P"}}, "paths")
        assert _resolve_active_targets(resolved, tmp_path) == []

    def test_literal_override_excluded_from_patterns_own_expansion(self, tmp_path):
        """clients/acme/ has its own explicit catalog entry - the
        pattern's expansion must not ALSO produce a separate
        (pattern-key, acme-path) target, or acme would be invoked twice."""
        (tmp_path / "clients" / "acme").mkdir(parents=True)
        (tmp_path / "clients" / "globex").mkdir(parents=True)
        raw = {
            "clients/*/": {"purpose": "P"},
            "clients/acme/": {"purpose": "Acme", "inherit": {"attributes": "clients/*/"}},
        }
        resolved, _ = resolve_entries(raw, "paths")
        active = _resolve_active_targets(resolved, tmp_path)
        assert sorted(active) == sorted(
            [
                ("clients/*/", (tmp_path / "clients" / "globex").resolve()),
                ("clients/acme/", (tmp_path / "clients" / "acme").resolve()),
            ]
        )

    def test_pattern_fully_overridden_by_literals_yields_only_the_literals(self, tmp_path):
        """Every real match is claimed by its own literal entry, so the
        pattern itself contributes no separate target - the folder is
        invoked once, through the entry that names it."""
        (tmp_path / "clients" / "acme").mkdir(parents=True)
        raw = {
            "clients/*/": {"purpose": "P"},
            "clients/acme/": {"purpose": "Acme", "inherit": {"attributes": "clients/*/"}},
        }
        resolved, _ = resolve_entries(raw, "paths")
        active = _resolve_active_targets(resolved, tmp_path)
        assert active == [("clients/acme/", (tmp_path / "clients" / "acme").resolve())]


class TestCollectInvocations:
    def test_per_path_attachment(self, tmp_path, catalog):
        (tmp_path / "media").mkdir()
        data = {
            "paths": {
                "media/": {
                    "purpose": "M",
                    "rules": {"file-extensions-v1": [{"reason": "r", "params": {"allowed": ["jpg"]}}]},
                }
            }
        }
        resolved, _ = resolve_entries(data["paths"], "paths")
        invocations = collect_invocations(data, tmp_path, catalog, resolved)
        assert len(invocations) == 1
        assert invocations[0].rule_id == "file-extensions-v1"

    def test_paths_rules_blanket_applies_to_every_cataloged_path(self, tmp_path, catalog):
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        paths = {
            "a/": {"purpose": "A"},
            "b/": {"purpose": "B"},
            "rules": {"file-extensions-v1": [{"reason": "blanket", "params": {"allowed": ["jpg"]}}]},
        }
        data = {"paths": paths}
        resolved, _ = resolve_entries({k: v for k, v in paths.items() if k != "rules"}, "paths")
        invocations = collect_invocations(data, tmp_path, catalog, resolved)
        assert len(invocations) == 2  # one per cataloged path

    def test_pattern_key_produces_one_invocation_per_real_match(self, tmp_path, catalog):
        (tmp_path / "clients" / "acme").mkdir(parents=True)
        (tmp_path / "clients" / "globex").mkdir(parents=True)
        paths = {
            "clients/*/": {
                "purpose": "P",
                "rules": {"file-extensions-v1": [{"reason": "r", "params": {"allowed": ["jpg"]}}]},
            }
        }
        data = {"paths": paths}
        resolved, _ = resolve_entries(paths, "paths")
        invocations = collect_invocations(data, tmp_path, catalog, resolved)
        assert len(invocations) == 2  # one per real match, sharing the same rule attachment
        assert {inv.target_path.name for inv in invocations} == {"acme", "globex"}
        assert all(inv.rule_id == "file-extensions-v1" for inv in invocations)

    def test_paths_cross(self, tmp_path, catalog):
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        data = {
            "paths": {
                "a/": {"purpose": "A"},
                "b/": {"purpose": "B"},
                "cross": [
                    {
                        "paths": ["a/", "b/"],
                        "rules": {"basename-sync-v1": [{"reason": "r", "params": {"mode": "shared"}}]},
                    }
                ],
            }
        }
        resolved, _ = resolve_entries({k: v for k, v in data["paths"].items() if k != "cross"}, "paths")
        invocations = collect_invocations(data, tmp_path, catalog, resolved)
        assert len(invocations) == 1
        assert invocations[0].target_paths is not None
        assert len(invocations[0].target_paths) == 2

    def test_folders_rules_blanket_targets_root(self, tmp_path, catalog):
        data = {
            "paths": {},
            "folders": {"rules": {"file-extensions-v1": [{"reason": "r", "params": {"allowed": ["jpg"]}}]}},
        }
        invocations = collect_invocations(data, tmp_path, catalog, {})
        assert len(invocations) == 1
        assert invocations[0].target_path == tmp_path

    def test_param_ref_expanded_to_the_whole_table(self, tmp_path, catalog):
        """{ref = "folders.reserved"} must reach the invocation as that
        table itself - meta keys and all - not the raw ref table and not
        some projection of it. Sorting the entries from the rest is the
        receiving rule's job."""
        reserved = {
            "prefix": "_",
            "_archive": {"purpose": "p"},
        }
        data = {
            "paths": {},
            "folders": {
                "rules": {
                    "uncataloged-reserved-v1": [{"reason": "r", "params": {"cataloged": {"ref": "folders.reserved"}}}]
                },
                "reserved": reserved,
            },
        }
        invocations = collect_invocations(data, tmp_path, catalog, {})
        assert len(invocations) == 1
        assert invocations[0].params["cataloged"] == reserved

    def test_param_ref_to_list_expanded_verbatim(self, tmp_path, catalog):
        data = {
            "paths": {},
            "media": {"paths": ["a/", "b/"]},
            "folders": {
                "rules": {"file-extensions-v1": [{"reason": "r", "params": {"allowed": {"ref": "media.paths"}}}]}
            },
        }
        invocations = collect_invocations(data, tmp_path, catalog, {})
        assert invocations[0].params["allowed"] == ["a/", "b/"]

    def test_param_ref_to_a_tag_namespace_arrives_whole(self, tmp_path, catalog):
        """The case tags are declared for: vocabulary, cardinality and
        the per-value meanings reach the script as one object, from one
        declaration."""
        namespace = {
            "multi": False,
            "values": {"complete": "finished", "paused": "set aside"},
        }
        data = {
            "paths": {},
            "tags": {"state": namespace},
            "folders": {
                "rules": {"file-extensions-v1": [{"reason": "r", "params": {"allowed": {"ref": "tags.state"}}}]}
            },
        }
        invocations = collect_invocations(data, tmp_path, catalog, {})
        assert invocations[0].params["allowed"] == namespace

    def test_a_cataloged_path_absent_from_disk_contributes_nothing(self, tmp_path, catalog):
        data = {
            "paths": {
                "gone/": {
                    "purpose": "G",
                    "rules": {"file-extensions-v1": [{"reason": "r", "params": {"allowed": ["jpg"]}}]},
                }
            }
        }
        resolved, _ = resolve_entries(data["paths"], "paths")
        assert collect_invocations(data, tmp_path, catalog, resolved) == []


class TestReservedFolderInvocations:
    """[folders.reserved."_x".rules] targets every folder NAMED _x on
    disk - a reserved entry is a name, not a location."""

    RESERVED = {
        "prefix": "_",
        "_arch": {
            "purpose": "P",
            "lifecycle": "archival",
            "origin": ["self"],
            "rules": {"file-extensions-v1": [{"reason": "r", "params": {"allowed": ["jpg"]}}]},
        },
    }

    def _collect(self, tmp_path, catalog, reserved=None):
        reserved = self.RESERVED if reserved is None else reserved
        data = {"paths": {}, "folders": {"reserved": reserved}}
        entries = {k: v for k, v in reserved.items() if k != "prefix"}
        resolved_folders, _ = resolve_entries(entries, "folders.reserved")
        return collect_invocations(data, tmp_path, catalog, {}, resolved_folders)

    def test_one_invocation_per_matching_folder(self, tmp_path, catalog):
        (tmp_path / "prj" / "_arch").mkdir(parents=True)
        (tmp_path / "task" / "_arch").mkdir(parents=True)
        (tmp_path / "prj" / "live").mkdir()
        invocations = self._collect(tmp_path, catalog)
        assert len(invocations) == 2
        assert {inv.target_path.parent.name for inv in invocations} == {"prj", "task"}
        assert all(inv.location.startswith('folders.reserved."_arch"') for inv in invocations)

    def test_name_matching_nothing_contributes_no_invocations(self, tmp_path, catalog):
        (tmp_path / "prj").mkdir()
        assert self._collect(tmp_path, catalog) == []

    def test_nested_match_is_not_pruned(self, tmp_path, catalog):
        (tmp_path / "_arch" / "_arch").mkdir(parents=True)
        assert len(self._collect(tmp_path, catalog)) == 2

    def test_entry_without_rules_is_skipped(self, tmp_path, catalog):
        (tmp_path / "_arch").mkdir()
        reserved = {"prefix": "_", "_arch": {"purpose": "P"}}
        assert self._collect(tmp_path, catalog, reserved) == []

    def test_coexists_with_a_path_entry_for_the_same_folder(self, tmp_path, catalog):
        """prj/_arch/ is both a cataloged path and a reserved name; the two
        answer different questions, so both sets of rules apply."""
        (tmp_path / "prj" / "_arch").mkdir(parents=True)
        paths = {
            "prj/_arch/": {
                "purpose": "P",
                "lifecycle": "archival",
                "origin": ["self"],
                "rules": {"empty-v1": [{"reason": "r", "params": {}}]},
            }
        }
        data = {"paths": paths, "folders": {"reserved": self.RESERVED}}
        resolved_paths, _ = resolve_entries(paths, "paths")
        entries = {k: v for k, v in self.RESERVED.items() if k != "prefix"}
        resolved_folders, _ = resolve_entries(entries, "folders.reserved")
        invocations = collect_invocations(data, tmp_path, catalog, resolved_paths, resolved_folders)
        assert {inv.rule_id for inv in invocations} == {"empty-v1", "file-extensions-v1"}
        assert {inv.target_path for inv in invocations} == {tmp_path / "prj" / "_arch"}

    def test_inherited_rules_are_carried(self, tmp_path, catalog):
        (tmp_path / "_old").mkdir()
        reserved = {
            "prefix": "_",
            "_arch": self.RESERVED["_arch"],
            "_old": {
                "purpose": "P",
                "lifecycle": "archival",
                "origin": ["self"],
                "inherit": {"rules": "_arch"},
            },
        }
        invocations = self._collect(tmp_path, catalog, reserved)
        assert len(invocations) == 1
        assert invocations[0].rule_id == "file-extensions-v1"
        assert "inherited from" in invocations[0].location


class TestInvokeScript:
    def test_ok_status(self, tmp_path, catalog):
        (tmp_path / "clean").mkdir()
        (tmp_path / "clean" / "a.jpg").touch()
        entry = catalog["file-extensions-v1"]
        inv = Invocation(
            "file-extensions-v1", entry, "loc", "reason", {"allowed": ["jpg"]}, target_path=tmp_path / "clean"
        )
        result = invoke_script(entry.check_script, inv, is_fix=False)
        assert result.status == "ok"

    def test_violation_status(self, tmp_path, catalog):
        (tmp_path / "dirty").mkdir()
        (tmp_path / "dirty" / "a.pdf").touch()
        entry = catalog["file-extensions-v1"]
        inv = Invocation(
            "file-extensions-v1", entry, "loc", "reason", {"allowed": ["jpg"]}, target_path=tmp_path / "dirty"
        )
        result = invoke_script(entry.check_script, inv, is_fix=False)
        assert result.status == "violation"
        assert "a.pdf" in result.message

    def test_broken_status_on_bad_target(self, tmp_path, catalog):
        entry = catalog["file-extensions-v1"]
        inv = Invocation(
            "file-extensions-v1", entry, "loc", "reason", {"allowed": ["jpg"]}, target_path=tmp_path / "does-not-exist"
        )
        result = invoke_script(entry.check_script, inv, is_fix=False)
        assert result.status == "broken"

    def test_run_invocation_uses_checker_when_no_fixer(self, tmp_path, catalog):
        # file-extensions-v1 has no fixer - even with fix_requested=True it
        # should fall back to running the checker normally
        (tmp_path / "clean").mkdir()
        entry = catalog["file-extensions-v1"]
        assert entry.has_fixer is False
        inv = Invocation(
            "file-extensions-v1", entry, "loc", "reason", {"allowed": ["jpg"]}, target_path=tmp_path / "clean"
        )
        result = run_invocation(inv, fix_requested=True)
        assert result.status == "ok"


class TestStalePlanIsSkipped:
    """Targets are expanded once, up front, so a fixer can move or delete
    a folder a later invocation was already planned against. That's the
    fixer working, so it must not surface as `broken` - the signal
    reserved for a rule that's genuinely misconfigured."""

    def test_vanished_target_is_skipped(self, tmp_path, catalog):
        gone = tmp_path / "gone"
        gone.mkdir()
        entry = catalog["file-extensions-v1"]
        inv = Invocation("file-extensions-v1", entry, "loc", "reason", {"allowed": ["jpg"]}, target_path=gone)
        gone.rmdir()  # as if a fixer earlier in the same pass moved it
        result = run_invocation(inv, fix_requested=False)
        assert result.status == "skipped"
        assert "no longer exists" in result.message

    def test_target_replaced_by_a_file_is_skipped(self, tmp_path, catalog):
        target = tmp_path / "swapped"
        target.mkdir()
        entry = catalog["file-extensions-v1"]
        inv = Invocation("file-extensions-v1", entry, "loc", "reason", {"allowed": ["jpg"]}, target_path=target)
        target.rmdir()
        target.touch()
        result = run_invocation(inv, fix_requested=False)
        assert result.status == "skipped"
        assert "no longer a directory" in result.message

    def test_one_vanished_target_skips_a_cross_invocation(self, tmp_path, catalog):
        a, b = tmp_path / "a", tmp_path / "b"
        a.mkdir()
        b.mkdir()
        entry = catalog["basename-sync-v1"]
        inv = Invocation("basename-sync-v1", entry, "loc", "reason", {}, target_paths=[a, b])
        b.rmdir()
        result = run_invocation(inv, fix_requested=False)
        assert result.status == "skipped"
        assert str(b) in result.message

    def test_target_absent_when_planned_is_still_broken(self, tmp_path, capsys):
        """A path that was never there is a misconfigured attachment, not
        a fixer's doing - it must still reach the script. paths.cross
        resolves its references directly instead of through the
        exists-on-disk filter, so this is the shape that can produce one."""
        real = tmp_path / "real"
        real.mkdir()
        (real / "a.jpg").touch()
        std_path = tmp_path / "fs-org-std.toml"
        std_path.write_text(
            f'root = "{tmp_path.as_posix()}/"\n\n'
            + minimal_meta()
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths.attributes.group]
names = ["lifecycle", "origin"]
multi = ["origin"]
required = ["lifecycle", "origin"]

[paths."real/"]
purpose = "Real"

[paths."real/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths.cross]]
paths = ["real/", "never-existed/"]

[[paths.cross.rules.basename-sync-v1]]
reason = "r"

[paths.cross.rules.basename-sync-v1.params]
mode = "shared"

[enums.group.lifecycle]
ongoing = "x"
archival = "x"
[enums.group.origin]
self = "x"
[tags]
[abbreviations]
[folders.attributes]
names = []
[folders.reserved]
"""
        )
        exit_code = main([str(std_path), "--no-color"])
        out = capsys.readouterr().out
        assert "BROKEN" in out
        assert "SKIPPED" not in out
        assert exit_code == 1

    def test_invoke_script_still_reports_broken(self, tmp_path, catalog):
        # The guard belongs to run_invocation (should this run at all?),
        # not invoke_script (run it) - handed a bad path directly, the
        # script is still what reports the problem.
        entry = catalog["file-extensions-v1"]
        inv = Invocation(
            "file-extensions-v1", entry, "loc", "reason", {"allowed": ["jpg"]}, target_path=tmp_path / "nope"
        )
        assert invoke_script(entry.check_script, inv, is_fix=False).status == "broken"


class TestCacheDirWiring:
    """The core owns where a rule caches - the rule is handed a
    ready-made directory, it never resolves one itself."""

    def test_caching_rule_receives_a_cache_dir(self, tmp_path, catalog, monkeypatch):
        from fs_org_kit.cache import ENV_OVERRIDE

        monkeypatch.setenv(ENV_OVERRIDE, str(tmp_path / "cacheroot"))

        target = tmp_path / "tree"
        target.mkdir()
        (target / "a.txt").write_text("dup")
        (target / "b.txt").write_text("dup")

        entry = catalog["duplicate-files-v1"]
        assert entry.uses_cache is True
        inv = Invocation("duplicate-files-v1", entry, "loc", "reason", {}, target_path=target)
        result = invoke_script(entry.check_script, inv, is_fix=False)

        assert result.status == "violation"
        expected = tmp_path / "cacheroot" / "rules" / "duplicate-files-v1"
        assert (expected / "duplicate-files-v1.sqlite3").exists()

    def test_non_caching_rule_gets_no_cache_dir(self, tmp_path, catalog, monkeypatch):
        """A rule that doesn't declare uses_cache must never see the
        flag - otherwise every existing rule's argparse would reject it."""
        from fs_org_kit.cache import ENV_OVERRIDE

        monkeypatch.setenv(ENV_OVERRIDE, str(tmp_path / "cacheroot"))

        target = tmp_path / "clean"
        target.mkdir()
        entry = catalog["file-extensions-v1"]
        assert entry.uses_cache is False
        inv = Invocation("file-extensions-v1", entry, "loc", "reason", {"allowed": ["jpg"]}, target_path=target)
        result = invoke_script(entry.check_script, inv, is_fix=False)

        assert result.status == "ok"
        assert not (tmp_path / "cacheroot").exists()

    def test_unusable_cache_location_does_not_break_the_run(self, tmp_path, catalog, monkeypatch):
        """A cache that can't be created costs speed, not correctness."""
        from fs_org_kit.cache import ENV_OVERRIDE

        blocker = tmp_path / "blocker"
        blocker.write_text("a file where a directory should go")
        monkeypatch.setenv(ENV_OVERRIDE, str(blocker))

        target = tmp_path / "tree"
        target.mkdir()
        (target / "a.txt").write_text("dup")
        (target / "b.txt").write_text("dup")

        entry = catalog["duplicate-files-v1"]
        inv = Invocation("duplicate-files-v1", entry, "loc", "reason", {}, target_path=target)
        result = invoke_script(entry.check_script, inv, is_fix=False)
        assert result.status == "violation"


class TestMainIntegration:
    """End-to-end through main(), against real files."""

    def _write_standard(self, tmp_path: Path, extra_toml: str) -> Path:
        std_path = tmp_path / "fs-org-std.toml"
        std_path.write_text(
            f'root = "{tmp_path.as_posix()}/"\n\n'
            + minimal_meta()
            + f"""
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths.attributes.group]
names = ["lifecycle", "origin"]
multi = ["origin"]
required = ["lifecycle", "origin"]


{extra_toml}

[enums.group.lifecycle]
ongoing = "x"
archival = "x"
[enums.group.origin]
self = "x"
[tags]
[abbreviations]
[folders.attributes]
names = []
[folders.reserved]
"""
        )
        return std_path

    def test_clean_run_exits_zero(self, tmp_path):
        (tmp_path / "clean").mkdir()
        (tmp_path / "clean" / "a.jpg").touch()
        std_path = self._write_standard(
            tmp_path,
            """
[paths."clean/"]
purpose = "Clean"

[paths."clean/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."clean/".rules.file-extensions-v1]]
reason = "r"

[paths."clean/".rules.file-extensions-v1.params]
allowed = ["jpg"]
""",
        )
        exit_code = main([str(std_path), "--no-color"])
        assert exit_code == 0

    def test_violation_exits_one(self, tmp_path):
        (tmp_path / "dirty").mkdir()
        (tmp_path / "dirty" / "a.pdf").touch()
        std_path = self._write_standard(
            tmp_path,
            """
[paths."dirty/"]
purpose = "Dirty"

[paths."dirty/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."dirty/".rules.file-extensions-v1]]
reason = "r"

[paths."dirty/".rules.file-extensions-v1.params]
allowed = ["jpg"]
""",
        )
        exit_code = main([str(std_path), "--no-color"])
        assert exit_code == 1

    def test_relative_root_resolves_against_standard_dir_not_cwd(self, tmp_path, monkeypatch):
        """A relative `root` in the TOML must anchor to the standard
        file's own directory, not wherever the tool happens to be
        invoked from - otherwise the same command run from two
        different directories would validate two different trees."""
        standard_dir = tmp_path / "myproj"
        standard_dir.mkdir()
        (standard_dir / "tree" / "dirty").mkdir(parents=True)
        (standard_dir / "tree" / "dirty" / "a.pdf").touch()

        std_path = standard_dir / "fs-org-std.toml"
        std_path.write_text(
            'root = "./tree/"\n\n'
            + minimal_meta()
            + """
[paths.attributes]
names = ["purpose"]
required = ["purpose"]

[paths.attributes.group]
names = ["lifecycle", "origin"]
multi = ["origin"]
required = ["lifecycle", "origin"]

[paths."dirty/"]
purpose = "Dirty"

[paths."dirty/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."dirty/".rules.file-extensions-v1]]
reason = "r"

[paths."dirty/".rules.file-extensions-v1.params]
allowed = ["jpg"]

[enums.group.lifecycle]
ongoing = "x"
archival = "x"
[enums.group.origin]
self = "x"
[tags]
[abbreviations]
[folders.attributes]
names = []
[folders.reserved]
"""
        )

        monkeypatch.chdir(tmp_path)  # deliberately NOT standard_dir
        exit_code = main([str(std_path), "--no-color"])
        assert exit_code == 1  # violation only found if root resolved against standard_dir

    def test_a_cataloged_path_absent_from_disk_exits_zero(self, tmp_path):
        """Nothing to run, nothing wrong: whether a location should exist
        is a rule's question, not the runner's."""
        std_path = self._write_standard(
            tmp_path,
            """
[paths."gone/"]
purpose = "Gone"

[paths."gone/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."gone/".rules.file-extensions-v1]]
reason = "r"

[paths."gone/".rules.file-extensions-v1.params]
allowed = ["jpg"]
""",
        )
        exit_code = main([str(std_path), "--no-color"])
        assert exit_code == 0

    def test_invalid_standard_exits_two(self, tmp_path):
        std_path = tmp_path / "fs-org-std.toml"
        std_path.write_text("this is not a valid standard at all")
        exit_code = main([str(std_path), "--no-color"])
        assert exit_code == 2

    def test_inheritance_follows_a_real_filesystem_move(self, tmp_path):
        """The core PARA scenario: moving the real folder needs zero
        standard edits - whichever side isn't there right now is simply
        skipped."""
        (tmp_path / "active" / "proj").mkdir(parents=True)
        (tmp_path / "active" / "proj" / "a.jpg").touch()

        std_path = self._write_standard(
            tmp_path,
            """
[paths."active/proj/"]
purpose = "Active"

[paths."active/proj/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."active/proj/".rules.file-extensions-v1]]
reason = "r"

[paths."active/proj/".rules.file-extensions-v1.params]
allowed = ["jpg"]

[paths."archive/proj/".group]
lifecycle = "archival"

[paths."archive/proj/".inherit]
attributes = "active/proj/"
group = "active/proj/"
rules = "active/proj/"
""",
        )
        assert main([str(std_path), "--no-color"]) == 0

        # simulate archiving - move the real folder, no TOML edit
        (tmp_path / "archive").mkdir()
        (tmp_path / "active" / "proj").rename(tmp_path / "archive" / "proj")

        assert main([str(std_path), "--no-color"]) == 0

    def test_fixer_moving_a_folder_skips_its_own_later_invocation(self, tmp_path, capsys):
        """The scenario from examples/para: staleness-v1 archives a
        project, and the per-project check already planned against its
        old location reports skipped, not broken."""
        (tmp_path / "projects" / "old").mkdir(parents=True)
        (tmp_path / "projects" / "old" / "a.jpg").touch()
        (tmp_path / "archive").mkdir()

        stale = time.time() - 200 * 86400
        os.utime(tmp_path / "projects" / "old" / "a.jpg", (stale, stale))

        std_path = self._write_standard(
            tmp_path,
            """
[paths."projects/"]
purpose = "Projects"

[paths."projects/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."projects/".rules.staleness-v1]]
reason = "r"

[paths."projects/".rules.staleness-v1.params]
mode = "stale"
threshold = "90d"
destination = "archive"

[paths."projects/*/"]
purpose = "One project"

[paths."projects/*/".group]
lifecycle = "ongoing"
origin = ["self"]


[[paths."projects/*/".rules.file-extensions-v1]]
reason = "r"

[paths."projects/*/".rules.file-extensions-v1.params]
allowed = ["jpg"]
""",
        )
        exit_code = main([str(std_path), "--fix", "--no-color"])
        out = capsys.readouterr().out

        assert (tmp_path / "archive" / "old").is_dir()  # the fixer did move it
        assert "SKIPPED" in out
        assert "BROKEN" not in out
        assert exit_code == 0  # skipped is not a failure

    def test_staleness_archives_outside_root(self, tmp_path, capsys, monkeypatch):
        """The trash, or another disk. The sandbox always allows the temp
        folder, so that is moved out of the way first."""
        temp = tmp_path / "temp"
        temp.mkdir()
        monkeypatch.setenv("TMPDIR", str(temp))
        monkeypatch.setattr(tempfile, "tempdir", str(temp))
        root, trash = tmp_path / "root", tmp_path / "trash"
        (root / "projects").mkdir(parents=True)
        trash.mkdir()
        old = root / "projects" / "old.txt"
        old.touch()
        stale = time.time() - 200 * 86400
        os.utime(old, (stale, stale))
        std_path = self._write_standard(
            root,
            f"""
[paths."projects/"]
purpose = "Projects"

[paths."projects/".group]
lifecycle = "ongoing"
origin = ["self"]

[[paths."projects/".rules.staleness-v1]]
reason = "r"

[paths."projects/".rules.staleness-v1.params]
mode = "stale"
threshold = "90d"
destination = "{trash.as_posix()}"
""",
        )
        exit_code = main([str(std_path), "--fix", "--no-color"])
        assert exit_code == 0, capsys.readouterr().out
        assert (trash / "old.txt").exists()
        assert not old.exists()


class TestScriptOutputShape:
    """What a script prints is checked before it's trusted."""

    def _invoke(self, tmp_path, catalog, body: str):
        script = tmp_path / "odd-v1-check.py"
        script.write_text(body, encoding="utf-8")
        entry = dataclasses.replace(catalog["file-extensions-v1"], check_script=script)
        (tmp_path / "target").mkdir()
        inv = Invocation("odd-v1", entry, "loc", "reason", {}, target_path=tmp_path / "target")
        return invoke_script(script, inv, is_fix=False)

    def test_json_that_is_not_an_object_is_broken_not_a_crash(self, tmp_path, catalog):
        result = self._invoke(tmp_path, catalog, 'print("[]")\n')
        assert result.status == "broken"
        assert "not an object" in result.message

    @pytest.mark.skipif(sys.platform != "linux", reason="only Linux allows a file name that isn't valid UTF-8")
    def test_a_file_name_that_is_not_utf8_does_not_end_the_run(self, tmp_path):
        """One old cp1251 name used to stop the run with a
        UnicodeEncodeError, and every later rule with it."""
        (tmp_path / os.fsdecode(b"\xef\xf0.txt")).touch()
        std_path = tmp_path / "std.toml"
        std_path.write_text(
            f"root = '{tmp_path}'\n\n{minimal_meta()}\n[paths]\n[folders]\n"
            '[[folders.rules.file-extensions-v1]]\nreason = "r"\nparams = {allowed = ["toml"]}\n[enums]\n'
        )
        result = subprocess.run(
            [sys.executable, "-m", "fs_org_kit.runner", str(std_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "utf-8:strict"},
        )
        assert "1 invocation(s) total" in result.stdout, result.stderr
        assert "\\udcef\\udcf0.txt" in result.stdout

    def test_a_non_ascii_message_survives_the_pipe(self, tmp_path, catalog):
        """The child's stdio is UTF-8 whatever the platform's locale
        encoding is, so a message naming 日本.txt arrives intact."""
        body = 'import json\nprint(json.dumps({"status": "violation", "message": "日本 ü"}, ensure_ascii=False))\n'
        result = self._invoke(tmp_path, catalog, body)
        assert result.status == "violation"
        assert result.message == "日本 ü"


def wait_for(condition, seconds: float = 20.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


@pytest.mark.skipif(os.name == "nt", reason="needs POSIX signals and process groups")
class TestStoppingARule:
    """Nothing a rule started goes on changing files after the run."""

    # Marks that it started, and cleans up when it is asked to stop
    TIDY = """
import pathlib, time
partial = pathlib.Path({partial!r})
partial.write_text("half a copy")
try:
    time.sleep(60)
finally:
    partial.unlink()
"""

    def _invoke(self, tmp_path, catalog, body, **kwargs):
        script = tmp_path / "slow-v1-check.py"
        script.write_text(body)
        (tmp_path / "target").mkdir()
        entry = dataclasses.replace(catalog["file-extensions-v1"], check_script=script)
        inv = Invocation("slow-v1", entry, "loc", "reason", {}, target_path=tmp_path / "target")
        return invoke_script(script, inv, is_fix=False, **kwargs)

    def test_a_timeout_stops_what_the_rule_started(self, tmp_path, catalog):
        beat = tmp_path / "beat"
        child = f"import time\nwhile True:\n open({str(beat)!r}, 'a').write('x'); time.sleep(0.05)"
        body = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])\n"
        result = self._invoke(tmp_path, catalog, body, timeout=2, sandboxed=False)
        assert result.status == "broken"
        assert "timed out" in result.message
        size = beat.stat().st_size
        time.sleep(0.5)
        assert beat.stat().st_size == size > 0

    def test_a_timed_out_rule_gets_to_clean_up(self, tmp_path, catalog):
        partial = tmp_path / "partial"
        script = self.TIDY.format(partial=str(partial)) + "\n"
        started = tmp_path / "started"
        script = script.replace("try:", f"pathlib.Path({str(started)!r}).touch()\ntry:", 1)
        result = self._invoke(tmp_path, catalog, script, timeout=2)
        assert "timed out" in result.message
        assert started.exists()
        assert not partial.exists()

    @pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
    def test_ending_the_runner_ends_the_rule(self, tmp_path, signum):
        partial = tmp_path / "partial"
        rule_dir = tmp_path / "rules.own" / "slow-v1"
        rule_dir.mkdir(parents=True)
        (rule_dir / "slow-v1.toml").write_text('version = "1.0"\npurpose = "p"\n[params]\nnames = []\n')
        (rule_dir / "slow-v1-check.py").write_text(self.TIDY.format(partial=str(partial)))
        std_path = tmp_path / "std.toml"
        std_path.write_text(
            f"root = '{tmp_path}'\n\n{minimal_meta()}\n[paths]\n[folders]\n"
            '[[folders.rules.slow-v1]]\nreason = "r"\n[enums]\n'
        )
        runner = subprocess.Popen(
            [sys.executable, "-m", "fs_org_kit.runner", str(std_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            assert wait_for(partial.exists)
            runner.send_signal(signum)
            assert runner.wait(timeout=20) != 0
            assert not partial.exists()
        finally:
            runner.kill()


class TestSeverity:
    """A rule's manifest severity decides how loud its findings are."""

    def _run(self, tmp_path, monkeypatch, capsys, severity, payload, *flags):
        """main() against a one-rule standard whose rules.own/ rule always
        prints `payload` (or exits nonzero, for None)."""
        rule_dir = tmp_path / "rules.own" / "loud-v1"
        rule_dir.mkdir(parents=True)
        (rule_dir / "loud-v1.toml").write_text(
            f'version = "1.0"\npurpose = "p"\nseverity = "{severity}"\n[params]\nnames = []\n'
        )
        body = "raise SystemExit(3)" if payload is None else f"print({json.dumps(json.dumps(payload))})"
        (rule_dir / "loud-v1-check.py").write_text(body)
        (rule_dir / "loud-v1-fix.py").write_text(body)
        std_path = tmp_path / "fs-org-std.toml"
        std_path.write_text(
            f"root = '{tmp_path}'\n\n{minimal_meta()}\n[paths]\n[folders]\n"
            '[[folders.rules.loud-v1]]\nreason = "r"\n[enums]\n'
        )
        monkeypatch.setattr("fs_org_kit.runner.should_color", lambda no_color: not no_color)
        exit_code = main([str(std_path), *flags])
        return exit_code, capsys.readouterr().out

    @pytest.mark.parametrize("severity, code", [("info", "36"), ("warn", "33"), ("error", "31")])
    @pytest.mark.parametrize("status, flags", [("violation", ()), ("unfixable", ("--fix",))])
    def test_finding_is_labelled_and_coloured_by_severity(
        self, tmp_path, monkeypatch, capsys, severity, code, status, flags
    ):
        exit_code, out = self._run(tmp_path, monkeypatch, capsys, severity, {"status": status, "message": "m"}, *flags)
        assert f"[\033[{code}m{status.upper()} {severity}\033[0m] loud-v1" in out
        assert "silenced" not in out
        assert exit_code == 1  # how loud it is doesn't change whether it fails

    def test_label_survives_without_colour(self, tmp_path, monkeypatch, capsys):
        _, out = self._run(tmp_path, monkeypatch, capsys, "info", {"status": "violation", "message": "m"}, "--no-color")
        assert "[VIOLATION info] loud-v1" in out

    @pytest.mark.parametrize("status, flags", [("violation", ()), ("unfixable", ("--fix",))])
    def test_none_silences_a_finding(self, tmp_path, monkeypatch, capsys, status, flags):
        """No line and no failure, but still counted: exit 1 with nothing
        printed would be a failure nobody could trace."""
        exit_code, out = self._run(
            tmp_path, monkeypatch, capsys, "none", {"status": status, "message": "m"}, "--no-color", *flags
        )
        assert "loud-v1" not in out
        assert " silenced  1" in out
        assert exit_code == 0

    def test_none_does_not_silence_a_fix(self, tmp_path, monkeypatch, capsys):
        """A fixer changed something on disk; that's never kept quiet."""
        exit_code, out = self._run(
            tmp_path, monkeypatch, capsys, "none", {"status": "fixed", "message": "m"}, "--fix", "--no-color"
        )
        assert "[FIXED] loud-v1" in out
        assert exit_code == 0

    def test_none_does_not_silence_a_broken_script(self, tmp_path, monkeypatch, capsys):
        exit_code, out = self._run(tmp_path, monkeypatch, capsys, "none", None, "--no-color")
        assert "[BROKEN] loud-v1" in out
        assert exit_code == 1


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
