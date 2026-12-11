"""Small bits of state kept on disk: mostly the last good result of each online module.

When a module can't reach its service, it prints what it fetched last time, with an
"as of" note, instead of an error. Entries live in ``last_good/`` at the project root,
which OTA updates leave alone and a factory reset clears.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional, Tuple

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LAST_GOOD_DIR = PROJECT_ROOT / "last_good"


def _path(key: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", key).strip("_") or "entry"
    return LAST_GOOD_DIR / f"{safe[:120]}.json"


def save(key: str, data: Any) -> None:
    """Remember ``data`` (anything JSON can hold) as the last good result for ``key``."""
    from app import preview

    if preview.is_active():
        return  # a receipt preview must not change what prints next
    try:
        LAST_GOOD_DIR.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"saved_at": time.time(), "data": data}, default=str)
        fd, tmp = tempfile.mkstemp(dir=LAST_GOOD_DIR, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp, _path(key))
    except Exception:
        logger.warning("Could not save last good result for %s", key, exc_info=True)


def forget(key: str) -> None:
    """Delete the saved result for ``key``, if there is one."""
    try:
        _path(key).unlink(missing_ok=True)
    except Exception:
        logger.warning("Could not delete last good result for %s", key, exc_info=True)


def prune(prefix: str, max_age: timedelta) -> None:
    """Delete saved results whose key starts with ``prefix`` and are older than ``max_age``."""
    cutoff = time.time() - max_age.total_seconds()
    safe_prefix = _path(prefix).stem
    try:
        for path in LAST_GOOD_DIR.glob(f"{safe_prefix}*.json"):
            if path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
    except FileNotFoundError:
        pass
    except Exception:
        logger.warning("Could not prune last good results for %s", prefix, exc_info=True)


def load(key: str, max_age: Optional[timedelta] = None) -> Optional[Tuple[Any, datetime]]:
    """Return ``(data, saved_at)`` (UTC) for ``key``, or None if missing, unreadable or too old."""
    try:
        entry = json.loads(_path(key).read_text(encoding="utf-8"))
        saved_at = float(entry["saved_at"])
    except FileNotFoundError:
        return None
    except Exception:
        logger.warning("Ignoring unreadable last good result for %s", key, exc_info=True)
        return None
    if max_age is not None and time.time() - saved_at > max_age.total_seconds():
        return None
    return entry.get("data"), datetime.fromtimestamp(saved_at, tz=timezone.utc)
