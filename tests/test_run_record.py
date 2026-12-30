"""
tests/test_run_record.py - unit tests for fs_org_kit.run_record: what a
`--fix` run writes down about the changes its fixers try.

Driven through the runner's own main(), since the list is written from
inside the fixer's process.

Run with: python -m pytest tests/test_run_record.py -v
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from fs_org_kit.run_record import ENV_OVERRIDE, state_root
from fs_org_kit.runner import main

from conftest import minimal_meta

needs_symlinks = pytest.mark.skipif(sys.platform == "win32", reason="symlink creation needs privileges on Windows")


def record_lines(state_dir: Path) -> list[dict]:
    (path,) = (state_dir / "runs").iterdir()
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def changes(state_dir: Path) -> list[dict]:
    return [line for line in record_lines(state_dir) if line["event"] not in ("run", "fixer", "result")]


def run_fixer(tmp_path: Path, body: str, *flags: str, manifest: str = "") -> int:
    """`--fix` with one rule whose fixer is `body`, on tmp_path/tree. `ROOT`
    is that folder."""
    rule_dir = tmp_path / "rules.own" / "own-v1"
    rule_dir.mkdir(parents=True)
    (rule_dir / "own-v1.toml").write_text(f'version = "1.0"\npurpose = "p"\n{manifest}\n[params]\nnames = []\n')
    ok = 'print(\'{"status": "ok"}\')\n'
    (rule_dir / "own-v1-check.py").write_text(ok)
    root = tmp_path / "tree"
    root.mkdir(exist_ok=True)
    head = f"import os, pathlib, shutil, sys, time\nROOT = pathlib.Path({str(root)!r})\n"
    (rule_dir / "own-v1-fix.py").write_text(head + body + "\n" + ok)
    std_path = tmp_path / "std.toml"
    std_path.write_text(
        f"root = '{root}'\n\n{minimal_meta()}\n[paths]\n[folders]\n[[folders.rules.own-v1]]\nreason = \"r\"\n[enums]\n"
    )
    return main([str(std_path), "--no-color", *flags])


class TestWhatIsListed:
    def test_a_line_before_and_after_each_fixer(self, tmp_path, state_dir):
        run_fixer(tmp_path, "", "--fix")
        run, fixer, result = record_lines(state_dir)
        assert run["event"] == "run"
        assert run["root"] == str((tmp_path / "tree").resolve())
        assert (fixer["event"], fixer["rule"]) == ("fixer", "own-v1")
        assert (result["event"], result["status"]) == ("result", "ok")

    def test_each_kind_of_change(self, tmp_path, state_dir):
        root = (tmp_path / "tree").resolve()
        body = (
            "(ROOT / 'd').mkdir()\n"
            "(ROOT / 'a').write_text('x')\n"
            "os.rename(ROOT / 'a', ROOT / 'b')\n"
            "shutil.copy2(ROOT / 'b', ROOT / 'c')\n"
            "os.unlink(ROOT / 'b')\n"
        )
        run_fixer(tmp_path, body, "--fix")
        assert changes(state_dir) == [
            {"event": "create", "path": str(root / "d")},
            {"event": "write", "path": str(root / "a")},
            {"event": "move", "from": str(root / "a"), "to": str(root / "b")},
            {"event": "copy", "from": str(root / "b"), "to": str(root / "c")},
            {"event": "delete", "path": str(root / "b")},
        ]

    def test_a_copied_or_deleted_folder_is_one_line(self, tmp_path, state_dir):
        root = (tmp_path / "tree").resolve()
        for name in ("sub/x", "sub/deep/y", "z"):
            (root / "from" / name).parent.mkdir(parents=True, exist_ok=True)
            (root / "from" / name).write_text("x")
        body = "shutil.copytree(ROOT / 'from', ROOT / 'to')\nshutil.rmtree(ROOT / 'from')\n(ROOT / 'from').mkdir()\n"
        run_fixer(tmp_path, body, "--fix")
        assert changes(state_dir) == [
            {"event": "copy", "from": str(root / "from"), "to": str(root / "to")},
            {"event": "delete", "path": str(root / "from")},
            {"event": "create", "path": str(root / "from")},
        ]

    @needs_symlinks
    def test_a_link_is_listed_as_itself_not_its_target(self, tmp_path, state_dir):
        root = (tmp_path / "tree").resolve()
        body = "os.symlink('/elsewhere', ROOT / 'l')\nos.rename(ROOT / 'l', ROOT / 'm')\n"
        run_fixer(tmp_path, body, "--fix")
        assert changes(state_dir) == [
            {"event": "link", "path": str(root / "l"), "target": "/elsewhere"},
            {"event": "move", "from": str(root / "l"), "to": str(root / "m")},
        ]

    def test_reading_is_not_listed(self, tmp_path, state_dir):
        run_fixer(tmp_path, "open(__file__).read(); list(ROOT.iterdir()); open(os.devnull, 'w')", "--fix")
        assert changes(state_dir) == []

    def test_a_started_program_is_listed(self, tmp_path, state_dir):
        """What it does is invisible to the hook, so at least its command is."""
        body = (
            "import subprocess\nfor _ in range(2): subprocess.run([sys.executable, '-c', '', 'some arg'], check=True)"
        )
        run_fixer(tmp_path, body, "--fix", manifest="[sandbox]\nsubprocess = true")
        argv = [sys.executable, "-c", "", "some arg"]
        if sys.platform == "win32":
            argv = [subprocess.list2cmdline(argv)]
        assert changes(state_dir) == [{"event": "program", "argv": argv}] * 2

    def test_a_blocked_change_is_not_listed(self, tmp_path, state_dir):
        outside = Path.home() / "fs-org-kit-test-must-not-exist"
        run_fixer(tmp_path, f"open({str(outside)!r}, 'w')", "--fix")
        assert not outside.exists()
        assert changes(state_dir) == []
        assert record_lines(state_dir)[-1]["status"] == "broken"

    def test_the_temp_directory_is_left_out(self, tmp_path, state_dir, monkeypatch):
        """Unless it's what is being fixed, as in every other test here."""
        temp = tmp_path / "temp"
        temp.mkdir()
        monkeypatch.setenv("TMPDIR", str(temp))
        monkeypatch.setattr(tempfile, "tempdir", str(temp))
        body = f"pathlib.Path({str(temp)!r}, 'scratch').write_text('x')\n(ROOT / 'a').write_text('x')\n"
        run_fixer(tmp_path, body, "--fix")
        assert [Path(c["path"]).name for c in changes(state_dir)] == ["a"]


