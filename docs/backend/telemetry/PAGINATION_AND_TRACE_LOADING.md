# Mistral Observability API — Pagination & Trace Loading

## Discovery (2026-08-07)

### Problem
The Mistral Observability API has a hard `page_size` limit of **100 per request**.  
Setting `TRACE_PAGE_SIZE=200` caused `ObservabilityError: Request validation failed`, which the backend caught and returned as `HTTP 503 Service Unavailable`.

### What We Found
We verified the exact API limit empirically:

| `page_size` | Result |
| --- | --- |
| 50 | ✅ SUCCESS (50 traces) |
| 100 | ✅ SUCCESS (100 traces) |
| 101 | ❌ ObservabilityError: Request validation failed |
| 200 | ❌ ObservabilityError: Request validation failed |

### Scale of the Problem
Querying the full 30-day trace window:
- **Page 1**: 100 traces
- **Page 2**: 100 traces
- **Page 3**: 100 traces
- **Page 4**: 100 traces
- **Page 5**: 3 traces
- **Total**: **403 traces** — we were only seeing the first 100 (25% of data)

---

## Solution: Cursor-Based Pagination

The API returns a `cursor` field on each response. Passing that `cursor` back in the next request fetches the next page of 100 results.

**Response shape:**
```json
{
  "traces": {
    "results": [ ...100 trace objects... ],
    "cursor": "hsZ9y2xVg5VqdDLsCYtHev"
  }
}
```

**Stop conditions:**
1. `cursor` is `None` — last page reached
2. `results` array is empty — no more data
3. `len(all_traces) >= MAX_TRACES` — safety ceiling reached

---

## Files Changed

### `app/integrations/mistral/observability.py`
- Replaced single `traces.search()` call with a `while True` pagination loop
- Each iteration passes `cursor=` from the previous response
- Clamped `page_size` to `min(100, requested_size)` to be API-safe
- Logs each page fetched at `DEBUG` level; final count at `INFO` level

### `app/core/config.py`
- `TRACE_PAGE_SIZE` now auto-clamped: `min(100, int(env_value))`
- Added `MAX_TRACES: int` (default `500`) — safety ceiling for total traces across all pages

### `.env` and `.env.example`
- Fixed `TRACE_PAGE_SIZE=100` (was incorrectly set to 200)
- Added `MAX_TRACES=500` with explanatory comment

---

## Configuration Reference

| Variable | Default | Description |
| --- | --- | --- |
| `TRACE_PAGE_SIZE` | `100` | Traces per API page. API hard-caps at 100. Values over 100 are silently clamped. |
| `MAX_TRACES` | `500` | Total trace ceiling across all pages. Set to `0` for unlimited. |
| `TRACES_LIST_SIZE` | `50` | Traces shown in the `/api/traces` list page (not related to overview pipeline). |
| `OVERVIEW_CACHE_TTL_S` | `60` | How long the overview pipeline result is cached before re-running PySpark. |
| `DEFAULT_DAYS_BACK` | `30` | Lookback window in days for trace queries. |

---

## Current Numbers (as of 2026-08-07)

- **Total traces in account (last 30 days)**: 403
- **Traces loaded before fix**: 100 (24%)
- **Traces loaded after fix**: 403 (100%)
- **Pages fetched**: 5 (4 full + 1 partial)
- **Estimated API call time**: ~2-3 seconds per overview refresh

---

## Notes / Gotchas

- The `cursor` value is **opaque** — do not parse or store it; treat it as a black box string.
- The `next` field on the response object contains the full URL for the next page, but we use `cursor` directly for reliability.
- PySpark `.cache()` keeps all 403 trace rows in memory across 4 aggregation passes. At ~2KB per trace row, 403 traces = ~0.8 MB — well within the 2 GB JVM driver allocation.
- If `MAX_TRACES=0` (unlimited), the loop will keep paginating until the API returns no cursor. Use with caution on accounts with very large trace histories.
