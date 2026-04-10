from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

_MAX = 200
_lock = threading.Lock()
_recent: deque[dict[str, Any]] = deque(maxlen=_MAX)
_by_id: dict[str, dict[str, Any]] = {}


def record_request_metrics(record: dict[str, Any]) -> None:
    """Append to ring buffer and index by request_id."""
    rid = record.get("request_id")
    if not rid:
        return
    with _lock:
        rec = {**record, "recorded_at": time.time()}
        _recent.append(rec)
        _by_id[str(rid)] = rec
        valid = {str(r.get("request_id")) for r in _recent if r.get("request_id")}
        for k in list(_by_id.keys()):
            if k not in valid:
                del _by_id[k]


def list_recent_requests(limit: int = 50) -> list[dict[str, Any]]:
    with _lock:
        items = list(_recent)
    items.reverse()
    return items[: max(0, min(limit, 500))]


def get_request_record(request_id: str) -> dict[str, Any] | None:
    with _lock:
        return _by_id.get(request_id)
