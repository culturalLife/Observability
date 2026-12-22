"""
app/services/clustering/cluster_service.py
-------------------------------------------
In-process orchestrator and state manager for the v2 trace-level
observability clustering pipeline.
"""

from __future__ import annotations

import json
import logging
import multiprocessing
import os
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
from sklearn.decomposition import PCA

from app.core.config import _BACKEND_DIR, MISTRAL_API_KEY, MISTRAL_BASE_URL

log = logging.getLogger("mistral_obs.clustering.service")


# ── Configuration ─────────────────────────────────────────────────────────────
CLUSTER_CACHE_TTL_S: int = int(os.environ.get("CLUSTER_CACHE_TTL_SECONDS", "86400"))  # 24 hours
CLUSTER_MAX_TRACES: int = int(os.environ.get("CLUSTER_MAX_TRACES", "500"))   # max traces to pass through the pipeline
CLUSTER_MAX_SPANS: int = int(os.environ.get("CLUSTER_MAX_SPANS", "5000"))    # safety ceiling on total spans (rarely hit)
CLUSTER_DATE_WINDOW_DAYS: int = 30      # fetch spans from last 30 days

# Runtime cache (gitignored). Anchored to backend/ so it doesn't depend on the working directory.
_CACHE_FILE = Path(os.environ.get("CLUSTER_CACHE_PATH") or _BACKEND_DIR / "data" / "cluster_cache.json")


# ── State ──────────────────────────────────────────────────────────────────────

@dataclass
class ClusterPipelineState:
    status: str = "idle"                        # idle | running | done | error
    stage: Optional[str] = None                 # fetching | rolling_up | embedding | triaging | facet_extraction | clustering | done
    result: Optional[Dict[str, Any]] = None     # raw v2 pipeline output dict
    error: Optional[str] = None
    started_at: Optional[float] = None
    completed_at: Optional[float] = None


_state = ClusterPipelineState()
_state_lock = threading.Lock()


# ── Disk persistence helpers ──────────────────────────────────────────────────

def _save_to_disk(result: Dict[str, Any], completed_at: float) -> None:
    try:
        _CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _CACHE_FILE.with_suffix(".tmp")
        payload = {"completed_at": completed_at, "result": result}
        tmp.write_text(json.dumps(payload, default=str), encoding="utf-8")
        tmp.replace(_CACHE_FILE)
        log.info("[cluster_service] Result persisted to disk (%s).", _CACHE_FILE)
    except Exception as exc:
        log.warning("[cluster_service] Failed to write disk cache: %s", exc)


def _load_from_disk() -> bool:
    try:
        if not _CACHE_FILE.exists():
            return False
        payload = json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
        completed_at: float = float(payload.get("completed_at", 0))
        age = time.time() - completed_at
        if age > CLUSTER_CACHE_TTL_S:
            log.info("[cluster_service] Disk cache expired (%.0fs old > %ds TTL).", age, CLUSTER_CACHE_TTL_S)
            return False

        with _state_lock:
            _state.status = "done"
            _state.stage = "done"
            _state.result = payload.get("result")
            _state.completed_at = completed_at
            _state.error = None

        log.info("[cluster_service] Restored fresh result from disk cache (%.0fs old).", age)
        return True
    except Exception as exc:
        log.warning("[cluster_service] Failed to read disk cache: %s", exc)
        return False


_load_from_disk()


# ── Public API ─────────────────────────────────────────────────────────────────

def get_cluster_state() -> ClusterPipelineState:
    return _state


def trigger_pipeline(force: bool = False) -> bool:
    with _state_lock:
        if _state.status == "running":
            log.debug("[cluster_service] Pipeline already running — skipping trigger.")
            return False

        if not force and _state.status == "done" and _state.completed_at is not None:
            age = time.time() - _state.completed_at
            if age < CLUSTER_CACHE_TTL_S:
                log.debug("[cluster_service] Cache fresh (%.0fs old) — skipping trigger.", age)
                return False

        _state.status = "running"
        _state.stage = "fetching"
        _state.error = None
        _state.started_at = time.time()
        _state.completed_at = None
        _state.result = None

    t = threading.Thread(target=_run_subprocess, daemon=True, name="cluster-pipeline")
    t.start()
    log.info("[cluster_service] Pipeline triggered.")
    return True


