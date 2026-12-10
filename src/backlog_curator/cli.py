"""Command line interface for the synthetic assessment and release checks."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from . import __version__
from .config import UnsupportedConfigVersion, load_config, load_task
from .release_check import check_source
from .review import review_for


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="backlog-curator")
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    assess = commands.add_parser("assess", help="assess a synthetic task")
    assess.add_argument("--config", type=Path, required=True)
    assess.add_argument("task", type=Path)
    release = commands.add_parser(
        "check-release", help="check public source and examples"
    )
    release.add_argument("source", type=Path)
    args = parser.parse_args(argv)

    if args.command == "check-release":
        try:
            problems = check_source(args.source)
        except OSError:
            parser.exit(1, "could not read release source\n")
        if problems:
            print("\n".join(problems), file=sys.stderr)
            return 1
        print("Public source and reviewed examples passed.")
        return 0

    try:
        config = load_config(args.config)
        assessment = load_task(args.task)
    except UnsupportedConfigVersion:
        parser.error("unsupported configuration schema version")
    except (OSError, KeyError, TypeError, ValueError):
        parser.error("invalid template or task input")
    if config.ports.evidence != "synthetic" or "assessor" not in config.roles:
        parser.error(
            "synthetic assessment requires the assessor role and synthetic evidence"
        )
    review = review_for(assessment)
    print(
        json.dumps(
            {
                "assessment": asdict(assessment),
                "review": asdict(review) if review else None,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
