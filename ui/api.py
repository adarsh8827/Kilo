from __future__ import annotations

import json
import logging
import queue
import threading
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse

from config import get_settings
from db.schema import init_schema
from main import run_query
from state import coalesce_query_repo_scope
from monitoring.request_record import build_query_record
from monitoring.sampler import take_snapshot
from monitoring.store import get_request_record, list_recent_requests, record_request_metrics

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    init_schema()
    yield


app = FastAPI(title="CodeGraph LangGraph API", lifespan=_lifespan)
_events: list[dict] = []
logger = logging.getLogger("codegraph.ui.api")
if not logger.handlers:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


def _query_payload(
    request_id: str,
    out: dict,
    requested_mode: str,
    use_llm: bool,
    warnings: list[str],
    errors: list[str],
    *,
    effective_repo_id: str,
    effective_commit_hash: str,
) -> dict:
    return {
        "request_id": request_id,
        "answer": out.get("final_answer", ""),
        "route_taken": out.get("route_taken"),
        "router_confidence": out.get("router_confidence"),
        "metrics": out.get("metrics", {}),
        "kg_hits": out.get("kg_hits", 0),
        "raw_graph": {"kg_results": out.get("kg_results", [])},
        "evidence": out.get("kg_results", []),
        "evidence_files": out.get("evidence_files", []),
        "semantic_results": out.get("semantic_results", []),
        "llm_streamed": out.get("llm_streamed", False),
        "debug": {
            "requested_mode": requested_mode,
            "use_llm": use_llm,
            "warnings": warnings,
            "errors": errors,
            "effective_repo_id": effective_repo_id,
            "effective_commit_hash": effective_commit_hash,
        },
    }


def _maybe_record_request(
    request_id: str,
    question: str,
    requested_mode: str,
    use_llm: bool,
    out: dict,
) -> None:
    settings = get_settings()
    if not settings.demo_monitoring_enabled:
        return
    record = build_query_record(request_id, question, requested_mode, use_llm, out)
    record_request_metrics(record)


@app.post("/query")
def query(body: dict) -> dict:
    request_id = str(body.get("request_id") or uuid.uuid4())
    question = body.get("question", "")
    repo_id, commit_hash = coalesce_query_repo_scope(body.get("repo_id"), body.get("commit_hash"))
    requested_mode = body.get("mode", "cpu_first")
    use_llm = bool(body.get("use_llm", False))
    warnings: list[str] = []
    errors: list[str] = []

    _modes_ok = {"auto", "cpu_first", "gpu_first", "vector_rag", "hybrid"}
    if requested_mode not in _modes_ok:
        warnings.append(f"Unknown mode '{requested_mode}', treated as cpu_first.")
    mode_effective = requested_mode if requested_mode in _modes_ok else "cpu_first"

    try:
        out = run_query(
            question,
            repo_id=repo_id,
            commit_hash=commit_hash,
            mode=mode_effective,
            use_llm=use_llm,
            request_id=request_id,
        )
    except Exception as exc:  # noqa: BLE001
        error_msg = f"query_failed: {exc}"
        errors.append(error_msg)
        logger.exception(
            "request_id=%s repo_id=%s mode=%s query_failed",
            request_id,
            repo_id,
            requested_mode,
        )
        return {
            "request_id": request_id,
            "answer": "",
            "route_taken": "error",
            "router_confidence": 0.0,
            "metrics": {},
            "raw_graph": {},
            "evidence": [],
            "evidence_files": [],
            "kg_hits": 0,
            "semantic_results": [],
            "llm_streamed": False,
            "debug": {
                "requested_mode": requested_mode,
                "use_llm": use_llm,
                "warnings": warnings,
                "errors": errors,
            },
            "error": {"message": error_msg},
        }

    event = {
        "route_taken": out.get("route_taken"),
        "metrics": out.get("metrics", {}),
        "requested_mode": requested_mode,
    }
    _events.append(event)
    _maybe_record_request(request_id, question, requested_mode, use_llm, out)
    logger.info(
        "request_id=%s repo_id=%s mode=%s route=%s confidence=%s",
        request_id,
        repo_id,
        requested_mode,
        out.get("route_taken"),
        out.get("router_confidence"),
    )
    return _query_payload(
        request_id,
        out,
        requested_mode,
        use_llm,
        warnings,
        errors,
        effective_repo_id=repo_id,
        effective_commit_hash=commit_hash,
    )


