"""Atomic JSON persistence and in-process coordination for studio state."""

import json
import threading
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

JSON_LOCK = threading.RLock()


def write_json(path: Path, value: Any) -> None:
    """Replace a JSON file only after the complete new content is written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, indent=2)
        for attempt in range(3):
            try:
                temporary.replace(path)
                break
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(0.05 * (attempt + 1))
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
