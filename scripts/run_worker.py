"""Start the separate RQ worker with the same settings and serializer as the API.

The worker keeps running through Redis outages (see app/workers/runner.py); it
exits only on Ctrl+C/SIGTERM, after --burst empties the queue, or after repeated
failures while Redis is reachable.
"""

import argparse
import logging
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.core.config import get_settings  # noqa: E402
from app.workers.runner import run_worker  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the FOOTLYTICS video-processing worker"
    )
    parser.add_argument(
        "--burst", action="store_true", help="Exit after the current queue is empty"
    )
    args = parser.parse_args()
    if os.name == "nt":
        print(
            "Run this RQ worker in Linux/WSL with a Linux Python environment. "
            "The installed RQ worker uses POSIX process APIs."
        )
        return 1
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    return run_worker(get_settings(), burst=args.burst)


if __name__ == "__main__":
    raise SystemExit(main())
