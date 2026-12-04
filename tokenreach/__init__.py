"""tokenreach: from your own Claude Code logs, see how big the part each token-saving tool works on really is."""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .data import DataError, load_prices, load_tools, rtk_rules
from .logs import find_logs, scan
from .report import render_text, summarize

DEFAULT_PATH = Path.home() / ".claude" / "projects"
MAX_DAYS = 3650


def days_type(text):
    """--days must be a whole number from 1 to 3650; anything else is a usage error (exit code 2)."""
    try:
        days = int(text)
    except ValueError:
        days = 0
    if not 1 <= days <= MAX_DAYS:
        raise argparse.ArgumentTypeError(f"must be a whole number from 1 to {MAX_DAYS}")
    return days


def build_parser():
    parser = argparse.ArgumentParser(prog="tokenreach", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("report", help="print a short summary of cost and the part each kind of tool works on")
    rep.add_argument("--path", type=Path, default=DEFAULT_PATH,
                     help="log directory, or one .jsonl file (a single file is read whatever its date)")
    rep.add_argument("--days", type=days_type, default=30,
                     help=f"in a directory, only files modified in the last N days (1 to {MAX_DAYS}, default 30)")
    rep.add_argument("--full", action="store_true", help="print every breakdown and the known tools")
    rep.add_argument("--json", action="store_true", help="print JSON instead of text")
    rep.add_argument("--data", type=Path, help="extra tools file (distributed separately), same format as tools.toml")
    rep.add_argument("--debug", action="store_true", help="show full details if something unexpected fails")
    return parser


def run(args, parser):
    path = args.path.expanduser()
    if not path.exists():
        parser.error("--path does not exist")
    tools = load_tools(args.data)
    days = None if path.is_file() else args.days
    files, unlisted = ([path], 0) if days is None else find_logs(path, days)
    tally = scan(files, load_prices(), rtk_rules(tools))
    summary = summarize(tally, len(files), unlisted, days, tools)
    if hasattr(sys.stdout, "reconfigure"):  # legacy Windows code pages cannot print some characters in tool data
        sys.stdout.reconfigure(errors="replace")
    if args.json:
        summary["generated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        print(json.dumps(summary, indent=2))
    else:
        print(render_text(summary, full=args.full))
    return 0


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return run(args, parser)
    except DataError as e:
        print(f"tokenreach: --data file: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # last line of defence: print no paths and no traceback unless asked
        if args.debug:
            raise
        print(f"tokenreach: unexpected error ({type(e).__name__}). Run again with --debug for details.",
              file=sys.stderr)
        return 1
