"""Build or resume the persistent ICD-10 pgvector index."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time

from src.icd.index import DEFAULT_CACHE_PATH, DEFAULT_SOURCE_PATH, ICDCatalogIndex
from src.icd.postgres_dense import Icd10PgVectorIndexer


def _configure_logging(debug: bool) -> None:
    logger = logging.getLogger("src.icd")
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    if logger.handlers:
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger.addHandler(handler)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build or resume the ICD-10 pgvector index")
    parser.add_argument("--source", default=str(DEFAULT_SOURCE_PATH))
    parser.add_argument("--index-cache", default=str(DEFAULT_CACHE_PATH))
    parser.add_argument("--debug", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args()

    _configure_logging(args.debug)
    started = time.perf_counter()
    index = ICDCatalogIndex.ensure(args.source, args.index_cache)
    try:
        report = Icd10PgVectorIndexer().run(index)
    finally:
        index.close()
    report["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
