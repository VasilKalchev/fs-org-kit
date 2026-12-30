#!/usr/bin/env python3
"""
run_record.py - a file per `--fix` run listing every change the fixers
tried to make.

The runner opens it and notes which fixer is starting and how it ended.
The changes in between are written from inside the fixer's own process,
by the audit hook in fs_org_kit.sandbox, right before each one happens.
So a fixer needs no code for it, and one that is stopped halfway still
leaves a complete list.

"Tried", because the hook runs before the operation: a move that then
fails is listed too, and so is the rename that fails before a move to
another disk is done by copying. What a program started by a fixer does
is out of sight, only its command line is listed. With --no-sandbox
there is no hook and so no record.

One JSON object per line. `event` is one of:

    run          time, standard, root
    fixer        time, rule, location, targets
    move, copy   from, to
    delete, create, write, attributes
                 path
    link         path, target
    program      argv (on Windows a single string, the whole command line)
    result       time, status, message

A copied or deleted folder is one line, without its contents. The rule's
cache and the temp directory are left out, unless what is being fixed is
in the temp directory.

Location, in order of precedence:
    $FS_ORG_KIT_STATE_DIR/runs/                      if set
    $XDG_STATE_HOME/fs-org-kit/runs/                 Linux/BSD, else ~/.local/state/...
    ~/Library/Application Support/fs-org-kit/runs/   macOS
    %LOCALAPPDATA%\\fs-org-kit\\runs\\                  Windows

Not the cache: that may be cleared any time, and this can't be made again.
Nothing deletes old records.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from datetime import datetime
from pathlib import Path

ENV_OVERRIDE = "FS_ORG_KIT_STATE_DIR"
APP_DIR_NAME = "fs-org-kit"
RUNS_SUBDIR = "runs"

_APPEND = os.O_WRONLY | os.O_APPEND | getattr(os, "O_BINARY", 0)


def state_root() -> Path:
    """The base directory for what this project keeps and can't regenerate."""
    override = os.environ.get(ENV_OVERRIDE)
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(base) / APP_DIR_NAME


def _append(fd: int, event: str, fields: dict) -> None:
    """One write per line, so a process killed in between leaves whole lines."""
    os.write(fd, json.dumps({"event": event, **fields}).encode() + b"\n")


# =====================================================================
# Parent side - the runner
# =====================================================================


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class RunRecord:
    """The file is created when the first fixer starts, so a run that has
    none leaves nothing behind."""

    def __init__(self, standard: Path, root: Path):
        self.path: Path | None = None
        self.error: OSError | None = None
        self._header = {"standard": str(standard), "root": str(root)}
        self._fd = -1

    def fixer_starts(self, rule: str, location: str, targets: list[Path]) -> None:
        if self.path is None and self.error is None:
            self._create()
        self._write("fixer", {"rule": rule, "location": location, "targets": [str(t) for t in targets]})

    def fixer_ended(self, status: str, message: str) -> None:
        self._write("result", {"status": status, "message": message})

    def close(self) -> None:
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1

    def _create(self) -> None:
        directory = state_root() / RUNS_SUBDIR
        path = directory / f"{datetime.now():%Y-%m-%dT%H-%M-%S}-{os.getpid()}.jsonl"
        try:
            directory.mkdir(parents=True, exist_ok=True)
            # readable by its owner only: it names files, and command lines
            self._fd = os.open(path, _APPEND | os.O_CREAT, 0o600)
        except OSError as e:
            self.error = e
            return
        self.path = path
        self._write("run", self._header)

    def _write(self, event: str, fields: dict) -> None:
        if self._fd >= 0:
            try:
                _append(self._fd, event, {"time": _now(), **fields})
            except OSError as e:
                self.error = e


# =====================================================================
# Child side - called by the audit hook
# =====================================================================

# audit event -> what it's listed as. The other shutil events are left out:
# each is followed by the os events that do the work.
_LISTED_AS = {
    "os.rename": "move",
    "shutil.copyfile": "copy",
    "shutil.copytree": "copy",
    "_winapi.CopyFile2": "copy",
    "os.remove": "delete",
    "os.rmdir": "delete",
    "shutil.rmtree": "delete",
    "os.mkdir": "create",
    "open": "write",
    "os.truncate": "write",
    "sqlite3.connect": "write",
    "os.link": "link",
    "os.symlink": "link",
    "_winapi.CreateJunction": "link",
    "os.chmod": "attributes",
    "os.chown": "attributes",
    "os.utime": "attributes",
    "os.setxattr": "attributes",
    "os.removexattr": "attributes",
}

# The steps each of these is made of, which its own line already covers.
_STEPS = {
    "shutil.copyfile": frozenset({"write", "attributes"}),
    "shutil.copytree": frozenset({"create", "copy", "write", "link", "attributes"}),
    "shutil.rmtree": frozenset({"delete"}),
}


class ChangeList:
    """Appends to the record the runner opened. Must be created before the
    audit hook is installed, as opening the file is itself a write."""

    def __init__(self, record: str, skip: tuple[str, ...]):
        self._fd = os.open(record, _APPEND)
        self._skip = skip
        self._lock = threading.Lock()
        # The last copy or deletion listed, while its steps keep coming.
        # Nothing announces its end, so it lasts until something else
        # happens.
        self._covered: tuple[str, frozenset[str]] | None = None
        self._started: list[str] | None = None

    def program(self, event: str, argv: object) -> None:
        words = [_text(w) for w in argv] if isinstance(argv, (list, tuple)) else [_text(argv)]
        with self._lock:
            self._covered = None
            if event == "os.posix_spawn" and words == self._started:
                self._started = None
                return  # subprocess.Popen doing its work, already listed
            self._started = words if event == "subprocess.Popen" else None
            self._list("program", {"argv": words})

    def change(self, event: str, path: str, source: str | None = None) -> None:
        """`path` is what changes: the new place, for a move or a copy."""
        listed_as = _LISTED_AS.get(event)
        if listed_as is None:
            return
        paths = [path] if source is None or listed_as == "link" else [source, path]
        if all(is_under(p, self._skip) for p in paths):
            return
        with self._lock:
            if self._covered is not None:
                folder, steps = self._covered
                if listed_as in steps and is_under(path, (folder,)):
                    return
            self._covered = (path, _STEPS[event]) if event in _STEPS else None
            if listed_as == "link":
                self._list(listed_as, {"path": path, "target": source})
            elif source is not None:
                self._list(listed_as, {"from": source, "to": path})
            else:
                self._list(listed_as, {"path": path})

    def _list(self, event: str, fields: dict) -> None:
        try:
            _append(self._fd, event, fields)
        except OSError:
            pass  # a full disk must not stop a fixer halfway


def is_under(path: str, folders: tuple[str, ...]) -> bool:
    return any(path == f or path.startswith(f if f.endswith(os.sep) else f + os.sep) for f in folders)


def _text(value: object) -> str:
    return os.fsdecode(value) if isinstance(value, (str, bytes, os.PathLike)) else str(value)
