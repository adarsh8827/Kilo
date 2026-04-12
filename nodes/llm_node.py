from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

import httpx

from config import get_settings

StreamSink = Callable[[str], None] | None


def _ollama_chat_stream(
    client: httpx.Client,
    base_url: str,
    model: str,
    prompt: str,
    sink: StreamSink,
) -> str:
    parts: list[str] = []
    with client.stream(
        "POST",
        f"{base_url.rstrip('/')}/api/chat",
        json={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": True,
        },
    ) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line:
                continue
            try:
                obj: dict[str, Any] = json.loads(line)
            except json.JSONDecodeError:
                continue
            piece = (obj.get("message") or {}).get("content") or ""
            if piece:
                parts.append(piece)
                if sink:
                    sink(piece)
    return "".join(parts)


def _openai_compatible_stream(
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
    model: str,
    prompt: str,
    sink: StreamSink,
) -> str:
    parts: list[str] = []
    with client.stream(
        "POST",
        url,
        json={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": True,
        },
        headers=headers,
    ) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line:
                continue
            if isinstance(line, bytes):
                line_s = line.decode("utf-8", errors="replace")
            else:
                line_s = line
            if line_s == "data: [DONE]":
                break
            if not line_s.startswith("data: "):
                continue
            payload = line_s[6:].strip()
            try:
                obj: dict[str, Any] = json.loads(payload)
            except json.JSONDecodeError:
                continue
            for ch in obj.get("choices") or []:
                delta = ch.get("delta") or {}
                piece = delta.get("content") or ""
                if piece:
                    parts.append(piece)
                    if sink:
                        sink(piece)
    return "".join(parts)


def llm_node(state: dict) -> dict:
    settings = get_settings()
    provider = settings.llm_provider
    q = state.get("query", "")
    evidence = state.get("kg_results", [])[:10]
    use_stream = bool(state.get("stream_llm"))
    sink: StreamSink = state.get("llm_stream_sink")
    intent = (state.get("router_intent") or "").strip()

    if provider == "none":
        # Empty response lets synthesiser fall back to KG-grounded formatting (same as audit fix).
        return {"llm_response": "", "llm_skipped_no_provider": True, "t_after_llm": time.perf_counter()}

    ev_lines: list[str] = []
    for r in evidence:
        ev_lines.append(
            f"{r.get('type')}:{r.get('fqn')} @ {r.get('file_path')}:{r.get('start_line')}"
        )
    ev_compact = "; ".join(ev_lines) if ev_lines else "(no KG rows)"

    prompt = (
        "Answer using the KG evidence below. Cite symbols and file:line when possible.\n"
        f"Intent: {intent or 'semantic'}\n"
        f"Question: {q}\n"
        f"Evidence: {ev_compact}\n"
    )
    gpu_util = None
    streamed = False
    try:
        verify_ssl = False if settings.llm_force_insecure_ssl else True
        if provider == "ollama":
            with httpx.Client(timeout=settings.llm_timeout_ms / 1000.0, verify=verify_ssl) as client:
                if use_stream and sink is not None:
                    content = _ollama_chat_stream(
                        client,
                        settings.ollama_base_url,
                        settings.ollama_model,
                        prompt,
                        sink,
                    )
                    streamed = True
                else:
                    r = client.post(
                        f"{settings.ollama_base_url.rstrip('/')}/api/chat",
                        json={
                            "model": settings.ollama_model,
                            "messages": [{"role": "user", "content": prompt}],
                            "stream": False,
                        },
                    )
                    r.raise_for_status()
                    content = (r.json().get("message") or {}).get("content", "")
                try:
                    ps = client.get(f"{settings.ollama_base_url.rstrip('/')}/api/ps")
                    if ps.status_code == 200:
                        gpu_util = len((ps.json() or {}).get("models", []))
                except Exception:  # noqa: BLE001
                    gpu_util = None
                out: dict[str, Any] = {
                    "llm_response": content,
                    "t_after_llm": time.perf_counter(),
                    "gpu_util_hint": gpu_util,
                }
                if streamed:
                    out["llm_streamed"] = True
                return out

        if provider == "local_oss":
            with httpx.Client(timeout=settings.llm_timeout_ms / 1000.0, verify=verify_ssl) as client:
                hdrs = {"Content-Type": "application/json"}
                if settings.local_oss_api_key:
                    hdrs["Authorization"] = f"Bearer {settings.local_oss_api_key}"
                url = f"{settings.local_oss_base_url.rstrip('/')}/chat/completions"
                if use_stream and sink is not None:
                    content = _openai_compatible_stream(
                        client,
                        url,
                        hdrs,
                        settings.local_oss_model,
                        prompt,
                        sink,
                    )
                    streamed = True
                else:
                    r = client.post(
                        url,
                        json={
                            "model": settings.local_oss_model,
                            "messages": [{"role": "user", "content": prompt}],
                        },
                        headers=hdrs,
                    )
                    r.raise_for_status()
                    content = r.json()["choices"][0]["message"]["content"]
                out = {
                    "llm_response": content,
                    "t_after_llm": time.perf_counter(),
                    "gpu_util_hint": gpu_util,
                }
                if streamed:
                    out["llm_streamed"] = True
                return out

        with httpx.Client(timeout=settings.llm_timeout_ms / 1000.0, verify=verify_ssl) as client:
            headers = {"Content-Type": "application/json"}
            if settings.openai_api_key:
                headers["Authorization"] = f"Bearer {settings.openai_api_key}"
            url = f"{settings.openai_base_url.rstrip('/')}/chat/completions"
            if use_stream and sink is not None:
                content = _openai_compatible_stream(
                    client,
                    url,
                    headers,
                    settings.openai_model,
                    prompt,
                    sink,
                )
                streamed = True
            else:
                r = client.post(
                    url,
                    json={"model": settings.openai_model, "messages": [{"role": "user", "content": prompt}]},
                    headers=headers,
                )
                r.raise_for_status()
                content = r.json()["choices"][0]["message"]["content"]
            out = {
                "llm_response": content,
                "t_after_llm": time.perf_counter(),
                "gpu_util_hint": gpu_util,
            }
            if streamed:
                out["llm_streamed"] = True
            return out
    except Exception as e:  # noqa: BLE001
        return {
            "llm_response": f"LLM call failed: {e}",
            "t_after_llm": time.perf_counter(),
            "gpu_util_hint": gpu_util,
        }