def invalidate_cluster_cache() -> None:
    with _state_lock:
        if _state.status != "running":
            _state.status = "idle"
            _state.completed_at = None
            _state.result = None
    try:
        if _CACHE_FILE.exists():
            _CACHE_FILE.unlink()
            log.info("[cluster_service] Disk cache cleared.")
    except Exception as exc:
        log.warning("[cluster_service] Could not delete disk cache: %s", exc)


# ── Read-time enrichment ──────────────────────────────────────────────────────
# The pipeline result is cached for hours. Name, workflow, start time and
# wall-clock duration are joined in from the telemetry trace list when a
# request is served, so they match the Traces page without a pipeline re-run.

def _parse_ts(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _trace_meta() -> Dict[str, Dict[str, Any]]:
    """Name, workflow, start time and wall-clock duration per trace id."""
    from app.services.telemetry.trace_service import get_raw_traces

    try:
        raw = get_raw_traces()
    except Exception as exc:
        log.warning("[cluster_service] Could not load trace metadata: %s", exc)
        return {}
    meta: Dict[str, Dict[str, Any]] = {}
    for t in raw:
        tid = t.get("trace_id")
        if not tid:
            continue
        started = _parse_ts(t.get("start_time"))
        meta[tid] = {
            "name": str(t.get("root_span_name") or ""),
            "workflow_name": str(t.get("workflow_name") or ""),
            "start_time": started.isoformat() if started else "",
            "duration_ms": round((t.get("duration_ns") or 0) / 1_000_000, 2),
        }
    return meta


def _enrich(trace: Dict[str, Any], meta: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    out = dict(trace)
    m = meta.get(trace.get("trace_id", ""))
    out["name"] = m["name"] if m else ""
    out["workflow_name"] = m["workflow_name"] if m else ""
    if m and m["duration_ms"] > 0:
        out["total_duration_ms"] = m["duration_ms"]
    if m and m["start_time"]:
        out["start_time"] = m["start_time"]
    return out


def _cutoff(hours: Optional[int]) -> Optional[datetime]:
    return datetime.now(timezone.utc) - timedelta(hours=hours) if hours else None


def _in_window(trace: Dict[str, Any], cutoff: Optional[datetime]) -> bool:
    """Traces with no parseable start time are kept, as on the Traces page."""
    if cutoff is None:
        return True
    dt = _parse_ts(trace.get("start_time"))
    return dt is None or dt >= cutoff


def _members(cluster: Dict[str, Any], result: Dict[str, Any], meta: Dict[str, Dict[str, Any]],
             cutoff: Optional[datetime]) -> List[Dict[str, Any]]:
    details = result.get("trace_details", {})
    traces = [_enrich(details[tid], meta) for tid in cluster.get("trace_ids", []) if tid in details]
    return [t for t in traces if _in_window(t, cutoff)]


# ── v2 Query Helpers ──────────────────────────────────────────────────────────

def get_clusters(hours: Optional[int] = None) -> List[Dict[str, Any]]:
    """
    Multi-trace clusters, largest first, each with when it was first and last
    seen and which workflows it touches. `hours` keeps only member traces
    started in that window; a cluster with none left is dropped.
    """
    result = _state.result
    if not result:
        return []
    meta = _trace_meta()
    cutoff = _cutoff(hours)
    out: List[Dict[str, Any]] = []
    for c in result.get("clusters", {}).values():
        members = _members(c, result, meta, cutoff)
        if not members and (cutoff is not None or not c.get("trace_ids")):
            continue
        times = sorted(dt for m in members if (dt := _parse_ts(m.get("start_time"))) is not None)
        member_ids = [m["trace_id"] for m in members]
        representative = c.get("representative_trace_id", "")
        out.append({
            **c,
            "size": len(members) if members else c.get("size", 0),
            "representative_trace_id": representative if representative in member_ids or not member_ids else member_ids[0],
            "first_seen": times[0].isoformat() if times else None,
            "last_seen": times[-1].isoformat() if times else None,
            "affected_workflows": sorted({m["workflow_name"] for m in members if m.get("workflow_name")}),
        })
    return sorted(out, key=lambda c: -c.get("size", 0))


def get_cluster(cluster_id: str) -> Optional[Dict[str, Any]]:
    """Return detail for one cluster."""
    result = _state.result
    if not result:
        return None
    return result.get("clusters", {}).get(cluster_id)


def _safe_int(val: Any, default: int) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def get_cluster_traces(cluster_id: str, limit: int = 50, offset: int = 0,
                       hours: Optional[int] = None) -> List[Dict[str, Any]]:
    """Trace summaries for one cluster, newest first."""
    result = _state.result
    if not result:
        return []
    cluster = result.get("clusters", {}).get(cluster_id)
    if not cluster:
        return []
    lim = _safe_int(limit, 50)
    off = _safe_int(offset, 0)
    members = _members(cluster, result, _trace_meta(), _cutoff(hours))
    members.sort(key=lambda t: t.get("start_time") or "", reverse=True)
    return members[off : off + lim]


def get_unique_errors(limit: int = 200, offset: int = 0, hours: Optional[int] = None) -> List[Dict[str, Any]]:
    """Isolated singleton anomalies, with the name, workflow and start time of their trace."""
    result = _state.result
    if not result:
        return []
    meta = _trace_meta()
    cutoff = _cutoff(hours)
    details = result.get("trace_details", {})
    out: List[Dict[str, Any]] = []
    for ue in result.get("unique_errors", []):
        trace = _enrich(details.get(ue.get("trace_id", ""), {"trace_id": ue.get("trace_id", "")}), meta)
        if not _in_window(trace, cutoff):
            continue
        out.append({
            **ue,
            "name": trace.get("name", ""),
            "workflow_name": trace.get("workflow_name", ""),
            "start_time": trace.get("start_time", ""),
        })
    lim = _safe_int(limit, 200)
    off = _safe_int(offset, 0)
    return out[off : off + lim]


def get_traces(limit: int = 100, offset: int = 0, error_only: bool = False,
               hours: Optional[int] = None) -> List[Dict[str, Any]]:
    """Paginated list of analysed traces (all or anomalous only), newest first."""
    result = _state.result
    if not result:
        return []
    meta = _trace_meta()
    cutoff = _cutoff(hours)
    source = result.get("error_traces", []) if error_only else result.get("traces", [])
    traces = [t for t in (_enrich(t, meta) for t in source) if _in_window(t, cutoff)]
    traces.sort(key=lambda t: t.get("start_time") or "", reverse=True)
    lim = _safe_int(limit, 100)
    off = _safe_int(offset, 0)
    return traces[off : off + lim]


def get_trace_detail(trace_id: str) -> Optional[Dict[str, Any]]:
    """Return detail for a single trace including LLM facet."""
    result = _state.result
    if not result:
        return None
    detail = result.get("trace_details", {}).get(trace_id)
    return _enrich(detail, _trace_meta()) if detail else None


def get_stats(hours: Optional[int] = None) -> Dict[str, Any]:
    """
    Summary statistics and failure distributions. With `hours`, the counts cover
    only traces started in that window. `window_start` / `window_end` always
    describe every trace the last pipeline run analysed.
    """
    result = _state.result
    if not result:
        return {}
    stats = dict(result.get("stats", {}))
    meta = _trace_meta()
    analysed = [_enrich(t, meta) for t in result.get("traces", [])]
    times = sorted(dt for t in analysed if (dt := _parse_ts(t.get("start_time"))) is not None)
    stats["window_start"] = times[0].isoformat() if times else None
    stats["window_end"] = times[-1].isoformat() if times else None
    stats["analysed_traces"] = len(analysed)

    cutoff = _cutoff(hours)
    if cutoff is not None:
        in_range = [t for t in analysed if _in_window(t, cutoff)]
        errors = [t for t in in_range if t.get("is_error")]
        tags: Dict[str, int] = {}
        for t in errors:
            for tag in t.get("rule_tags") or []:
                tags[tag] = tags.get(tag, 0) + 1
        stats.update({
            "total_traces": len(in_range),
            "error_traces": len(errors),
            "healthy_traces": len(in_range) - len(errors),
            "error_rate_pct": round(len(errors) / len(in_range) * 100.0, 1) if in_range else 0.0,
            "caught_by_rules": sum(1 for t in errors if t.get("flagged_by") == "rules"),
            "caught_by_autoencoder": sum(1 for t in errors if t.get("flagged_by") == "autoencoder"),
            "error_clusters": len(get_clusters(hours)),
            "unique_errors": len(get_unique_errors(limit=10_000, hours=hours)),
            "rule_tag_breakdown": tags,
        })
    return stats


def get_cluster_points() -> List[Dict[str, Any]]:
    """Project traces into 2D and 3D coordinate space using deterministic PCA."""
    result = _state.result
    if not result:
        return []

    traces: List[Dict[str, Any]] = result.get("traces", [])
    trace_details: Dict[str, Dict[str, Any]] = result.get("trace_details", {})
    clusters: Dict[str, Dict[str, Any]] = result.get("clusters", {})
    unique_errors: List[Dict[str, Any]] = result.get("unique_errors", [])

    if not traces:
        return []

    # Map trace_id to cluster metadata
    cluster_lookup: Dict[str, Tuple[str, str, str]] = {}
    for cid, c in clusters.items():
        label = c.get("label", f"Cluster {cid}")
        comp = (c.get("affected_components") or ["unknown"])[0]
        for tid in c.get("trace_ids", []):
            cluster_lookup[tid] = (cid, label, comp)

    for ue in unique_errors:
        tid = ue.get("trace_id", "")
        if tid:
            cluster_lookup[tid] = ("unique", ue.get("issue_type", "Unique Error"), ue.get("component", "unknown"))

    # Extract multidimensional feature vectors for PCA
    features = []
    for t in traces:
        tid = t.get("trace_id", "")
        det = trace_details.get(tid, {})
        dur = float(t.get("total_duration_ms", 0.0) or 0.0)
        in_t = float(t.get("input_tokens", 0.0) or 0.0)
        out_t = float(t.get("output_tokens", 0.0) or 0.0)
        spans = float(t.get("span_count", 1) or 1)
        is_err = 1.0 if t.get("is_error") else 0.0
        ae = float(det.get("ae_recon_error") or 0.0)
        features.append([
            np.log1p(dur),
            np.log1p(in_t),
            np.log1p(out_t),
            spans,
            is_err,
            ae * 100.0,
        ])

    X = np.array(features, dtype=float)
    if len(X) >= 3:
        std = X.std(axis=0)
        std[std == 0] = 1.0
        X_norm = (X - X.mean(axis=0)) / std
        pca = PCA(n_components=3, random_state=42)
        coords = pca.fit_transform(X_norm)
        # Scale to [-100, 100] range for responsive charting
        c_max = np.abs(coords).max(axis=0)
        c_max[c_max == 0] = 1.0
        coords_scaled = (coords / c_max) * 100.0
    else:
        coords_scaled = np.zeros((len(traces), 3))

    points = []
    for i, t in enumerate(traces):
        tid = t.get("trace_id", "")
        det = trace_details.get(tid, {})
        cid, clabel, comp = cluster_lookup.get(tid, ("healthy", "Baseline Clean Trace", "none"))
        facet = det.get("facet") or {}

        points.append({
            "trace_id": tid,
            "cluster_id": cid,
            "cluster_label": clabel,
            "x": round(float(coords_scaled[i][0]), 2),
            "y": round(float(coords_scaled[i][1]), 2),
            "z": round(float(coords_scaled[i][2]), 2),
            "duration_ms": float(t.get("total_duration_ms", 0.0) or 0.0),
            "input_tokens": int(t.get("input_tokens", 0) or 0),
            "output_tokens": int(t.get("output_tokens", 0) or 0),
            "span_count": int(t.get("span_count", 1) or 1),
            "is_error": bool(t.get("is_error", False)),
            "flagged_by": t.get("flagged_by"),
            "rule_tags": t.get("rule_tags", []),
            "ae_recon_error": det.get("ae_recon_error"),
            "component": comp,
            "issue_type": facet.get("issue_type") or clabel,
            "start_time": str(t.get("start_time") or ""),
        })

    return points


def get_cluster_graph() -> Dict[str, Any]:
    """Generate topological node-edge network for Force-Directed graph rendering."""
    result = _state.result
    if not result:
        return {"nodes": [], "links": []}

    traces: List[Dict[str, Any]] = result.get("traces", [])
    trace_details: Dict[str, Dict[str, Any]] = result.get("trace_details", {})
    clusters: Dict[str, Dict[str, Any]] = result.get("clusters", {})
    unique_errors: List[Dict[str, Any]] = result.get("unique_errors", [])

    nodes = []
    links = []

    # 1. Component Anchor Nodes
    components = ["model", "tool", "api"]
    for comp in components:
        nodes.append({
            "id": f"comp_{comp}",
            "label": f"{comp.upper()} Layer",
            "type": "component",
            "component": comp,
            "size": 18.0,
            "is_error": False,
            "details": {"description": f"Infrastructure layer: {comp}"},
        })

    # 2. Cluster Hub Nodes
    for cid, c in clusters.items():
        comp = (c.get("affected_components") or ["model"])[0]
        nodes.append({
            "id": f"cluster_{cid}",
            "label": c.get("label", f"Cluster {cid}"),
            "type": "cluster",
            "cluster_id": cid,
            "component": comp,
            "size": max(16.0, min(36.0, 14.0 + c.get("size", 1) * 1.2)),
            "is_error": True,
            "details": {
                "size": c.get("size", 0),
                "description": c.get("description", ""),
                "dominant_issue_type": c.get("dominant_issue_type", ""),
            },
        })
        # Link cluster hub to component anchor
        if comp in components:
            links.append({
                "source": f"cluster_{cid}",
                "target": f"comp_{comp}",
                "type": "dependency",
                "weight": 2.0,
            })

    # 3. Unique Errors Hub Node (if singletons exist)
    if unique_errors:
        nodes.append({
            "id": "cluster_unique",
            "label": "Unique Outliers",
            "type": "cluster",
            "cluster_id": "unique",
            "component": "tool",
            "size": 18.0,
            "is_error": True,
            "details": {"size": len(unique_errors), "description": "Single isolated anomalies"},
        })
        links.append({
            "source": "cluster_unique",
            "target": "comp_tool",
            "type": "dependency",
            "weight": 1.5,
        })

    # 4. Healthy Baseline Hub Node
    nodes.append({
        "id": "cluster_healthy",
        "label": "Healthy Baselines",
        "type": "cluster",
        "cluster_id": "healthy",
        "component": "model",
        "size": 22.0,
        "is_error": False,
        "details": {"description": "Nominal traces within SLO"},
    })

    # 5. Trace Satellite Nodes & Membership Links
    cluster_member_map: Dict[str, str] = {}
    for cid, c in clusters.items():
        for tid in c.get("trace_ids", []):
            cluster_member_map[tid] = f"cluster_{cid}"
    for ue in unique_errors:
        tid = ue.get("trace_id", "")
        if tid:
            cluster_member_map[tid] = "cluster_unique"

    for t in traces:
        tid = t.get("trace_id", "")
        hub_id = cluster_member_map.get(tid, "cluster_healthy")
        det = trace_details.get(tid, {})
        facet = det.get("facet") or {}

        nodes.append({
            "id": tid,
            "label": tid[:8],
            "type": "trace",
            "cluster_id": hub_id.replace("cluster_", ""),
            "component": facet.get("affected_component") or "unknown",
            "size": 8.0 if not t.get("is_error") else 10.0,
            "is_error": bool(t.get("is_error", False)),
            "details": {
                "duration_ms": t.get("total_duration_ms", 0),
                "span_count": t.get("span_count", 1),
                "operations": t.get("operations", []),
                "flagged_by": t.get("flagged_by"),
                "summary": facet.get("summary") or "",
            },
        })

        links.append({
            "source": tid,
            "target": hub_id,
            "type": "membership",
            "weight": 1.0,
        })

    return {"nodes": nodes, "links": links}


# ── Subprocess Launcher ───────────────────────────────────────────────────────

def _run_subprocess() -> None:
    try:
        raw_spans = _fetch_raw_spans()
    except Exception as exc:
        _mark_error(f"Failed to fetch spans: {exc}")
        return

    if not raw_spans:
        _mark_error("No spans returned from Mistral API.")
        return

    _update_stage("rolling_up")
    log.info("[cluster_service] Launching v2 pipeline on %d spans.", len(raw_spans))

    mgr = multiprocessing.Manager()
    stage_queue = mgr.Queue()

    try:
        with ProcessPoolExecutor(max_workers=1) as executor:
            monitor_stop = threading.Event()
            monitor_thread = threading.Thread(
                target=_monitor_stages,
                args=(stage_queue, monitor_stop),
                daemon=True,
            )
            monitor_thread.start()

            future = executor.submit(
                _worker_entrypoint,
                raw_spans,
                MISTRAL_API_KEY,
                MISTRAL_BASE_URL,
                stage_queue,
            )

            try:
                result = future.result()
            finally:
                monitor_stop.set()
                monitor_thread.join(timeout=2)

        with _state_lock:
            _state.status = "done"
            _state.stage = "done"
            _state.result = result
            _state.completed_at = time.time()

        _save_to_disk(result, _state.completed_at)

        log.info(
            "[cluster_service] v2 Pipeline complete: %d traces, %d clusters, %d unique errors.",
            result.get("total_traces", 0),
            len(result.get("clusters", {})),
            len(result.get("unique_errors", [])),
        )

    except Exception as exc:
        _mark_error(f"Pipeline subprocess failed: {exc}")
    finally:
        try:
            mgr.shutdown()
        except Exception:
            pass


def _worker_entrypoint(
    raw_spans: list,
    api_key: str,
    base_url: str,
    stage_queue: Any,
) -> dict:
    from app.services.clustering.cluster_worker import run_cluster_pipeline
    return run_cluster_pipeline(raw_spans, api_key, base_url, stage_queue)


def _monitor_stages(stage_queue: Any, stop_event: threading.Event) -> None:
    while not stop_event.is_set():
        try:
            stage = stage_queue.get(timeout=0.5)
            _update_stage(stage)
        except Exception:
            pass


def _update_stage(stage: str) -> None:
    with _state_lock:
        _state.stage = stage


def _mark_error(msg: str) -> None:
    log.error("[cluster_service] %s", msg)
    with _state_lock:
        _state.status = "error"
        _state.stage = None
        _state.error = msg
        _state.completed_at = time.time()


def _fetch_raw_spans() -> List[Dict[str, Any]]:
    _update_stage("fetching")
    from datetime import timezone as _tz, timedelta as _td, datetime as _dt
    from app.services.telemetry.trace_service import _fetch_raw_traces
    from app.integrations.mistral.observability import fetch_spans_raw

    cutoff = _dt.now(_tz.utc) - _td(days=CLUSTER_DATE_WINDOW_DAYS)
    raw_traces = _fetch_raw_traces()

    def _trace_in_window(t: Dict[str, Any]) -> bool:
        ts = t.get("start_time")
        if not ts:
            return True
        try:
            dt = _dt.fromisoformat(str(ts).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                return True
            return dt >= cutoff
        except Exception:
            return True

    windowed_traces = [t for t in raw_traces if _trace_in_window(t)]
    # Cap by trace count so every trace gets its spans fetched — not by span count.
    sample_traces = windowed_traces[:CLUSTER_MAX_TRACES]
    all_spans: List[Dict[str, Any]] = []

    def _fetch_one(t: Dict[str, Any]) -> List[Dict[str, Any]]:
        t_id = t.get("trace_id")
        if not t_id:
            return []
        try:
            spans = fetch_spans_raw(t_id)
            for s in spans:
                if not s.get("trace_id"):
                    s["trace_id"] = t_id
            return spans
        except Exception as exc:
            log.warning("[cluster_service] Could not fetch spans for trace %s: %s", t_id, exc)
            return []

    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = [pool.submit(_fetch_one, t) for t in sample_traces]
        for f in as_completed(futures):
            batch = f.result()
            all_spans.extend(batch)
            # Safety ceiling: stop if total span volume is unexpectedly enormous.
            if CLUSTER_MAX_SPANS > 0 and len(all_spans) >= CLUSTER_MAX_SPANS:
                log.warning(
                    "[cluster_service] Span safety ceiling (%d) hit. "
                    "Some traces may be excluded. Raise CLUSTER_MAX_SPANS to include all.",
                    CLUSTER_MAX_SPANS,
                )
                for pending in futures:
                    pending.cancel()
                break

    log.info("[cluster_service] Fetched %d spans from %d traces.", len(all_spans), len(sample_traces))
    return all_spans
