#!/usr/bin/env python3
"""Run one real job or its scheduler with the explicit local environment."""
import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scheduler", action="store_true")
    args = parser.parse_args()
    os.chdir(ROOT)
    os.environ["JOB_ENV_FILE"] = str(ROOT / ".env.local")
    load_dotenv(ROOT / ".env.local", override=True)
    sys.path.insert(0, str(ROOT))
    if args.scheduler:
        import asyncio
        from scheduler import main as run_scheduler
        asyncio.run(run_scheduler())
    else:
        from job import run
        run()


if __name__ == "__main__":
    main()
