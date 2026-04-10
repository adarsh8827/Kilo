from __future__ import annotations

import json
import logging
import queue
import threading
import uuid

from fastapi import FastAPI
from fastapi.responses import StreamingResponse

from main import run_query

app = FastAPI(title="CodeGraph LangGraph API")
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


def _query_payload(request_id: str, out: dict, requested_mode: str, use_llm: bool, warnings: list[str], errors: list[str]) -> dict:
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
        },
    }


@app.post("/query")
def query(body: dict) -> dict:
    request_id = str(uuid.uuid4())
    question = body.get("question", "")
    repo_id = body.get("repo_id", "default")
    commit_hash = body.get("commit_hash", "HEAD")
    requested_mode = body.get("mode", "cpu_first")
    use_llm = bool(body.get("use_llm", False))
    warnings: list[str] = []
    errors: list[str] = []

    if requested_mode not in {"cpu_first", "gpu_first", "vector_rag", "hybrid"}:
        warnings.append(f"Unknown mode '{requested_mode}', treated as cpu_first.")

    try:
        out = run_query(
            question,
            repo_id=repo_id,
            commit_hash=commit_hash,
            mode=requested_mode,
            use_llm=use_llm,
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
    logger.info(
        "request_id=%s repo_id=%s mode=%s route=%s confidence=%s",
        request_id,
        repo_id,
        requested_mode,
        out.get("route_taken"),
        out.get("router_confidence"),
    )
    return _query_payload(request_id, out, requested_mode, use_llm, warnings, errors)


@app.post("/query/stream")
def query_stream(body: dict):
    """SSE: `event: chunk` with token deltas, then `event: final` with full /query-shaped payload."""
    request_id = str(uuid.uuid4())
    question = body.get("question", "")
    repo_id = body.get("repo_id", "default")
    commit_hash = body.get("commit_hash", "HEAD")
    requested_mode = body.get("mode", "cpu_first")
    use_llm = bool(body.get("use_llm", False))
    warnings: list[str] = []
    errors: list[str] = []

    if requested_mode not in {"cpu_first", "gpu_first", "vector_rag", "hybrid"}:
        warnings.append(f"Unknown mode '{requested_mode}', treated as cpu_first.")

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
                mode=requested_mode,
                use_llm=use_llm,
                stream_llm=True,
                llm_stream_sink=sink,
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
        payload = _query_payload(request_id, out, requested_mode, use_llm, warnings, errors)
        _events.append(
            {
                "route_taken": out.get("route_taken"),
                "metrics": out.get("metrics", {}),
                "requested_mode": requested_mode,
            }
        )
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
    return {"total_queries": total, "kg_only": kg_only, "kg_plus_llm": llm}
