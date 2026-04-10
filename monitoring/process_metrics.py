from __future__ import annotations

import os

import psutil

# First Process.cpu_percent(None) is meaningless; prime once per worker process.
_psutil_cpu_percent_primed = False


def sample_process_metrics(*, cpu_interval: float = 0.1) -> dict[str, float | None]:
    """Current process and system CPU/memory.

    Process ``cpu_percent(interval=None)`` returns CPU used **since the last call** on
    this process object. We prime once at startup so the first snapshot is not garbage.

    We intentionally **do not** use ``interval=0.1`` here: that blocks inside the sampler
    and measures the worker while it is mostly **sleeping in psutil**, which reads ~0% and
    does not reflect work done in the previous graph node.

    The API worker can still show low % while GPUs are busy: LLM inference is usually
    another process (Ollama, vLLM, etc.).
    """
    global _psutil_cpu_percent_primed  # noqa: PLW0603
    proc = psutil.Process(os.getpid())
    try:
        if not _psutil_cpu_percent_primed:
            proc.cpu_percent(interval=None)
            _psutil_cpu_percent_primed = True
        api_cpu = float(proc.cpu_percent(interval=None))
    except Exception:  # noqa: BLE001
        api_cpu = None
    try:
        rss = proc.memory_info().rss
        api_mem_mb = round(rss / (1024 * 1024), 2)
    except Exception:  # noqa: BLE001
        api_mem_mb = None
    try:
        sys_cpu = float(psutil.cpu_percent(interval=None))
    except Exception:  # noqa: BLE001
        sys_cpu = None
    try:
        vm = psutil.virtual_memory()
        sys_mem_pct = float(vm.percent)
    except Exception:  # noqa: BLE001
        sys_mem_pct = None
    return {
        "api_process_pid": int(os.getpid()),
        "api_process_cpu_pct": api_cpu,
        "api_process_mem_mb": api_mem_mb,
        "system_cpu_pct": sys_cpu,
        "system_mem_pct": sys_mem_pct,
    }