@app.post("/query/stream")
def query_stream(body: dict):
    """SSE: `event: chunk` with token deltas, then `event: final` with full /query-shaped payload."""
    request_id = str(body.get("request_id") or uuid.uuid4())
    question = body.get("question", "")
    repo_id, commit_hash = coalesce_query_repo_scope(body.get("repo_id"), body.get("commit_hash"))
    requested_mode = body.get("mode", "cpu_first")
    use_llm = bool(body.get("use_llm", False))
    warnings: list[str] = []
    errors: list[str] = []

    _modes_ok_s = {"auto", "cpu_first", "gpu_first", "vector_rag", "hybrid"}
    if requested_mode not in _modes_ok_s:
        warnings.append(f"Unknown mode '{requested_mode}', treated as cpu_first.")
    mode_effective_s = requested_mode if requested_mode in _modes_ok_s else "cpu_first"

    chunk_q: queue.Queue = queue.Queue()
    holder: dict = {}

    def sink(text: str) -> None:
        chunk_q.put(text)

    def worker() -> None:
        try:
            out = run_query(
                question,
                repo_id=repo_id,
                commit_hash=commit_hash,
                mode=mode_effective_s,
                use_llm=use_llm,
                stream_llm=True,
                llm_stream_sink=sink,
                request_id=request_id,
            )
            holder["out"] = out
        except Exception as exc:  # noqa: BLE001
            holder["error"] = str(exc)
            logger.exception(
                "request_id=%s stream query_failed",
                request_id,
            )
        finally:
            chunk_q.put(None)

    def event_gen():
        yield f"event: meta\ndata: {json.dumps({'request_id': request_id})}\n\n"
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        while True:
            item = chunk_q.get()
            if item is None:
                break
            yield f"event: chunk\ndata: {json.dumps({'text': item})}\n\n"
        thread.join(timeout=600)
        if holder.get("error"):
            yield f"event: error\ndata: {json.dumps({'message': holder['error']})}\n\n"
            return
        out = holder.get("out") or {}
        payload = _query_payload(
            request_id,
            out,
            requested_mode,
            use_llm,
            warnings,
            errors,
            effective_repo_id=repo_id,
            effective_commit_hash=commit_hash,
        )
        _events.append(
            {
                "route_taken": out.get("route_taken"),
                "metrics": out.get("metrics", {}),
                "requested_mode": requested_mode,
            }
        )
        _maybe_record_request(request_id, question, requested_mode, use_llm, out)
        yield f"event: final\ndata: {json.dumps(payload)}\n\n"

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/metrics")
def metrics() -> dict:
    total = len(_events)
    kg_only = sum(1 for e in _events if e.get("route_taken") == "kg_only")
    llm = sum(1 for e in _events if e.get("route_taken") == "kg_plus_llm")
    return {
        "total_queries": total,
        "kg_only": kg_only,
        "kg_plus_llm": llm,
        "note": "For demo CPU/GPU snapshots use GET /metrics/live; for per-request history GET /metrics/requests",
    }


@app.get("/metrics/live")
def metrics_live() -> dict:
    settings = get_settings()
    indices = settings.demo_gpu_indices()
    snap = take_snapshot(indices, include_all_gpus=False)
    demo_gpu = snap.get("gpu") or {}
    monitored = snap.get("gpus_monitored") or []
    api_pid = snap.get("api_process_pid")
    ids_str = ",".join(str(i) for i in indices)
    return {
        "demo_monitoring_enabled": settings.demo_monitoring_enabled,
        "monitored_gpu_indices": indices,
        "dedicated_demo_gpu_index": indices[0] if indices else 0,
        "dedicated_demo_gpu_name": demo_gpu.get("name"),
        "api_process_pid": api_pid,
        "snapshot": snap,
        "gpus_monitored": monitored,
        "gpus_all": snap.get("gpus_all") or [],
        "disclaimer_card_level": (
            "GPU utilization and memory are per-card (NVML or nvidia-smi), not per-request. "
            "CPU % is for the API worker process identified by api_process_pid."
        ),
        "badge_dedicated_demo_gpu": (
            f"Monitored GPUs [{ids_str}] · API PID {api_pid} (set DEMO_GPU_IDS / DEMO_GPU_ID)."
        ),
    }


@app.get("/metrics/requests")
def metrics_requests(limit: int = 50) -> dict:
    rows = list_recent_requests(limit=limit)
    return {"count": len(rows), "requests": rows}


@app.get("/metrics/requests/{request_id}")
def metrics_request_detail(request_id: str) -> dict:
    rec = get_request_record(request_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="request_id not found")
    return rec
