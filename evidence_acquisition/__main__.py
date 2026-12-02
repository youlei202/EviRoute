"""Generate and verify the benchmark reports."""

import argparse
from pathlib import Path

from .experiment import report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("report", "verify"):
        command = commands.add_parser(name)
        command.add_argument("--data", type=Path, default=Path("data"))
        command.add_argument("--results", type=Path, default=Path("results"))
    generate = commands.add_parser("generate")
    generate.add_argument("--output", type=Path, required=True)
    generate.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    if args.command == "generate":
        from .generate import generate_banks

        generate_banks(args.output, args.workers)
        print(f"Generated observation banks in {args.output}")
        return

    reports = report(args.data)
    if args.command == "verify":
        for name, content in reports.items():
            path = args.results / name
            if path.read_text(encoding="utf-8") != content:
                raise SystemExit(f"Verification mismatch in {path}")
        print(f"Verified {len(reports)} reports from the discovery and holdout banks")
    else:
        args.results.mkdir(parents=True, exist_ok=True)
        for name, content in reports.items():
            (args.results / name).write_text(content, encoding="utf-8")
        print(f"Wrote {len(reports)} reports to {args.results}")


if __name__ == "__main__":
    main()
