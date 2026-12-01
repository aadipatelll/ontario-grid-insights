"""Command line entry point: ``python -m pipeline.cli {init-db,ingest}``."""

import argparse
import logging
import sys

import truststore

from pipeline.db import get_engine, init_db
from pipeline.ingest import run_ingest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pipeline")
    parser.add_argument("command", choices=["init-db", "ingest"])
    args = parser.parse_args(argv)
    # Verify TLS with the OS certificate store (works behind corporate/antivirus proxies).
    truststore.inject_into_ssl()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    engine = get_engine()
    init_db(engine)
    if args.command == "init-db":
        return 0

    results, checks = run_ingest(engine)
    failed_checks = [c for c in checks if not c.passed]
    for check in failed_checks:
        logging.warning(
            "Quality check failed: %s/%s (%d rows)",
            check.dataset,
            check.check_name,
            check.affected_rows,
        )
    return 1 if any(r.status == "failed" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
