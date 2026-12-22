# Documentation

These documents describe how the current pipeline works: the backend in `backend/` and the UI in `frontend-3/`.

Older plans, audits, reviews, journals and specs that no longer match the code are in [archive/](archive/). Keep them for history only. The archive is grouped by topic:

| Folder | Contents |
|---|---|
| `archive/architecture/` | Earlier whole-system overviews, codebase references and the project journey |
| `archive/backend/<area>/` | Superseded specs, plans and audits for autofix, clusters, judges, telemetry, token efficiency, vibe and workflows |
| `archive/frontend/` | Docs about the removed `frontend/` app |
| `archive/product/` | UI task tracker, UX critique and competitor comparison for frontend-3 |
| `archive/review/` | Codebase reviews and audits |
| `archive/misc/` | Notes that fit no other folder (a Claude working transcript, the Antigravity skills guide) |

## Start here

| Document | What it covers |
|---|---|
| [AUTOFIX_EXPLAINED.md](AUTOFIX_EXPLAINED.md) | Auto-Fix from zero: detection, Route B (test-first code fixes with the pytest engine: trace replay, reproduction test, fixer, gates, commit) in depth, batch mode, reference tables and setup on a new machine |
| [backend/autofix/ROUTE_A_HOW_IT_WORKS.md](backend/autofix/ROUTE_A_HOW_IT_WORKS.md) | Route A step by step: fixing a cloud agent's instructions with candidates, the metric matrix, gates and DSPy/GEPA |
| [architecture/BACKEND_SYSTEM_ARCHITECTURE_DIAGRAM.md](architecture/BACKEND_SYSTEM_ARCHITECTURE_DIAGRAM.md) | System diagrams: services, routes, Route A vs Route B, end-to-end sequence |

## Auto-Fix

| Document | What it covers |
|---|---|
| [backend/autofix/AGENT_INSTRUCTION_FIX_V2.md](backend/autofix/AGENT_INSTRUCTION_FIX_V2.md) | Route A v2 design summary: endpoints, metric groups, decision rule, settings |
| [backend/autofix/token_efficiency_and_autofix_architecture.md](backend/autofix/token_efficiency_and_autofix_architecture.md) | How token-efficiency findings feed into Auto-Fix |
| [backend/vibe/VIBE_TOOL_REFERENCE.md](backend/vibe/VIBE_TOOL_REFERENCE.md) | The tools the Vibe CLI agent can call |

## Judges and trace evaluation

| Document | What it covers |
|---|---|
| [backend/judges/TRACE_EVALUATION_ENGINE_COMPREHENSIVE_SPEC.md](backend/judges/TRACE_EVALUATION_ENGINE_COMPREHENSIVE_SPEC.md) | The trace evaluation engine (`trace_eval_service.py`) |
| [backend/judges/COMPLETE_JUDGES_CONTEXT_AND_INSTRUCTIONS.md](backend/judges/COMPLETE_JUDGES_CONTEXT_AND_INSTRUCTIONS.md) | The registered workspace judges and their instructions |
| [backend/telemetry/BATCH_TRACE_EVALUATION_AND_REMEDIATION_GUIDE.md](backend/telemetry/BATCH_TRACE_EVALUATION_AND_REMEDIATION_GUIDE.md) | Batch evaluation: grouping by execution ID, judge routing, remediation cards |
| [backend/judges/TOKEN_ECONOMICS_AND_JUDGES.md](backend/judges/TOKEN_ECONOMICS_AND_JUDGES.md) | Short overview of the judges and the token detectors |
| [backend/judges/ANNOTATIONS.md](backend/judges/ANNOTATIONS.md) | Reviewer annotations: rating verdicts and fix cards, re-running a judge with a note, notes feeding fix proposals |

## Telemetry and workflows

| Document | What it covers |
|---|---|
| [backend/telemetry/mistral_observability_analysis.md](backend/telemetry/mistral_observability_analysis.md) | What the Mistral observability API offers |
| [backend/telemetry/PAGINATION_AND_TRACE_LOADING.md](backend/telemetry/PAGINATION_AND_TRACE_LOADING.md) | Paging through traces and loading spans |
| [backend/workflows/WORKFLOW_AGENT_TRACING_GUIDE.md](backend/workflows/WORKFLOW_AGENT_TRACING_GUIDE.md) | How to instrument a workflow so its spans can be evaluated and fixed |

## Token efficiency

| Document | What it covers |
|---|---|
| [backend/token-efficiency/token-efficiency-engine.md](backend/token-efficiency/token-efficiency-engine.md) | The token efficiency engine and its detectors |
| [backend/token-efficiency/TOKEN_EFFICIENCY_DETECTORS_AND_CACHE.md](backend/token-efficiency/TOKEN_EFFICIENCY_DETECTORS_AND_CACHE.md) | Detector catalogue, metrics and prompt caching in depth |
| [backend/token-efficiency/mistral_caching_and_cache_collapse.md](backend/token-efficiency/mistral_caching_and_cache_collapse.md) | Mistral prompt caching and cache-collapse detection |

## Clusters

| Document | What it covers |
|---|---|
| [backend/clusters/CLUSTERS_V2_DESIGN_AND_DATA_ARCHITECTURE.md](backend/clusters/CLUSTERS_V2_DESIGN_AND_DATA_ARCHITECTURE.md) | The Clusters page: pipeline, endpoints, visualisations |
