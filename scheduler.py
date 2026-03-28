"""
Scheduler — runs the content agent automatically on a configured interval.

Usage:
  python scheduler.py           # Run on schedule (every N hours from .env)
  python scheduler.py --now     # Run immediately then keep scheduling
"""

import sys
import logging
import schedule
import time

from config import Config
import agent

logger = logging.getLogger("scheduler")


def run_job():
    logger.info("Scheduled run triggered")
    try:
        agent.run()
    except Exception as e:
        logger.error(f"Agent run failed: {e}", exc_info=True)


def start(run_immediately: bool = False):
    hours = Config.SCHEDULE_HOURS
    logger.info(f"Scheduler started — running every {hours} hour(s)")

    if run_immediately:
        logger.info("Running immediately (--now flag)")
        run_job()

    schedule.every(hours).hours.do(run_job)

    logger.info("Waiting for next scheduled run... (Ctrl+C to stop)")
    while True:
        schedule.run_pending()
        time.sleep(60)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    run_now = "--now" in sys.argv
    start(run_immediately=run_now)