class TestWhenThereIsARecord:
    def test_a_fixer_out_of_time_still_leaves_every_move(self, tmp_path, state_dir, capsys):
        """The whole point: the runner only learns "timed out"."""
        root = (tmp_path / "tree").resolve()
        root.mkdir()
        (root / "arch").mkdir()
        for i in range(50):
            (root / f"{i}.txt").write_text("x")
        body = (
            "for i in range(50):\n    os.rename(ROOT / f'{i}.txt', ROOT / 'arch' / f'{i}.txt')\n"
            "sys.stdout.flush()\ntime.sleep(60)\n"
        )
        assert run_fixer(tmp_path, body, "--fix", "--timeout", "4") == 1
        assert changes(state_dir) == [
            {"event": "move", "from": str(root / f"{i}.txt"), "to": str(root / "arch" / f"{i}.txt")} for i in range(50)
        ]
        assert "timed out" in record_lines(state_dir)[-1]["message"]
        (path,) = (state_dir / "runs").iterdir()
        assert str(path) in capsys.readouterr().out

    def test_none_without_fix(self, tmp_path, state_dir, capsys):
        run_fixer(tmp_path, "")
        assert list(state_dir.iterdir()) == []
        assert "every change" not in capsys.readouterr().out

    def test_none_without_the_sandbox_and_the_run_says_so(self, tmp_path, state_dir, capsys):
        run_fixer(tmp_path, "", "--fix", "--no-sandbox")
        assert list(state_dir.iterdir()) == []
        assert "not recorded" in capsys.readouterr().out

    def test_a_record_that_cannot_be_written_is_a_warning(self, tmp_path, monkeypatch, capsys):
        blocker = tmp_path / "a-file"
        blocker.write_text("x")
        monkeypatch.setenv(ENV_OVERRIDE, str(blocker))
        assert run_fixer(tmp_path, "(ROOT / 'a').write_text('x')", "--fix") == 0
        assert (tmp_path / "tree" / "a").exists()
        assert "warning: the record" in capsys.readouterr().err

    @pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such permission bits")
    def test_only_the_owner_can_read_it(self, tmp_path, state_dir):
        run_fixer(tmp_path, "", "--fix")
        (path,) = (state_dir / "runs").iterdir()
        assert path.stat().st_mode & 0o077 == 0

    def test_an_explicit_location_wins(self, monkeypatch, tmp_path):
        monkeypatch.setenv(ENV_OVERRIDE, str(tmp_path / "x"))
        assert state_root() == tmp_path / "x"


