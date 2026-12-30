#!/usr/bin/env python3
"""
staleness-v1-check.py - flags direct children of --path that are too
old (mode="stale") or unexpectedly recent (mode="active"). See
staleness-v1.toml for the full param documentation.

Protocol (protocol_version 1.0, single scope):
    python staleness-v1-check.py --path <dir> --params '<json>'

stdout: exactly one JSON line - {"status": "ok"}
                               | {"status": "violation", "message": "..."}
exit code: 0 = ran fine (read stdout for the verdict)
           nonzero = this invocation is broken - stderr has why
"""

import argparse
import json
import sys

from _shared import BadParams, find_violations, format_age, read_settings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--path", required=True)
    parser.add_argument("--params", required=True)
    parser.add_argument("--fix", action="store_true")
    args = parser.parse_args()

    if args.fix:
        print(
            "error: staleness-v1-check.py has no fixing capability - invoke staleness-v1-fix.py instead",
            file=sys.stderr,
        )
        return 1

    try:
        settings = read_settings(args.params, args.path)
    except BadParams as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    violations = find_violations(settings)

    if not violations:
        print(json.dumps({"status": "ok"}))
        return 0

    shown = violations[:10]
    more = f", and {len(violations) - 10} more" if len(violations) > 10 else ""
    verb = "hasn't been touched in" if settings.mode == "stale" else "was touched only"
    parts = [f"{item.name} ({verb} {format_age(age)})" for item, age in shown]
    message = f"{len(violations)} item(s) violating '{settings.mode}' threshold of {settings.threshold}: {', '.join(parts)}{more}"
    print(json.dumps({"status": "violation", "message": message}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
