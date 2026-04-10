from __future__ import annotations

import shutil
import subprocess
from typing import Any

_nvml_initialized = False


def _nvml_safe_init() -> bool:
    global _nvml_initialized  # noqa: PLW0603
    if _nvml_initialized:
        return True
    try:
        import pynvml  # type: ignore[import-untyped]

        pynvml.nvmlInit()
        _nvml_initialized = True
        return True
    except Exception:  # noqa: BLE001
        return False


def sample_gpu_nvml(gpu_index: int) -> dict[str, Any]:
    """Single GPU via NVML. Returns util %, memory, temp, name."""
    out: dict[str, Any] = {
        "index": gpu_index,
        "name": None,
        "util_pct": None,
        "mem_used_mb": None,
        "mem_total_mb": None,
        "temp_c": None,
        "source": "nvml",
        "error": None,
    }
    if not _nvml_safe_init():
        out["source"] = "unavailable"
        out["error"] = "nvml_init_failed"
        return out
    try:
        import pynvml  # type: ignore[import-untyped]

        n = pynvml.nvmlDeviceGetCount()
        if gpu_index < 0 or gpu_index >= n:
            out["error"] = f"gpu_index_out_of_range (count={n})"
            return out
        handle = pynvml.nvmlDeviceGetHandleByIndex(gpu_index)
        out["name"] = pynvml.nvmlDeviceGetName(handle).decode("utf-8", errors="replace")
        try:
            util = pynvml.nvmlDeviceGetUtilizationRates(handle)
            out["util_pct"] = float(util.gpu)
        except Exception:  # noqa: BLE001
            pass
        try:
            mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
            out["mem_used_mb"] = round(mem.used / (1024 * 1024), 1)
            out["mem_total_mb"] = round(mem.total / (1024 * 1024), 1)
        except Exception:  # noqa: BLE001
            pass
        try:
            temp = pynvml.nvmlDeviceGetTemperature(handle, pynvml.NVML_TEMPERATURE_GPU)
            out["temp_c"] = int(temp)
        except Exception:  # noqa: BLE001
            pass
    except Exception as e:  # noqa: BLE001
        out["source"] = "unavailable"
        out["error"] = str(e)
    return out


def sample_all_gpus_nvml() -> list[dict[str, Any]]:
    if not _nvml_safe_init():
        return []
    try:
        import pynvml  # type: ignore[import-untyped]

        n = pynvml.nvmlDeviceGetCount()
        return [sample_gpu_nvml(i) for i in range(n)]
    except Exception:  # noqa: BLE001
        return []


def sample_gpu_nvidia_smi(gpu_index: int) -> dict[str, Any]:
    """Parse nvidia-smi CSV for one GPU index."""
    out: dict[str, Any] = {
        "index": gpu_index,
        "name": None,
        "util_pct": None,
        "mem_used_mb": None,
        "mem_total_mb": None,
        "temp_c": None,
        "source": "nvidia_smi",
        "error": None,
    }
    smi = shutil.which("nvidia-smi")
    if not smi:
        out["error"] = "nvidia-smi not in PATH"
        return out
    try:
        proc = subprocess.run(
            [
                smi,
                "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode != 0:
            out["error"] = proc.stderr.strip() or "nvidia-smi failed"
            return out
        lines = [ln.strip() for ln in proc.stdout.strip().splitlines() if ln.strip()]
        for ln in lines:
            parts = [p.strip() for p in ln.split(",")]
            if len(parts) < 6:
                continue
            try:
                idx = int(parts[0])
            except ValueError:
                continue
            if idx != gpu_index:
                continue
            out["name"] = parts[1]
            try:
                out["util_pct"] = float(parts[2])
            except ValueError:
                pass
            try:
                out["mem_used_mb"] = float(parts[3])
                out["mem_total_mb"] = float(parts[4])
            except ValueError:
                pass
            try:
                out["temp_c"] = int(float(parts[5]))
            except ValueError:
                pass
            return out
        out["error"] = f"no row for gpu_index={gpu_index}"
    except subprocess.TimeoutExpired:
        out["error"] = "nvidia-smi timeout"
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)
    return out


def sample_gpu(gpu_index: int) -> dict[str, Any]:
    """NVML first, then nvidia-smi."""
    g = sample_gpu_nvml(gpu_index)
    if g.get("error") == "gpu_index_out_of_range (count=0)" or (
        isinstance(g.get("error"), str) and "out_of_range" in g["error"]
    ):
        return g
    if g.get("util_pct") is not None or g.get("mem_used_mb") is not None:
        return g
    if g.get("source") == "nvml" and not g.get("error"):
        return g
    fallback = sample_gpu_nvidia_smi(gpu_index)
    if fallback.get("error") and g.get("error"):
        return {**g, "fallback_error": fallback.get("error")}
    return fallback
