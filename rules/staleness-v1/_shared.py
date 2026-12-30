"""
_shared.py - detection logic shared by staleness-v1-check.py and
staleness-v1-fix.py. Not a rule script itself (no -check.py/-fix.py
naming, so discovery.py never touches it).
"""

from __future__ import annotations

import calendar
import errno
import fnmatch
import json
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

DURATION_PATTERN = re.compile(r"^(\d+)([dwm])$")
DURATION_SECONDS = {"d": 86400, "w": 7 * 86400, "m": 30 * 86400}


def parse_duration(value: str) -> int:
    """'90d' -> seconds. Matches this project's established duration
    format: <n><unit>, no space, d/w/m."""
    m = DURATION_PATTERN.match(str(value).strip())
    if not m:
        raise ValueError(f"not a recognized duration (expected e.g. '90d', '2w', '3m'): {value!r}")
    number, unit = m.groups()
    return int(number) * DURATION_SECONDS[unit]


def resolve_destination(destination: str, root: Path, now: float | None = None) -> Path:
    """Where the fixer moves a violating item.

    strftime placeholders are expanded against the current time, so a
    dated destination names a different folder as time passes -
    "_arch/%Y" files each archived item under the year it was archived,
    which is what an archive "separated by year" actually needs. A value
    with no placeholder renders to itself, which is every attachment
    written before this was added.

    A relative value resolves against root's PARENT - root is the
    scanned folder, so a sibling archive is the common case. An absolute
    or `~`-relative value is used as-is, which is how you point the
    fixer at the OS trash folder instead of an archive."""
    stamp = time.localtime(now if now is not None else time.time())
    path = Path(time.strftime(destination, stamp)).expanduser()
    return path if path.is_absolute() else root.parent / path


NUMERIC_DIRECTIVES = "CdGgHIjklMmSsUuVWwYy"
NAMED_DIRECTIVES = {
    "a": calendar.day_abbr, "A": calendar.day_name, "b": calendar.month_abbr, "B": calendar.month_name,
}  # fmt: skip


def dated_name_pattern(template: str) -> re.Pattern:
    """Matches a folder name `template` renders to on any day, not only
    today, so that yesterday's archive is recognized too."""
    regex = ""
    for part in re.split(r"(%[-_0^#]?[A-Za-z%])", template):
        if part == "%%":
            regex += "%"
        elif not re.fullmatch(r"%[-_0^#]?[A-Za-z]", part):
            regex += re.escape(part)
        elif part[-1] in NUMERIC_DIRECTIVES:
            regex += r"\d+"
        elif part[-1] in NAMED_DIRECTIVES:
            regex += "(?:" + "|".join(re.escape(n) for n in NAMED_DIRECTIVES[part[-1]] if n) + ")"
        else:
            regex += re.escape(time.strftime(part))
    return re.compile(regex)


def own_archive(destination: str, root: Path) -> re.Pattern | None:
    """The names, directly in root, of the folder an archive inside root
    lives in - for a dated one, on any day. None when it's elsewhere."""
    path = Path(destination).expanduser()
    path = path if path.is_absolute() else root.parent / path
    dated = next((i for i, part in enumerate(path.parts) if "%" in part), len(path.parts))
    resolved = Path(*path.parts[:dated]).resolve().joinpath(*path.parts[dated:])
    # as written too: an archive that is a link leads out of root
    for candidate, base in ((path, root), (resolved, root.resolve())):
        if candidate != base and candidate.is_relative_to(base):
            return dated_name_pattern(candidate.relative_to(base).parts[0])
    return None


class BadParams(Exception):
    """A problem with the attachment, not with the filesystem - both
    scripts exit nonzero with the reason on stderr."""


@dataclass
class Settings:
    root: Path
    mode: str
    threshold: str
    threshold_seconds: int
    basis: str
    exclude: list
    destination: str
    create_destination: bool


def read_settings(raw_params: str, path: str) -> Settings:
    """Parse and validate one attachment. Shared, so the fixer can't act on
    one the checker rejects. An absent `destination` is left to the fixer,
    the only one that needs it."""
    try:
        params = json.loads(raw_params)
    except json.JSONDecodeError as e:
        raise BadParams(f"--params is not valid JSON: {e}") from e

    mode = params.get("mode")
    if mode not in ("stale", "active"):
        raise BadParams(f"mode must be 'stale' or 'active', got {mode!r}")

    threshold = params.get("threshold")
    if not threshold:
        raise BadParams("threshold is required")
    try:
        threshold_seconds = parse_duration(threshold)
    except ValueError as e:
        raise BadParams(str(e)) from e

    basis = params.get("basis", "mtime")
    if basis not in ("mtime", "atime"):
        raise BadParams(f"basis must be 'mtime' or 'atime', got {basis!r}")

    exclude = params.get("exclude", [])
    if not isinstance(exclude, list) or not all(isinstance(g, str) for g in exclude):
        raise BadParams("exclude must be a list of glob strings")

    destination = params.get("destination", "")
    if not isinstance(destination, str):
        raise BadParams("destination must be a string")

    create_destination = params.get("create_destination", False)
    if not isinstance(create_destination, bool):
        raise BadParams("create_destination must be a boolean")

    root = Path(path)
    if not root.is_dir():
        raise BadParams(f"--path is not a directory: {root}")

    return Settings(
        root=root,
        mode=mode,
        threshold=threshold,
        threshold_seconds=threshold_seconds,
        basis=basis,
        exclude=exclude,
        destination=destination,
        create_destination=create_destination,
    )


