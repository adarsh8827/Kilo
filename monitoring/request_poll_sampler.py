"""Background CPU/GPU snapshots for the full query window (between graph start and end)."""

from __future__ import annotations

import threading
from typing import Any

from monitoring.sampler import take_snapshot


class RequestPollSampler:
    """Daemon thread: take_snapshot on an interval until stop_and_collect().

    Samples are tagged ``poll_<n>`` so fold_trace_to_demo_perf can merge them
    into during/peak calculations.
    """

    def __init__(self, demo_gpu_ids: list[int], interval_sec: float) -> None:
        self._gids = [int(x) for x in demo_gpu_ids] if demo_gpu_ids else [0]
        self._interval = max(0.05, float(interval_sec))
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._rows: list[dict[str, Any]] = []
        self._n = 0
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return

        def _run() -> None:
            while not self._stop.is_set():
                snap = take_snapshot(self._gids)
                row = {"phase": f"poll_{self._n}", "sample": snap}
                self._n += 1
                with self._lock:
                    self._rows.append(row)
                if self._stop.wait(self._interval):
                    break

        t = threading.Thread(target=_run, name="demo_monitor_poll", daemon=True)
        self._thread = t
        t.start()

    def stop_and_collect(self) -> list[dict[str, Any]]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None
        with self._lock:
            out = list(self._rows)
        return out
