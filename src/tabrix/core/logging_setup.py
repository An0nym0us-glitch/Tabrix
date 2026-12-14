"""Application logging: rotating file in ``data/logs`` plus stderr."""
from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path


def setup_logging(logs_dir: Path, level: int = logging.INFO) -> Path | None:
    root = logging.getLogger()
    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    if not any(isinstance(h, logging.StreamHandler) and getattr(h, "_tabrix", False) for h in root.handlers):
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(fmt)
        stream.setLevel(logging.WARNING)
        stream._tabrix = True  # type: ignore[attr-defined]
        root.addHandler(stream)

    log_file = logs_dir / "tabrix.log"
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(log_file, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)
        return log_file
    except OSError as exc:
        logging.getLogger(__name__).warning("File logging disabled: %s", exc)
        return None