def effective_timestamp(item: Path, basis: str) -> float:
    """The timestamp used to judge one direct child's staleness. A file
    uses its own timestamp. A folder uses the MOST RECENT timestamp
    among every file recursively inside it (a folder's own mtime often
    only reflects direct-listing changes, not deep edits) - falling
    back to the folder's own timestamp only if it's entirely empty."""
    stat_attr = "st_atime" if basis == "atime" else "st_mtime"

    if not item.is_dir():
        # a file, or a link that doesn't lead to a folder - a dangling one
        # included, judged by the link itself rather than failing the run
        try:
            return getattr(item.stat(), stat_attr)
        except OSError:
            return getattr(item.lstat(), stat_attr)

    newest = None
    for f in item.rglob("*"):
        if f.is_file():
            try:
                ts = getattr(f.stat(), stat_attr)
            except OSError:
                continue
            if newest is None or ts > newest:
                newest = ts
    if newest is not None:
        return newest
    return getattr(item.stat(), stat_attr)


def find_violations(settings: Settings) -> list:
    """Returns [(item_path, age_seconds), ...] for every direct child of
    root that violates `mode` against the threshold. An archive kept
    inside root is not one of them: everything in it is old."""
    now = time.time()
    archive = own_archive(settings.destination, settings.root) if settings.destination else None
    violations = []
    for item in sorted(settings.root.iterdir()):
        if any(fnmatch.fnmatch(item.name, p) for p in settings.exclude):
            continue
        if archive and archive.fullmatch(item.name) and item.is_dir():
            continue
        age = now - effective_timestamp(item, settings.basis)

        if settings.mode == "stale" and age > settings.threshold_seconds:
            violations.append((item, age))
        elif settings.mode == "active" and age < settings.threshold_seconds:
            violations.append((item, age))

    return violations


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif os.path.lexists(path):
        path.unlink()


# How long nothing may have changed in a partial copy before it counts as
# abandoned. Another run may still be writing a younger one.
ABANDONED_SECONDS = 3600


def _fsync(path: Path, drive_cache: bool = False) -> None:
    """Wait until `path` is on the disk, not just in memory. An error means
    the disk didn't take it, unless its filesystem has no such request.

    macOS leaves data in the drive's own cache unless asked for that too,
    which is slow and covers everything written before it, so it is asked
    for once, last."""
    windows = os.name == "nt"
    if windows and path.is_dir():
        return  # no such thing there
    try:
        fd = os.open(path, os.O_RDWR if windows else os.O_RDONLY)
    except PermissionError:
        if windows:
            return  # read-only, and Windows won't delete such an original either
        raise
    try:
        os.fsync(fd)
        if drive_cache and sys.platform == "darwin":
            import fcntl

            try:
                fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
            except OSError:
                pass  # not every filesystem has it
    except OSError as e:
        if e.errno not in (errno.EINVAL, errno.ENOTSUP):
            raise
    finally:
        os.close(fd)


def _flush(path: Path) -> None:
    """_fsync for a file, or a folder and everything in it. After the whole
    copy rather than file by file: the disk is then mostly done already."""
    if path.is_dir() and not path.is_symlink():
        for folder, _, files in os.walk(path):
            for name in files:
                _flush(Path(folder, name))
            _fsync(Path(folder))
    elif path.is_file() and not path.is_symlink():
        _fsync(path)


def _clear_abandoned(destination: Path) -> None:
    """Remove partial copies an earlier run left for this destination when
    it was killed or the power went. Best effort: they are only clutter."""
    leftover = re.compile(re.escape(f".{destination.name}.partial-") + r"\d+")
    try:
        for path in list(destination.parent.iterdir()):
            if not leftover.fullmatch(path.name):
                continue
            # ctime, because a copy gets its original's mtime
            newest = path.lstat().st_ctime
            for folder, folders, files in os.walk(path):
                newest = max([newest, *(os.lstat(os.path.join(folder, n)).st_ctime for n in folders + files)])
            if time.time() - newest > ABANDONED_SECONDS:
                _remove(path)
    except OSError:
        pass


def move_item(item: Path, destination: Path) -> None:
    """Move so that `destination` is either complete or absent: a rename
    when both sides share a filesystem, otherwise a copy under a
    temporary sibling name, renamed into place once whole and on the disk,
    then removal of the source. Without waiting for the disk, a power cut
    or an unplugged drive could take the copy after the source is gone.
    shutil.move copies in place, so an interrupted
    cross-device move left a partial tree under the real name - and every
    later run then refused to overwrite it.

    Moving a folder into itself is refused: the copy would land inside the
    source, and be removed along with it. find_violations never asks for
    that; this is for the day it does."""
    if item.is_dir() and not item.is_symlink() and destination.parent.resolve().is_relative_to(item.resolve()):
        raise OSError(f"cannot move {item} into itself ({destination})")
    try:
        os.rename(item, destination)
        return
    except OSError as e:
        # Any other failure would hit the removal too, after the copy
        if e.errno != errno.EXDEV or os.path.lexists(destination):
            raise
    _clear_abandoned(destination)
    partial = destination.with_name(f".{destination.name}.partial-{os.getpid()}")
    try:
        if item.is_dir() and not item.is_symlink():
            shutil.copytree(item, partial, symlinks=True)
        else:
            shutil.copy2(item, partial, follow_symlinks=False)
        _flush(partial)
        os.replace(partial, destination)
    except BaseException:
        try:
            _remove(partial)
        except OSError:
            pass
        raise
    _fsync(destination.parent, drive_cache=True)  # the rename
    _remove(item)


def format_age(seconds: float) -> str:
    days = seconds / 86400
    if days >= 1:
        return f"{days:.0f}d"
    return f"{seconds / 3600:.1f}h"
