from __future__ import annotations

import time
from typing import Any

from monitoring.gpu_metrics import sample_all_gpus_nvml, sample_gpu
from monitoring.process_metrics import sample_process_metrics


def _normalize_gpu_ids(demo_gpu_ids: int | list[int] | None) -> list[int]:
    if demo_gpu_ids is None:
        return []
    if isinstance(demo_gpu_ids, int):
        return [demo_gpu_ids]
    return [int(x) for x in demo_gpu_ids]


def take_snapshot(
    demo_gpu_ids: int | list[int] | None,
    *,
    include_all_gpus: bool = False,
    cpu_interval: float = 0.1,
) -> dict[str, Any]:
    """
    Merge process/system CPU memory with one or more demo GPUs (NVML / nvidia-smi).

    ``gpu`` mirrors the first monitored card for backward compatibility.
    ``gpus_monitored`` holds every index in ``demo_gpu_ids``.
    """
    proc = sample_process_metrics(cpu_interval=cpu_interval)
    ids = _normalize_gpu_ids(demo_gpu_ids)
    out: dict[str, Any] = {
        "ts": time.time(),
        **proc,
        "gpu": None,
        "gpus_monitored": [],
        "gpus_all": None,
    }
    if not ids:
        if include_all_gpus:
            all_g = sample_all_gpus_nvml()
            out["gpus_all"] = all_g
        return out
    monitored = [sample_gpu(int(i)) for i in ids]
    out["gpus_monitored"] = monitored
    out["gpu"] = monitored[0] if monitored else None
    if include_all_gpus:
        all_g = sample_all_gpus_nvml()
        if not all_g and out["gpu"] and out["gpu"].get("source") == "nvidia_smi":
            out["gpus_all"] = monitored
        else:
            out["gpus_all"] = all_g
    return out
