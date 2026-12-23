"""python -m app.hosting [serve | once | health]"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict

from app.core.config import get_settings
from app.core.logs import configure_logging
from app.db.session import get_sessionmaker
from app.hosting.agent import HEALTH_FILE, Agent


def _health() -> int:
    try:
        age = time.time() - HEALTH_FILE.stat().st_mtime
    except FileNotFoundError:
        return 1
    return 0 if age < 60 else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.hosting")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("serve", help="keep sites in step with the database (the default)")
    commands.add_parser("once", help="run one pass, print what it did, and exit")
    commands.add_parser("health", help="exit 0 if this agent finished a pass in the last minute")
    args = parser.parse_args(argv)

    configure_logging(get_settings())
    if args.command == "health":
        return _health()
    agent = Agent(get_settings(), get_sessionmaker())
    if args.command == "once":
        report = agent.reconcile()
        agent.register(report)
        print(json.dumps(asdict(report), default=str, indent=2))
        return 0
    agent.serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