def other_filesystem(tmp_path: Path) -> Path | None:
    shm = Path("/dev/shm")
    if shm.is_dir() and os.access(shm, os.W_OK) and shm.stat().st_dev != tmp_path.stat().st_dev:
        return shm
    return None


class TestBundledMovingFixers:
    """staleness-v1 and transfer-v1, on one disk and from one to another."""

    @pytest.fixture(params=["same disk", "another disk"])
    def archive(self, request, tmp_path):
        if request.param == "same disk":
            yield tmp_path / "arch"
            return
        elsewhere = other_filesystem(tmp_path)
        if elsewhere is None:
            pytest.skip("no second writable filesystem here")
        with tempfile.TemporaryDirectory(dir=elsewhere) as directory:
            yield Path(directory).resolve() / "arch"

    @pytest.mark.parametrize("rule", ["staleness-v1", "transfer-v1"])
    def test_every_moved_item_is_listed(self, tmp_path, state_dir, archive, rule):
        source = (tmp_path / "src").resolve()
        (source / "folder").mkdir(parents=True)
        (source / "folder" / "f").write_text("x")
        (source / "file").write_text("x")
        old = time.time() - 300 * 86400
        for p in (source / "folder" / "f", source / "folder", source / "file"):
            os.utime(p, (old, old))
        archive.mkdir()
        # the folder both are in is root, so that staleness-v1 may write to it
        root = os.path.commonpath([source, archive])
        if rule == "staleness-v1":
            attachment = (
                f"[paths.'{source.as_posix()}/']\npurpose = 'x'\n"
                f"[[paths.'{source.as_posix()}/'.rules.staleness-v1]]\nreason = 'r'\n"
                f"params = {{mode = 'stale', threshold = '90d', destination = '{archive.as_posix()}'}}\n"
            )
        else:
            attachment = (
                f"[[paths.cross]]\npaths = ['{source.as_posix()}/', '{archive.as_posix()}/']\n"
                "[[paths.cross.rules.transfer-v1]]\nreason = 'r'\n"
                "params = {operation = 'move', direction = 'forward'}\n"
            )
        std_path = tmp_path / "std.toml"
        std_path.write_text(
            f"root = '{Path(root).as_posix()}'\n\n{minimal_meta()}\n{attachment}"
            "[paths.attributes]\nnames = ['purpose']\n[folders]\n[enums]\n"
        )
        assert main([str(std_path), "--fix", "--no-color"]) == 0
        assert (archive / "folder" / "f").exists() and (archive / "file").exists()

        listed = changes(state_dir)
        for name in ("file", "folder"):
            assert {"event": "move", "from": str(source / name), "to": str(archive / name)} in listed
        if len({p.stat().st_dev for p in (source, archive)}) == 2:
            deleted = [c["path"] for c in listed if c["event"] == "delete"]
            assert deleted == [str(source / "file"), str(source / "folder")]
        else:
            assert len(listed) == 2
