# Trace seeder

Sends synthetic workflow traces to Mistral Observability so the dashboard has data
spread over several days. No model or tool is called and no tokens are spent: the
spans are built locally and uploaded to the OTLP traces endpoint.

26 run files, 363 traces, 6 workflows, 102 errors (about 28% of the seeded traces).

## Setup (once)

From the repo root:

```bash
uv pip install --python backend/.venv/Scripts/python.exe -r tools/trace_seeder/requirements.txt
```

The API key and base URL are read from `backend/.env`.

## Running a file

```bash
backend/.venv/Scripts/python.exe tools/trace_seeder/runs/02_kyc_broken.py
```

Each file spreads its traces over the 90 minutes before it is run, uploads them,
reads them back from Mistral and records the trace ids in `manifest.json`.

| Flag | Effect |
|---|---|
| `--dry-run` | Print the planned traces, send nothing |
| `--spread-minutes N` | Spread the batch over the last N minutes (default 90) |
| `--endpoint URL` | Override the OTLP traces endpoint |
| `--no-verify` | Skip the read-back check |
| `--force` | Send even though the run is already in `manifest.json` |

Sent traces cannot be deleted from Mistral, so a file refuses to run twice unless
`--force` is passed.

After a run, restart the backend to see the new traces (it caches the trace list),
and force a cluster re-run to include them in clusters.

## Workflows

| Workflow | Pattern | Traces | Errors |
|---|---|---|---|
| `wf_customer_support_triage` | Clean | 90 | 0 |
| `wf_invoice_reconciliation` | Clean | 51 | 0 |
| `wf_ecommerce_claims` | Recurring errors | 88 | 23 |
| `wf_kyc_onboarding` | Starts broken, then recovers | 36 | 10 |
| `wf_loan_underwriting` | Starts good, then degrades | 54 | 29 |
| `wf_document_extraction` | Almost all errors | 44 | 40 |

## Failure types

Chosen to differ in kind, so they separate into different clusters.

| Kind | Failure | Workflow | Count |
|---|---|---|---|
| Output validation | `schema_validation` | KYC | 8 |
| Tool error | `tool_timeout` | Claims | 8 |
| Tool error | `invalid_tool_arguments` | Claims | 7 |
| Tool error | `ocr_tool_failure` | Document extraction | 14 |
| API error | `payment_api_unavailable` (HTTP 503) | Claims | 8 |
| API error | `sanctions_api_auth` (HTTP 401) | KYC | 2 |
| API error | `rate_limit_exhausted` (HTTP 429, 3 attempts) | Loan | 10 |
| API error | `context_overflow` (HTTP 400) | Loan | 9 |
| Agent error | `agent_loop_limit` | Loan | 10 |
| Agent error | `handoff_state_lost` | Document extraction | 13 |
| Output quality | `truncated_output` (finish_reason=length) | Document extraction | 13 |

## Slow runs

11 healthy traces are deliberately very slow (14-30 s against a usual 3-5 s), one
in most support, invoice and claims files plus one loan file. They succeed, so
they count as healthy, but they give the high-latency cluster real members:
`slow_generation`, `slow_ocr`, `slow_inventory_lookup`, `slow_bureau_report`.

## Schedule

Run the files in number order; the order is what produces the "recovers" and
"degrades" patterns. Times are local, and anywhere inside the window is fine.

| Day | Date | Window | File | Traces | Errors |
|---|---|---|---|---|---|
| 1 | Fri 9 Oct | 10:00-11:00 | `01_support` (sent) | 12 | 0 |
| | | 13:00-14:00 | `02_kyc_broken` (sent) | 8 | 4 |
| | | 16:00-17:00 | `03_claims` (sent) | 12 | 0 |
| 2 | Mon 12 Oct | 09:30-10:30 | `04_invoice` (sent) | 11 | 0 |
| | | 15:00-16:00 | `05_support` (sent) | 11 | 0 |
| 3 | Tue 13 Oct | 10:30-11:30 | `06_support` (sent) | 12 | 0 |
| | | 12:30-13:30 | `07_claims` | 19 | 6 |
| | | 16:30-17:30 | `08_kyc_improving` | 16 | 6 |
| 4 | Wed 14 Oct | 09:00-10:00 | `09_loan_healthy` | 12 | 0 |
| | | 12:00-13:00 | `10_support` | 11 | 0 |
| | | 15:30-16:30 | `11_invoice` | 10 | 0 |
| 5 | Thu 15 Oct | 11:00-12:00 | `12_claims` | 19 | 5 |
| | | 14:30-15:30 | `13_docext_failing` | 22 | 20 |
| 6 | Fri 16 Oct | 09:30-10:30 | `14_support` | 11 | 0 |
| | | 13:00-14:00 | `15_kyc_recovered` | 12 | 0 |
| | | 16:00-17:00 | `16_invoice` | 10 | 0 |
| 7 | Mon 19 Oct | 10:00-11:00 | `17_claims` | 19 | 6 |
| | | 15:00-16:00 | `18_loan_degrading` | 18 | 8 |
| 8 | Tue 20 Oct | 09:00-10:00 | `19_support` | 11 | 0 |
| | | 12:30-13:30 | `20_invoice` | 10 | 0 |
| | | 16:30-17:30 | `21_docext_failing` | 22 | 20 |
| 9 | Wed 21 Oct | 11:00-12:00 | `22_support` | 11 | 0 |
| | | 14:00-15:00 | `23_loan_broken` | 24 | 21 |
| 10 | Thu 22 Oct | 09:30-10:30 | `24_support` | 11 | 0 |
| | | 13:00-14:00 | `25_invoice` | 10 | 0 |
| | | 16:00-17:00 | `26_claims` | 19 | 6 |

## Files

- `workflows.py`: the 6 workflows with their agents, tools, sample inputs and failure types.
- `common.py`: plans the span trees, uploads them, verifies and writes the manifest.
- `runs/NN_*.py`: one batch each; edit `traces` and `failures` there to change a batch.
- `manifest.json`: created on the first run; the trace ids of everything sent.
